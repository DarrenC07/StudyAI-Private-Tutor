"""Per-user limits on AI calls, so one person (or a stolen session) can't spend everyone's AI quota or budget.

Every request to the model made for a signed-in user or guest goes through spend() (main.get_llm wires it into
LLM.before_call). Calls are counted per user per UTC day in the ai_usage table. The limit is checked on the first
AI call of a request: once a request has started it is allowed to finish, so nothing is left half-done (a question
saved without its answer-key check, an upload with half its slides re-read). AI_CALLS_PER_DAY=0 turns limits off.
"""
from datetime import datetime, timezone

from . import db
from .llm import UsageLimitReached


def today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def used_today(conn: db.Conn, user_id: int) -> int:
    row = conn.execute("SELECT calls FROM ai_usage WHERE user_id = ? AND day = ?", (user_id, today())).fetchone()
    return int(row["calls"]) if row else 0


def message(limit: int) -> str:
    return (f"You've reached today's limit of {limit} AI requests. It resets at midnight UTC. "
            "Practice on questions you already have and your flashcards still works.")


class Meter:
    """One request's AI calls for one user."""

    def __init__(self, conn: db.Conn, user_id: int, limit: int):
        self.conn, self.user_id, self.limit, self.calls = conn, user_id, limit, 0

    def spend(self) -> None:
        if self.limit > 0 and self.calls == 0 and used_today(self.conn, self.user_id) >= self.limit:
            raise UsageLimitReached(message(self.limit))
        self.calls += 1
        self.conn.execute(
            """INSERT INTO ai_usage (user_id, day, calls) VALUES (?, ?, 1)
               ON CONFLICT (user_id, day) DO UPDATE SET calls = ai_usage.calls + 1""",
            (self.user_id, today()))
        self.conn.commit()
