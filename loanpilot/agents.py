"""Orchestrated servicing workflow: classify, gather context, retrieve policy, calculate, draft, gate."""
import re
import time
import uuid
from datetime import date

from sqlalchemy import insert, select

from . import db, llm, policies, rules

IN_SCOPE = r"loan|emi|instal?ment|pay|due|defer|restructur|hardship|balance|outstanding|rate|interest|fee|document|kyc|statement|foreclos|prepay|job|income"


def classify(text):
    t = text.lower()
    if re.search(r"document|paperwork|proof", t):
        return "documents"
    if re.search(r"how many|how often|what is the (rule|policy)|is allowed|are allowed|policy", t):
        return "policy_question"
    if re.search(r"restructur|hardship plan|reduce (my )?emi|modify", t):
        return "restructure"
    if re.search(r"defer|postpone|skip|payment holiday", t):
        return "deferral"
    if re.search(r"(change|move|shift).*(date|day)|due date to", t):
        return "due_date_change"
    if re.search(r"why.*(payment|emi|instal?ment).*(up|increase|change|higher)|went up|rate change", t):
        return "payment_change"
    if re.search(r"balance|outstanding|next (due|payment|emi)|how much", t):
        return "balance"
    return "other" if re.search(IN_SCOPE, t) else "out_of_scope"


def money(value):
    whole = f"{round(value):d}"
    head, tail = whole[:-3], whole[-3:]
    head = re.sub(r"(\d)(?=(\d\d)+$)", r"\1,", head)
    return f"₹{head + ',' if head else ''}{tail}"


def nice(day):
    d = date.fromisoformat(str(day))
    return f"{d.day} {d:%b %Y}"


def cite(ids):
    return " ".join(f"[{i}]" for i in ids)


class Run:
    def __init__(self, conn, user, customer):
        self.conn, self.user, self.customer = conn, user, customer
        self.run_id = "RUN-" + uuid.uuid4().hex[:10].upper()
        self.trace, self.clock = [], time.perf_counter()

    def step(self, agent, action, detail):
        now = time.perf_counter()
        self.trace.append({"agent": agent, "step": action, "ms": round((now - self.clock) * 1000), "detail": detail})
        self.clock = now
        db.audit(self.conn, agent, "agent_step", detail, self.run_id, self.customer["customer_id"])


