"""All settings come from environment variables (or a .env file in the project root)."""
import os
import secrets
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _bool(name, default):
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


class Settings:
    def __init__(self):
        self.data_dir = Path(os.getenv("DATA_DIR") or ROOT / "data")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.database_url = os.getenv("DATABASE_URL") or f"sqlite:///{(self.data_dir / 'loanpilot.db').as_posix()}"
        # accept the string exactly as Supabase shows it
        for prefix in ("postgresql://", "postgres://"):
            if self.database_url.startswith(prefix):
                self.database_url = "postgresql+psycopg://" + self.database_url[len(prefix):]
        self.jwt_secret = os.getenv("JWT_SECRET") or self._local_secret()
        self.jwt_minutes = int(os.getenv("JWT_MINUTES", "60"))
        self.demo_date = date.fromisoformat(os.getenv("DEMO_DATE", "2026-12-15"))
        self.seed_demo = _bool("SEED_DEMO", True)
        self.demo_password = os.getenv("DEMO_PASSWORD", "Demo@Pass123")
        self.admin_email = os.getenv("ADMIN_EMAIL", "admin@example.com").lower()
        self.admin_password = os.getenv("ADMIN_PASSWORD") or (self.demo_password if self.seed_demo else "")

        self.app_base_url = os.getenv("APP_BASE_URL", "http://localhost:8501").rstrip("/")
        self.smtp_host = os.getenv("SMTP_HOST", "").strip()
        self.smtp_port = int(os.getenv("SMTP_PORT", "587"))
        self.smtp_user = os.getenv("SMTP_USER", "").strip()
        # Gmail shows app passwords in groups of four; the spaces are not part of it.
        password = os.getenv("SMTP_PASSWORD", "").strip()
        self.smtp_password = password.replace(" ", "") if "gmail" in self.smtp_host else password
        self.smtp_security = os.getenv("SMTP_SECURITY", "ssl" if self.smtp_port == 465 else "starttls").lower()
        self.mail_mode = os.getenv("MAIL_MODE", "smtp" if self.smtp_host else "console").lower()
        self.mail_from = os.getenv("MAIL_FROM", "").strip() or self.smtp_user or "no-reply@loanpilot.invalid"
        self.mail_from_name = os.getenv("MAIL_FROM_NAME", "LoanPilot Loan Servicing")
        self.mail_reply_to = os.getenv("MAIL_REPLY_TO", "").strip() or self.mail_from
        self.dkim_selector = os.getenv("DKIM_SELECTOR", "").strip()

        self.groq_api_key = os.getenv("GROQ_API_KEY", "").strip()
        self.groq_model = os.getenv("GROQ_MODEL", "").strip() or "openai/gpt-oss-120b"

    def _local_secret(self):
        path = self.data_dir / ".jwt_secret"
        if not path.exists():
            path.write_text(secrets.token_urlsafe(48))
        return path.read_text().strip()

    @property
    def base_url_is_local(self):
        host = (urlparse(self.app_base_url).hostname or "").lower()
        return host in ("localhost", "0.0.0.0", "::1") or host.startswith(("127.", "192.168.", "10."))


settings = Settings()
