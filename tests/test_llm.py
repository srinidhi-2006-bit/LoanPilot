import httpx

from loanpilot import llm
from loanpilot.config import settings

NOTE = "Kiran Rao owes 500 [DEF-1.1]."


def fake(monkeypatch, content):
    monkeypatch.setattr(settings, "groq_api_key", "test-key")

    def post(url, headers, json, timeout):
        assert url.startswith("https://api.groq.com/") and headers["Authorization"] == "Bearer test-key"
        assert "Kiran" not in json["messages"][0]["content"]  # name is masked
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]},
                              request=httpx.Request("POST", url))
    monkeypatch.setattr(httpx, "post", post)


def test_reworded(monkeypatch):
    fake(monkeypatch, "CUSTOMER_NAME has 500 due [DEF\u20111.1].")
    assert llm.reword(NOTE, "Kiran Rao") == ("Kiran Rao has 500 due [DEF-1.1].", "groq")


def test_changed_number_is_discarded(monkeypatch):
    fake(monkeypatch, "CUSTOMER_NAME has 900 due [DEF-1.1].")
    assert llm.reword(NOTE, "Kiran Rao") == (NOTE, "template")
