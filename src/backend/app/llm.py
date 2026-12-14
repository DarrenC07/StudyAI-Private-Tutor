"""One small wrapper over any OpenAI-compatible chat API.

Gemini, Groq, OpenRouter, Ollama, OpenAI and most other providers speak the OpenAI chat format, so switching
provider or model is a config change (LLM_PROVIDER / LLM_MODEL / LLM_BASE_URL), not a code change. Nothing in the
app depends on one model: prompts ask for plain JSON, images go as standard data URLs, and the optional extras
(a thinking budget, JSON mode) are tried and dropped automatically for models that don't accept them.
"""
import json
import logging
import re
import time
from typing import Any, Callable

from .config import Settings

# Defaults per provider. "vision" = the default model can read images (slides, photos); LLM_VISION overrides it
# when you pick a different model. Any other OpenAI-compatible service works too: set LLM_BASE_URL and LLM_MODEL.
PRESETS: dict[str, dict] = {
    # Google AI Studio free tier (used for testing). Free-tier prompts may be used by Google to improve products.
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        # Comma-separated fallback chain, tried in order when a model is busy (503) or over quota (429).
        # Free-tier daily limits differ a lot per model: Flash-Lite allows far more requests than Flash
        # (Flash was capped at 20/day on a free key in testing), so Flash-Lite goes first.
        "model": "gemini-flash-lite-latest,gemma-4-31b-it,gemini-flash-latest",
        "vision": True,
    },
    # Groq free tier. Very fast, open-weight models, does not train on your data.
    "groq": {"base_url": "https://api.groq.com/openai/v1", "model": "openai/gpt-oss-120b", "vision": False},
    # OpenRouter: one key, many models; ":free" models cost nothing (low daily cap).
    "openrouter": {"base_url": "https://openrouter.ai/api/v1", "model": "openai/gpt-oss-120b:free", "vision": False},
    # OpenAI's own API. Pick the model with LLM_MODEL.
    "openai": {"base_url": "https://api.openai.com/v1", "model": "", "vision": True},
    # Fully local and private via Ollama (needs a decent GPU/CPU).
    "ollama": {"base_url": "http://localhost:11434/v1", "model": "qwen3:8b", "vision": False},
}

# Optional request fields, most optional first. A model that rejects one (HTTP 400) is asked again without it,
# and remembered, so no model needs special-casing in code.
OPTIONAL_FIELDS = ("reasoning_effort", "response_format")


log = logging.getLogger("studyai.llm")
RETRY_WAIT_S = 20  # free-tier limits are per minute


class LLMError(RuntimeError):
    pass


class UsageLimitReached(LLMError):
    """This user has used up today's AI calls (app/usage.py). Not retried, and not worth trying another model."""