def run(conn, user, customer, request, loan_id=None):
    r = Run(conn, user, customer)
    name = customer["name"]
    intent = classify(request)
    r.step("Orchestrator", "classify", f"Intent '{intent}'")
    out = {"run_id": r.run_id, "intent": intent, "tier": 1, "status": "answered", "answer": "", "citations": [],
           "policy_checks": [], "documents": [], "proposed_action": None, "draft_reply": None, "approval_id": None}

    def finish(wording=True):
        out["answer"], out["wording_source"] = llm.reword(out["answer"], name) if wording else (out["answer"], "template")
        r.step("Orchestrator", "compose", f"Status '{out['status']}', {len(out['citations'])} citation(s)")
        out["trace"] = r.trace
        db.audit(conn, user["user_id"], "run_completed", f"{out['status']}: {intent}", r.run_id, customer["customer_id"])
        return out

    if intent == "out_of_scope":
        out.update(status="refused", answer="I can only help with loan servicing: payments, due dates, deferrals, "
                                            "restructuring, balances, documents and policy.")
        return finish(False)

    if intent in ("documents", "policy_question", "other"):
        if intent == "documents" and re.search(r"new|start|apply|take", request.lower()):
            hits = [policies.clause("DOC-4.1")]
        else:
            hits = policies.search(request + (" documents" if intent == "documents" else ""))
        out["citations"] = hits
        r.step("Policy Interpreter", "policy", f"Retrieved {len(hits)} clause(s)")
        if hits:
            out["answer"] = "From the policy library: " + " ".join(f"{h['text']} [{h['policy_id']}]" for h in hits[:3])
        else:
            out.update(status="needs_info", answer="Please say what you need, for example a deferral, a due date "
                                                  "change or your balance.")
        return finish(False)

    my_loans = db.many(conn, select(db.loans).where(db.loans.c.customer_id == customer["customer_id"],
                                                    db.loans.c.status == "active"))
    if not my_loans:
        out.update(status="not_eligible", citations=[policies.clause("DOC-4.1")],
                   answer=f"{name} has no active loan on file, so this request cannot be assessed. You can still ask "
                          "about policies or the documents needed for a new loan. For a new application, visit a branch.")
        return finish(False)
    chosen = [x for x in my_loans if x["loan_id"] == loan_id] if loan_id else my_loans
    if len(chosen) != 1:
        out.update(status="needs_info", answer="Please choose which loan you mean: "
                                               + ", ".join(f"{x['loan_id']} ({x['product']})" for x in my_loans) + ".")
        return finish(False)
    loan = chosen[0]
    ctx = rules.loan_context(conn, loan)
    upcoming = ctx["next"]
    r.step("Context Investigator", "context",
           f"{loan['loan_id']} {loan['product']}: outstanding {money(loan['outstanding'])}, {ctx['paid']} instalments paid")
    on_file = {d["doc_type"] for d in db.many(conn, select(db.documents).where(db.documents.c.customer_id == customer["customer_id"]))}

    def need(*items):
        out["documents"] = [{"label": label, "status": "on_file" if key in on_file else "to_collect", "clause_id": c}
                            for label, key, c in items]

    if intent == "balance":
        nxt = f" The next instalment of {money(upcoming['amount_due'])} is due {nice(upcoming['due_date'])}." if upcoming else ""
        out["answer"] = f"The outstanding balance on loan {loan['loan_id']} ({loan['product']}) is {money(loan['outstanding'])}.{nxt}"
        return finish()

    if intent == "payment_change":
        out["citations"] = [policies.clause("PAY-1.1")]
        if loan["previous_rate"]:
            out["answer"] = (f"Loan {loan['loan_id']} has a floating rate. It changed from {loan['previous_rate']}% to "
                             f"{loan['interest_rate']}% on {nice(loan['rate_changed_on'])} [PAY-1.1].")
        else:
            out["answer"] = (f"No rate change is recorded on loan {loan['loan_id']}. It has a {loan['rate_type']} rate of "
                             f"{loan['interest_rate']}% and an instalment of {money(loan['emi'])}. If you were charged a "
                             "different amount, contact the servicing team.")
        return finish()

    params = {}
    if intent == "restructure":
        action, tier, ids = "restructure_review", 3, ["RST-1.1", "DOC-3.1"]
        need(("Valid photo identity document", "kyc_photo_id", "DOC-3.1"), ("Income proof", "income_proof", "DOC-3.1"),
             ("Signed hardship declaration", "hardship_declaration", "DOC-3.1"), ("6 months of bank statements", "bank_statements", "DOC-3.1"))
    elif intent == "deferral":
        action, tier, ids = "defer_payment", 2, [f"DEF-1.{i}" for i in range(1, 7)] + ["DEF-2.1", "DOC-1.1"]
        need(("Signed deferral request form", "deferral_form", "DOC-1.1"), ("Valid photo identity document", "kyc_photo_id", "DOC-1.1"))
    else:
        action, tier, ids = "change_due_date", 2, ["DUE-1.1", "DUE-1.2", "DUE-1.3", "DUE-2.1", "DOC-2.1"]
        found = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\b", request)
        if not found:
            out.update(status="needs_info", answer="Which day of the month (1 to 28) should the instalment fall due?")
            return finish(False)
        params = {"day": int(found.group(1))}
        need(("Signed payment date change request form", "date_change_form", "DOC-2.1"))

    out["tier"] = tier
    out["citations"] = [policies.clause(i) for i in ids]
    r.step("Policy Interpreter", "policy", f"Retrieved {len(ids)} clause(s): {', '.join(ids)}")
    checks, _ = rules.evaluate(conn, loan, action, params)
    out["policy_checks"] = checks
    failed = [c for c in checks if not c["passed"]]
    r.step("Eligibility Calculator", "calculate",
           f"Not eligible: {len(failed)} check(s) failed" if failed else f"Eligible: all {len(checks)} checks pass")
    first = name.split()[0]
    if failed:
        out["status"] = "not_eligible"
        reasons = "; ".join(f"{c['check'].lower()} ({c['detail']}) [{c['clause']}]" for c in failed if c["clause"] != "LOAN")
        out["answer"] = f"{name} is not eligible on loan {loan['loan_id']}. Failed: {reasons or 'no upcoming instalment'}."
        out["draft_reply"] = (f"Dear {first},\n\nThank you for your request. We are unable to approve it at present. "
                              "Our team can explain the reasons and other options.\n\nRegards,\nLoan Servicing Team")
        return finish()

    if action == "defer_payment":
        interest = loan["outstanding"] * loan["interest_rate"] / 1200
        new_maturity = db.add_months(date.fromisoformat(loan["maturity_date"]), 1)
        summary = (f"Defer the {nice(upcoming['due_date'])} instalment of {money(upcoming['amount_due'])} "
                   f"on loan {loan['loan_id']}.")
        out["answer"] = (f"{name} is eligible to defer the next instalment on loan {loan['loan_id']}. All {len(checks)} "
                         f"policy checks pass {cite(['DEF-1.1', 'DEF-1.2', 'DEF-1.3', 'DEF-1.4'])}. The instalment moves to "
                         f"the end of the term: maturity extends to {nice(new_maturity)} [DEF-1.5], and {money(interest)} "
                         f"of interest is added to the balance, which becomes {money(loan['outstanding'] + interest)} "
                         "[DEF-1.6]. Staff must approve before anything changes [DEF-2.1].")
        params = {"payment_id": upcoming["payment_id"]}
    elif action == "change_due_date":
        summary = f"Change the due day of loan {loan['loan_id']} to day {params['day']} of the month."
        out["answer"] = f"{name} is eligible. {summary} Staff must approve before anything changes [DUE-2.1]."
    else:
        summary = f"Open a hardship restructuring review for loan {loan['loan_id']}."
        out["answer"] = (f"Restructuring needs a supervisor decision [RST-1.1]. A review request has been prepared for "
                         f"{name}. Please collect the listed documents [DOC-3.1]. No loan terms change at this stage.")

    missing = [d["label"] for d in out["documents"] if d["status"] != "on_file"]
    out["draft_reply"] = (f"Dear {first},\n\nThank you for your request. It is being reviewed.\n"
                          + ("\nPlease send:\n" + "".join(f"- {m}\n" for m in missing) if missing else "")
                          + "\nNothing changes on your loan until a member of our team approves it."
                          + "\n\nRegards,\nLoan Servicing Team")
    existing = db.one(conn, select(db.approvals).where(db.approvals.c.loan_id == loan["loan_id"],
                                                       db.approvals.c.action == action, db.approvals.c.status == "pending"))
    if existing and existing["params"] == params:
        approval_id = existing["approval_id"]
        r.step("Approval Gate", "gate", f"Already waiting for approval as {approval_id}")
    else:
        approval_id = "APR-" + uuid.uuid4().hex[:8].upper()
        conn.execute(insert(db.approvals).values(
            approval_id=approval_id, run_id=r.run_id, customer_id=customer["customer_id"], loan_id=loan["loan_id"],
            action=action, tier=tier, summary=summary, params=params, status="pending",
            requested_by=user["user_id"], created_at=db.now()))
        r.step("Approval Gate", "gate", f"T{tier} approval {approval_id} created")
    out.update(status="awaiting_approval", approval_id=approval_id, proposed_action=summary)
    return finish()
