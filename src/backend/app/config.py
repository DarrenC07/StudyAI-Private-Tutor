from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    llm_provider: str = "mock"
    llm_api_key: str = ""
    llm_model: str = ""
    llm_base_url: str = ""  # override the provider preset, or any other OpenAI-compatible service
    llm_vision: str = ""      # "true"/"false": whether LLM_MODEL reads images. Blank = the provider's default
    llm_reasoning: str = ""   # "off" = never send a thinking budget (reasoning_effort). Blank = send, drop if rejected

    data_dir: Path = Path("./data")
    # Postgres, e.g. postgresql://studyai:studyai@localhost:5432/studyai. Blank = SQLite file in data_dir.
    database_url: str = ""
    # Most Postgres connections one app process keeps open. Requests let go of theirs while waiting on the AI.
    db_pool_size: int = 20
    cors_origins: str = "http://localhost:5173"

    # Accounts. Sign-in with Google/GitHub appears only when its client id and secret are set.
    google_client_id: str = ""
    google_client_secret: str = ""
    github_client_id: str = ""
    github_client_secret: str = ""
    # The address people open the app at, used to build OAuth callback URLs
    # (e.g. https://studyai.example.com). Blank = the address of the incoming request.
    public_url: str = ""
    # Comma-separated emails allowed to create an account. Blank = anyone. Set this on a public deployment
    # so strangers can't use your AI quota.
    allowed_emails: str = ""
    session_days: int = 30

    # Email (SMTP), for confirming new email + password accounts and for "forgot password" links.
    # Blank host = no email: then a server with ALLOWED_EMAILS only takes new accounts through Google/GitHub,
    # because nobody could prove they own the address they type.
    smtp_host: str = ""
    smtp_port: int = 587          # 587 = STARTTLS, 465 = TLS from the start
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""           # e.g. "StudyAI <no-reply@example.com>"; blank = smtp_user

    # Shown on the Terms & privacy page (/privacy) for privacy questions and copyright takedown requests.
    contact_email: str = ""

    # Where `python -m app.backup` writes, and how many backups it keeps.
    backup_dir: Path = Path("./backups")
    backup_keep: int = 14

    max_upload_mb: int = 50

    # Most AI requests one user (or guest) can make per UTC day; 0 = no limit. A chat answer is 1-2 requests,
    # a set of practice questions 2-3, a PDF upload 1 per 4 unreadable slides. See app/usage.py.
    ai_calls_per_day: int = 200

    @property
    def db_target(self) -> "str | Path":
        """What db.connect() takes: the Postgres URL if one is set, otherwise the SQLite file."""
        return self.database_url.strip() or self.db_path

    @property
    def db_path(self) -> Path:
        return self.data_dir / "studyai.db"

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / "uploads"


@lru_cache
def get_settings() -> Settings:
    return Settings()