class LLM:
    def __init__(self, settings: Settings):
        # Called before every request to the model (the app hands back its database connection here, so slow
        # AI calls don't hold one; see db.Conn.idle).
        self.before_call: Callable[[], None] | None = None
        self.provider = settings.llm_provider.lower()
        self._vision = settings.llm_vision.strip().lower() in ("1", "true", "yes", "on")
        if self.provider == "mock":
            self.model = "mock"
            self.models = ["mock"]
            self._client = None
            return
        if self.provider not in PRESETS and not settings.llm_base_url:
            raise LLMError(f"Unknown LLM_PROVIDER '{self.provider}'. Use one of {', '.join(PRESETS)} or mock, "
                           "or set LLM_BASE_URL for any other OpenAI-compatible service.")
        preset = PRESETS.get(self.provider, {})
        self.models = [m.strip() for m in (settings.llm_model or preset.get("model", "")).split(",") if m.strip()]
        if not self.models:
            raise LLMError(f"Set LLM_MODEL to the model to use with {self.provider}.")
        self.model = self.models[0]
        vision = settings.llm_vision.strip().lower()
        self._vision = vision in ("1", "true", "yes", "on") if vision else bool(preset.get("vision", False))
        self._reasoning = settings.llm_reasoning.strip().lower() not in ("off", "false", "0", "no")
        self._dropped: dict[str, set[str]] = {}  # model -> optional fields it rejected
        from openai import OpenAI

        self._client = OpenAI(
            base_url=settings.llm_base_url or preset["base_url"],
            api_key=settings.llm_api_key or "not-needed",
            timeout=60,
            max_retries=0,  # fail fast and move to the next model in the chain
        )

    @property
    def supports_vision(self) -> bool:
        """Whether the configured model reads images: the provider's default, or LLM_VISION when set."""
        return self._vision

    def json(self, system: str, user: str, temperature: float = 0.3, reasoning: str | None = None) -> Any:
        """Ask for a JSON object back and parse it.

        reasoning: "low" | "medium" | "high" lets models that can think do so first (sent as the standard
        reasoning_effort field; dropped for models that reject it). "medium" fixed multi-step arithmetic a small
        model otherwise got wrong (e.g. disk-capacity questions)."""
        if self.before_call:
            self.before_call()
        if self._client is None:
            return _mock_json(system, user)
        return self._chat(system, user, temperature, reasoning)

    def json_with_images(self, system: str, user: str, images_b64_jpeg: list[str], temperature: float = 0,
                         reasoning: str | None = None) -> Any:
        content: list[dict] = [{"type": "text", "text": user}]
        content += [{"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b}"}} for b in images_b64_jpeg]
        if self.before_call:
            self.before_call()
        if self._client is None:
            return _mock_json(system, user)
        return self._chat(system, content, temperature, reasoning)

    def _chat(self, system: str, user: Any, temperature: float, reasoning: str | None = None) -> Any:
        errors: list[str] = []
        for attempt in range(2):
            transient = True
            for model in self.models:
                started = time.monotonic()
                try:
                    resp = self._create(model, system, user, temperature, reasoning)
                except Exception as e:  # overloaded, rate-limited, timeout, bad key...
                    status = getattr(e, "status_code", None)
                    errors.append(f"{model}: {status or type(e).__name__}")
                    log.warning("%s failed after %.1fs: %s", model, time.monotonic() - started, status or e)
                    if status in (400, 401, 403):
                        transient = False
                        break  # bad request or key: another model won't help
                    continue
                try:
                    data = parse_json(resp.choices[0].message.content or "")
                except LLMError as e:  # malformed JSON: another model (or a retry) usually does fine
                    errors.append(f"{model}: bad JSON")
                    log.warning("%s returned unparseable JSON: %s", model, e)
                    continue
                self.last_model = model
                log.info("%s answered in %.1fs", model, time.monotonic() - started)
                return data
            if not transient or attempt == 1:
                break
            time.sleep(RETRY_WAIT_S)  # every model busy or rate-limited: per-minute limits reset quickly
        raise LLMError(f"{self.provider} request failed ({'; '.join(errors)}). "
                       "The free tier may be busy or out of quota; try again in a minute.")


    def _create(self, model: str, system: str, user: Any, temperature: float, reasoning: str | None):
        """One request. Optional fields this model rejected before are left out; a new rejection (HTTP 400 while
        optional fields were sent) is retried without the next one and remembered for this model."""
        dropped = self._dropped.setdefault(model, set())
        while True:
            extra: dict[str, Any] = {}
            if reasoning and self._reasoning and "reasoning_effort" not in dropped:
                extra["reasoning_effort"] = reasoning
            if "response_format" not in dropped:
                extra["response_format"] = {"type": "json_object"}  # JSON mode; the prompts ask for JSON anyway
            try:
                return self._client.chat.completions.create(
                    model=model, temperature=temperature,
                    messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                    **extra,
                )
            except Exception as e:
                droppable = [f for f in OPTIONAL_FIELDS if f in extra]
                if getattr(e, "status_code", None) != 400 or not droppable:
                    raise
                log.info("%s rejected %s; asking again without it", model, droppable[0])
                dropped.add(droppable[0])


# LaTeX commands whose first letter is also a JSON escape (\\b \\f \\n \\r \\t). Models often emit them
# with a single backslash, which json.loads would silently turn into control characters.
_LATEX_LOOKALIKE = re.compile(
    r"(?<!\\)\\(?=(?:frac|times|theta|tau|text\w*|top|to|tilde|triangle|beta|bar|binom|bowtie|bigcup|bigcap|"
    r"bot|bullet|rho|right\w*|rceil|rfloor|rangle|neq|ne|nabla|not|notin|nu|forall|frown|bf)\b)"
)
_BAD_ESCAPE = re.compile(r'(?<!\\)\\(?![\\"/bfnrtu])')


