import os
import sys
import tempfile
from pathlib import Path

# isolated database and console mail; set before the app is imported
os.environ.update(DATA_DIR=tempfile.mkdtemp(), DATABASE_URL=os.getenv("TEST_DATABASE_URL", ""), MAIL_MODE="console", SMTP_HOST="", GROQ_API_KEY="",
                  SEED_DEMO="true", DEMO_PASSWORD="Demo@Pass123", ADMIN_EMAIL="admin@example.com",
                  ADMIN_PASSWORD="", DEMO_DATE="2026-12-15", APP_BASE_URL="http://localhost:8501",
                  MAIL_FROM="sender@example.com", SMTP_USER="")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from fastapi.testclient import TestClient

from loanpilot import db
from loanpilot.api import auth
from loanpilot.api.main import app
from loanpilot.config import settings


@pytest.fixture
def client():
    db.metadata.drop_all(db.engine)
    auth._failures.clear()
    for old in (settings.data_dir / "outbox").glob("*.eml"):
        old.unlink()
    with TestClient(app) as c:
        yield c


@pytest.fixture
def login(client):
    def _login(identifier, password="Demo@Pass123"):
        response = client.post("/auth/login", json={"identifier": identifier, "password": password})
        assert response.status_code == 200, response.text
        return {"Authorization": "Bearer " + response.json()["access_token"]}
    return _login
