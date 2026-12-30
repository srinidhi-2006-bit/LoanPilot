# LoanPilot

Human-governed loan servicing demo: Streamlit portal (`frontend/`) + FastAPI (`loanpilot/`).
The portal talks to the API only, over HTTP/JSON with a Bearer JWT. All data is synthetic.

## Run (Python 3.11+)
    python -m venv .venv
    .venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
    pip install -r requirements.txt
    copy .env.example .env            # macOS/Linux: cp .env.example .env
    python run.py
Portal: http://localhost:8501 · API docs: http://localhost:8000/docs

## Demo logins (password `Demo@Pass123`)
| Login | Role |
|---|---|
| admin@example.com | Administrator |
| staff.agent | Loan servicing agent |
| staff.supervisor | Supervisor |
| cust.C001 | Customer |

## Scenarios to try
| Customer | Ask | Result |
|---|---|---|
| C001 | Defer next EMI | Eligible, waits for approval (T2) |
| C002 | Defer | Not eligible: overdue |
| C003 | Why did my payment go up? | Floating rate change |
| C003 / C004 | Defer | Not eligible: short history / recent deferral |
| C001 | Restructuring | T3, supervisor only |

Registration: use mobile `9000010002` (C002, no login yet) to see record matching, or any other number to
create a new customer. New customers have no loans; loan origination is outside this project.

Without SMTP settings, e-mails are written to `data/outbox/*.eml`. Open one to get the set-password link.

## Tests
    python -m pytest -q

## Layout
    frontend/            Streamlit portal (app.py, api.py, ui.py, views/)
    loanpilot/api/       routes: auth, admin, servicing
    loanpilot/agents.py  workflow; rules.py eligibility; policies.py policy library
    loanpilot/mailer.py  e-mail; db.py schema and seed data
    tests/

## Limits before any real use
- Policy clauses and eligibility rules are invented for the demo.
- Tested on SQLite and local Postgres, not on a hosted Supabase project. 
- The schema is new. It will not read an existing LoanPilot database; point DATABASE_URL at an empty one.
- The live Groq and SMTP paths are untested.
- Login lockout is kept in memory (one API process). Serve both apps behind HTTPS.
- Refreshing the browser signs the user out.

Start over: stop the app and delete the `data/` folder.
