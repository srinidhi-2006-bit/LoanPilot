"""Optional Groq rewording of an already-decided answer. The model never decides anything.

The customer's name is masked before sending, and any reply that changes a number or clause is discarded.
"""
import logging
import re

import httpx

from .config import settings

log = logging.getLogger("loanpilot.llm")


URL = "https://api.groq.com/openai/v1/chat/completions"
# models often return look-alike hyphens and spaces, which would fail the fact check below
PLAIN = str.maketrans({"\u2010": "-", "\u2011": "-", "\u202f": " ", "\u00a0": " "})


def enabled():
    return bool(settings.groq_api_key)


def _facts(text):
    return sorted(re.findall(r"[A-Z]{3}-\d+\.\d+|\d[\d,]*(?:\.\d+)?", text))


def reword(answer, name=""):
    if not enabled():
        return answer, "template"
    masked = answer.replace(name, "CUSTOMER_NAME") if name else answer
    prompt = ("Rewrite this loan servicing note in clear, polite English. Keep every number, date, clause ID in "
              "square brackets and CUSTOMER_NAME exactly. Add no facts. Return only the note.\n\n" + masked)
    body = {"model": settings.groq_model, "temperature": 0.2,
            "messages": [{"role": "user", "content": prompt}]}
    if "gpt-oss" in settings.groq_model:
        body["reasoning_effort"] = "low"
    try:
        response = httpx.post(URL, headers={"Authorization": f"Bearer {settings.groq_api_key}"},
                              json=body, timeout=20)
        response.raise_for_status()
        out = response.json()["choices"][0]["message"]["content"].translate(PLAIN).strip()
    except (httpx.HTTPError, KeyError, IndexError, ValueError, AttributeError, TypeError) as error:
        log.warning("LLM rewording failed: %s", type(error).__name__)
        return answer, "template"
    if not out or _facts(out) != _facts(masked):
        return answer, "template"
    return out.replace("CUSTOMER_NAME", name), "groq"
