"""Demo policy library (invented rules for synthetic data) with a small keyword retriever."""
import math
import re

POLICIES = {
    "DEF-1.1": ("Deferral: payment history", "At least 6 instalments must have been paid before a deferral."),
    "DEF-1.2": ("Deferral: no arrears", "A loan with an overdue instalment cannot be deferred."),
    "DEF-1.3": ("Deferral: frequency", "At most 1 deferral is allowed in any 12 month period."),
    "DEF-1.4": ("Deferral: notice", "The request must be made at least 5 days before the due date."),
    "DEF-1.5": ("Deferral: effect on term", "A deferred instalment moves to the end of the term and the maturity date extends by one month."),
    "DEF-1.6": ("Deferral: interest", "Interest for the deferred month is added to the outstanding balance."),
    "DEF-2.1": ("Deferral: approval", "A servicing agent must approve a deferral before it is applied."),
    "DUE-1.1": ("Due date change: history", "At least 3 instalments must have been paid before the due date can change."),
    "DUE-1.2": ("Due date change: no arrears", "The due date cannot change while an instalment is overdue."),
    "DUE-1.3": ("Due date change: allowed days", "The new due date must be between day 1 and day 28 of the month."),
    "DUE-2.1": ("Due date change: approval", "A servicing agent must approve a due date change."),
    "RST-1.1": ("Restructuring", "Loan restructuring for hardship is decided by a supervisor after reviewing income evidence."),
    "PAY-1.1": ("Floating rates", "On a floating rate loan the rate follows the benchmark and a change can alter the instalment or term."),
    "PAY-1.2": ("Late payment", "An overdue instalment may attract a late fee. Fee waivers are decided by staff."),
    "DOC-1.1": ("Deferral documents", "A deferral needs a signed deferral request form and a valid photo identity document (KYC)."),
    "DOC-1.4": ("Medical reason", "If the reason is medical: a medical certificate or a hospital bill."),
    "DOC-2.1": ("Due date change documents", "A due date change needs a signed payment date change request form."),
    "DOC-3.1": ("Hardship documents", "Restructuring needs income proof (last 3 salary slips or income tax return), a signed hardship declaration, 6 months of bank statements and a valid photo identity document."),
    "DOC-4.1": ("New loan documents", "A new loan application needs a valid photo identity document, address proof, income proof and 6 months of bank statements. Applications are handled at a branch."),
}
STOP = set("a an the is are to of for and or in on my i can what how do does be with it me loan please".split())


def _words(text):
    return [w.rstrip("s") for w in re.findall(r"[a-z]+", text.lower()) if w not in STOP]


def clause(clause_id, score=None):
    title, body = POLICIES[clause_id]
    return {"policy_id": clause_id, "title": title, "text": body, **({"score": score} if score is not None else {})}


def search(query, limit=4):
    docs = {cid: _words(f"{t} {b}") for cid, (t, b) in POLICIES.items()}
    terms = set(_words(query))
    scores = {}
    for cid, words in docs.items():
        score = sum(math.log(1 + len(docs) / sum(t in d for d in docs.values())) for t in terms if t in words)
        if score:
            scores[cid] = round(score / math.sqrt(len(words)), 3)
    return [clause(cid, scores[cid]) for cid in sorted(scores, key=scores.get, reverse=True)[:limit]]