def parse_json(text: str) -> Any:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        text = text[start : end + 1]
    text = _LATEX_LOOKALIKE.sub(r"\\\\", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    try:
        return json.loads(_BAD_ESCAPE.sub(r"\\\\", text))  # e.g. \lceil, \log, \sum
    except json.JSONDecodeError as e:
        raise LLMError(f"Model did not return valid JSON: {e}")


def _mock_json(system: str, user: str) -> Any:
    """Deterministic fake replies so the app and tests run without an API key."""
    if "TASK: generate_questions" in system and "It is a RETRY" in user:
        n = len(re.findall(r"^- ", user, re.M))  # a fresh prompt each time, like a real model
        return {"questions": [{
            "type": "application", "skill": "application",
            "prompt": f"(mock retry {n}) A new case: predict what happens, using the idea in S1.",
            "options": None, "answer": "What S1 predicts.", "explanation": "Apply S1.",
            "concept": "something else", "sources": ["S1"], "confidence": 0.9}]}
    if "TASK: generate_questions" in system and ("It is a DIAGNOSTIC" in user or "It is a DELAYED RETEST" in user):
        if "DIAGNOSTIC" in user:  # one question per source, each on its own concept
            n = len(re.findall(r"^\[S\d+\]", user, re.M))
            names = [f"mock topic {i}" for i in range(1, n + 1)]
        else:  # one per listed concept
            block = user.split("RETEST CONCEPTS:", 1)[1].split("\n\n", 1)[0]
            names = [ln[2:] for ln in block.splitlines() if ln.startswith("- ")]
        tag = len(re.findall(r"^- ", user, re.M))  # a new prompt each time, like a real model
        return {"questions": [{
            "type": "mcq", "skill": "knowledge", "prompt": f"(mock {tag}) Which is true of {c}?",
            "options": [f"Fact about {c}", "Wrong 1", "Wrong 2", "Wrong 3"], "answer": f"Fact about {c}",
            "explanation": "See the source.", "concept": c, "sources": [f"S{min(i, 1) if 'RETEST' in user else i}"],
            "confidence": 0.9} for i, c in enumerate(names, 1)]}
    if "TASK: generate_questions" in system:
        return {
            "questions": [
                {
                    "type": "mcq",
                    "prompt": "(mock) Which statement is supported by source S1?",
                    "options": ["The statement in S1", "Something unrelated", "Neither", "Both"],
                    "answer": "The statement in S1",
                    "explanation": "S1 says so directly.",
                    "concept": "mock concept",
                    "sources": ["S1"],
                    "confidence": 0.9,
                },
                {
                    "type": "short",
                    "skill": "application",
                    "prompt": "(mock) Summarise the main idea of S1 in one sentence.",
                    "options": None,
                    "answer": "The main idea of S1.",
                    "explanation": "See S1.",
                    "concept": "mock concept",
                    "sources": ["S1"],
                    "confidence": 0.9,
                },
                {
                    "type": "short",
                    "prompt": "(mock) List the textbook sections covered in the summary.",
                    "options": None,
                    "answer": "Sec 9.3, 9.4",
                    "explanation": "",
                    "concept": "mock concept",
                    "sources": ["S1"],
                    "confidence": 0.9,
                },
            ]
        }
    if "TASK: flashcards" in system:
        return {"title": "(mock) Deck", "cards": [
            {"front": "What does RuBisCO do?", "back": "Catalyses carbon fixation.", "concept": "Calvin cycle",
             "sources": ["S1"]},
            {"front": "List the textbook sections in the summary", "back": "9.3", "sources": ["S1"]},
            {"front": "Why do leaves look green?", "back": "Chlorophyll reflects green light.", "sources": ["S1"]}]}
    if "TASK: cheatsheet" in system:
        return {"title": "(mock) Sheet", "markdown": "## Topic\n- Key idea [S1]\n- Formula $a=b$", "sources": ["S1"]}
    if "TASK: conceptmap" in system:
        return {"title": "(mock) Map", "nodes": [
            {"id": "n1", "label": "Light reactions", "summary": "Make ATP.", "sources": ["S1"]},
            {"id": "n2", "label": "Calvin cycle", "summary": "Fixes carbon.", "sources": ["S1"]},
            {"id": "n3", "label": "RuBisCO", "summary": "Enzyme.", "sources": ["S1"]},
            {"id": "n4", "label": "Orphan", "summary": "No edges."}],
            "edges": [{"from": "n1", "to": "n2", "label": "powers"}, {"from": "n3", "to": "n2", "label": "part of"},
                      {"from": "n2", "to": "n9", "label": "bad"}]}
    if "TASK: grade_batch" in system:
        return {"results": [{"index": 0, "score": 0.75, "feedback": "(mock) Mostly right."}]}
    if "TASK: profile" in system:
        return {"discipline": "(mock) Biology", "application_formats": ["(mock) predict the outcome of an experiment"],
                "avoid": "(mock) memorising lists"}
    if "TASK: verify" in system:
        return {"results": [{"index": 0, "ok": True, "issue": ""}, {"index": 1, "ok": False, "issue": "(mock) unsupported"}]}
    if "TASK: grade" in system:
        answer = user.rsplit("STUDENT ANSWER:", 1)[-1]  # simulated students mark how well they answered
        score = 1.0 if "(correct)" in answer else 0.0 if "(wrong)" in answer else 0.5
        return {"score": score, "feedback": "(mock grader) Partly right. Compare with the answer key."}
    if "TASK: answer" in system:
        has_sources = "[S1]" in user
        if has_sources and "QUESTION: Solve" in user:  # a problem: hint first, then steps
            return {"problem": True, "answer": "", "sources": ["S1"],
                    "hint": "(mock) This uses the idea in [S1]. Start by writing down what is given.",
                    "steps": ["(mock) Apply the rule from [S1].\n\n[FIG S1]", "(mock) So the answer is 42."],
                    "next": [{"text": "Quiz me on a similar problem", "kind": "quiz", "topic": "this topic"},
                             {"text": "Show me a worked example", "kind": "example"}]}
        return {
            "answer": "(mock) Based on the material [S1].\n\n[FIG S1]\n\nSee above." if has_sources
            else "I couldn't find this in your materials.",
            "sources": ["S1"] if has_sources else [],
            "next": [{"text": "Go deeper on the main idea", "kind": "deeper"},
                     {"text": "Show me a worked example", "kind": "example"},
                     {"text": "Quiz me on this topic", "kind": "quiz", "topic": "this topic"}] if has_sources else [],
        }
    return {}
