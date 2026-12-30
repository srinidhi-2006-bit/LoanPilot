import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .. import __version__, db, llm, mailer
from ..config import settings
from . import admin, auth, servicing

log = logging.getLogger("loanpilot")


@asynccontextmanager
async def lifespan(app):
    db.init_db()
    yield


app = FastAPI(title="LoanPilot API", version=__version__, lifespan=lifespan)
for module in (auth, admin, servicing):
    app.include_router(module.router)


@app.exception_handler(Exception)
async def unexpected(request: Request, error: Exception):
    log.exception("Unhandled error on %s", request.url.path)
    return JSONResponse({"detail": "Unexpected server error. See the API log."}, status_code=500)


@app.get("/health")
def health():
    mail = "smtp" if settings.mail_mode == "smtp" and settings.smtp_host else "console"
    if mailer.last_delivery["state"] == "failed":
        mail = "failing"
    return {"db": db.engine.dialect.name, "llm": "groq" if llm.enabled() else "template", "mail": mail,
            "demo_date": str(settings.demo_date), "version": __version__}
