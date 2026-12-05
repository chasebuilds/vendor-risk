"""Synthetic vendor portfolio generator. Every name is invented; domains are under example.com."""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, timedelta

from vendor_risk.model import Question, Response, RiskException, Vendor

# (service, usual data type, usual access level, builds software)
SERVICES = [
    ("file sync", "confidential", "user_data", True),
    ("payroll", "regulated", "user_data", True),
    ("managed hosting", "confidential", "production", True),
    ("network monitoring", "internal", "network", True),
    ("office cleaning", "none", "none", False),
    ("courier", "internal", "none", False),
    ("help desk ticketing", "internal", "user_data", True),
    ("web analytics", "confidential", "user_data", True),
    ("offsite backup", "regulated", "production", True),
    ("device management", "internal", "network", True),
    ("email filtering", "confidential", "network", True),
    ("print and mail", "internal", "none", False),
    ("e-billing", "confidential", "user_data", True),
    ("benefits admin", "regulated", "user_data", True),
    ("CRM", "confidential", "user_data", True),
    ("build pipeline", "confidential", "production", True),
    ("translation", "confidential", "none", False),
    ("shredding", "regulated", "none", False),
    ("patient scheduling", "regulated", "user_data", True),
    ("DNS hosting", "internal", "network", True),
]
HIGH_RISK_SERVICES = [s for s in SERVICES if s[1] == "regulated" and s[3]]
LOW_RISK_SERVICES = [s for s in SERVICES if s[2] == "none"]
OWNERS = ["it-ops@example.com", "secops@example.com", "finance-it@example.com", "hr-systems@example.com",
          "eng-platform@example.com"]
EVIDENCE = ["SOC report section", "policy PDF", "config export", "screenshot", "pen test summary", "contract clause"]
NOTES_NO = ["Planned for next quarter", "Not in current roadmap", "Handled informally", ""]
NOTES_PARTIAL = ["Rolled out to most teams", "Applies to production only", "In progress", ""]


@dataclass
class Portfolio:
    vendors: list[Vendor]
    responses: list[Response]
    exceptions: list[RiskException]
    truth: dict = field(default_factory=dict)


def _pick(rng: random.Random, usual: str, options: tuple[str, ...], keep: float = 0.8) -> str:
    return usual if rng.random() < keep else rng.choice(options)


def _answer(rng: random.Random, q: Question, quality: float, software: bool) -> str:
    if q.na_allowed and ((q.domain == "secure_sdlc" and not software) or rng.random() < 0.05):
        return "na"
    x = rng.random()
    if x < quality:
        return "yes"
    if x < quality + (1 - quality) * 0.5:
        return "partial"
    return "no"


def generate(n_vendors: int = 60, seed: int = 7, cycles: int = 3, as_of: date = date(2026, 11, 30),
             questions: list[Question] | None = None, weak_fraction: float = 0.1, decoy_fraction: float = 0.1,
             force_critical_fail: bool = True, unassessed_fraction: float = 0.05) -> Portfolio:
    """Build a portfolio with planted weak vendors (high inherent risk, poor controls) and decoys
    (high inherent risk, strong controls). truth lists both so the eval can check where they land."""
    from vendor_risk.config import load_config, load_questions
    from vendor_risk.scoring import in_scope, tier_vendor

    if questions is None:
        questions = load_questions()
    cfg = load_config()
    rng = random.Random(seed)
    ids = [f"V{i:03d}" for i in range(1, n_vendors + 1)]
    n_weak = max(1, round(n_vendors * weak_fraction))
    n_decoy = max(1, round(n_vendors * decoy_fraction))
    shuffled = ids[:]
    rng.shuffle(shuffled)
    weak = set(shuffled[:n_weak])
    decoy = set(shuffled[n_weak:n_weak + n_decoy])
    rest = shuffled[n_weak + n_decoy:]
    unassessed = set(rest[: round(n_vendors * unassessed_fraction)])

    vendors, responses, exceptions = [], [], []
    for vid in ids:
        num = int(vid[1:])
        if vid in weak or vid in decoy:
            pool = HIGH_RISK_SERVICES
        elif vid in unassessed:
            pool = LOW_RISK_SERVICES
        else:
            pool = SERVICES
        service, dt, acc, software = pool[rng.randrange(len(pool))]
        data_types = _pick(rng, dt, ("none", "internal", "confidential", "regulated"))
        access = _pick(rng, acc, ("none", "user_data", "production", "network"))
        crit = rng.choices(("low", "medium", "high", "critical"), weights=(3, 4, 3, 1))[0]
        if vid in weak or vid in decoy:
            data_types, access = "regulated", rng.choice(("production", "user_data", "network"))
            crit = rng.choice(("high", "critical"))
        if vid in unassessed:
            data_types, access, crit = rng.choice(("none", "internal")), "none", "low"
        start = as_of - timedelta(days=rng.randint(200, 1500))
        end = as_of + timedelta(days=rng.randint(-40, 700))
        vendor = Vendor(
            vendor_id=vid, name=f"Vendor {num:03d} ({service})", service=service, data_types=data_types,
            access_level=access, criticality=crit, owner=rng.choice(OWNERS),
            website=f"vendor{num:03d}.example.com", contract_start=start, contract_end=end,
        )
        vendors.append(vendor)
        # Each vendor gets the questionnaire depth its inherent tier calls for.
        sent = in_scope(questions, cfg["tiers"][tier_vendor(vendor, cfg)["tier"]]["depth"])
        if vid in unassessed:
            continue
        if vid in weak:
            quality = rng.uniform(0.15, 0.4)
        elif vid in decoy:
            quality = rng.uniform(0.9, 0.99)
        else:
            quality = rng.uniform(0.5, 0.97)
        n_cyc = cycles if rng.random() < 0.8 else max(1, cycles - 1)
        crit_sent = [q for q in sent if q.critical]
        forced = rng.choice(crit_sent) if (vid in weak and force_critical_fail and crit_sent) else None
        for c in range(n_cyc):
            year = as_of.year - (n_cyc - 1 - c)
            assessed = date(year, 1, 1) + timedelta(days=rng.randint(10, 320))
            if assessed > as_of:
                assessed = as_of - timedelta(days=rng.randint(5, 60))
            # Quality drifts up a little each cycle, with noise.
            q_now = min(0.99, max(0.05, quality - 0.06 * (n_cyc - 1 - c) + rng.uniform(-0.04, 0.04)))
            for q in sent:
                ans = _answer(rng, q, q_now, software)
                if forced is not None and q.qid == forced.qid:
                    ans = "no"
                if rng.random() < 0.02 and forced is None:
                    continue  # unanswered
                ev_date = None
                ref = ""
                if ans in ("yes", "partial"):
                    ref = f"{rng.choice(EVIDENCE)} {vid}-{q.qid}"
                    if rng.random() > 0.04:
                        ev_date = assessed - timedelta(days=int(rng.expovariate(1 / 170)))
                note = rng.choice(NOTES_NO) if ans == "no" else rng.choice(NOTES_PARTIAL) if ans == "partial" else ""
                responses.append(Response(vendor_id=vid, cycle=str(year), assessed_on=assessed, qid=q.qid,
                                          answer=ans, evidence_ref=ref, evidence_date=ev_date, notes=note))

    # A handful of accepted-risk exceptions on failed answers in the latest cycle.
    latest_fail: dict[str, list[Response]] = {}
    latest_cycle = {}
    for r in responses:
        if r.cycle >= latest_cycle.get(r.vendor_id, ""):
            latest_cycle[r.vendor_id] = r.cycle
    for r in responses:
        if r.cycle == latest_cycle[r.vendor_id] and r.answer in ("no", "partial") and r.vendor_id not in weak:
            latest_fail.setdefault(r.vendor_id, []).append(r)
    candidates = sorted(latest_fail)
    rng.shuffle(candidates)
    approvers = ["CISO", "IT Director", "Risk Committee"]
    for i, vid in enumerate(candidates[: max(2, n_vendors // 12)], start=1):
        r = rng.choice(latest_fail[vid])
        approved = r.assessed_on + timedelta(days=rng.randint(5, 40))
        expires = as_of + timedelta(days=rng.choice([-20, 12, 25, 90, 200]))
        exceptions.append(RiskException(
            exception_id=f"EX-{i:03d}", vendor_id=vid, qid=r.qid,
            description=f"Accepted gap on {r.qid} pending vendor roadmap",
            approver=rng.choice(approvers), approved_on=approved, expires_on=expires,
            compensating_controls=rng.choice(["Extra monitoring on our side", "Data minimized before sharing",
                                              "Quarterly check-in with vendor", "Access limited by our proxy"]),
        ))
    truth = {"weak": sorted(weak), "decoy": sorted(decoy), "unassessed": sorted(unassessed), "seed": seed}
    return Portfolio(vendors, responses, exceptions, truth)


def vendor_rows(vendors: list[Vendor]) -> list[dict]:
    return [{
        "vendor_id": v.vendor_id, "vendor": v.name, "service": v.service, "website": v.website,
        "data_types": v.data_types, "access_level": v.access_level, "criticality": v.criticality,
        "contract_start": v.contract_start, "contract_end": v.contract_end, "owner": v.owner,
        "last_review": v.last_review,
    } for v in vendors]


def response_rows(responses: list[Response]) -> list[dict]:
    return [{
        "vendor_id": r.vendor_id, "cycle": r.cycle, "assessed_on": r.assessed_on, "question_id": r.qid,
        "answer": r.answer, "evidence_ref": r.evidence_ref, "evidence_date": r.evidence_date, "notes": r.notes,
    } for r in responses]


def exception_rows(exceptions: list[RiskException]) -> list[dict]:
    return [{
        "exception_id": e.exception_id, "vendor_id": e.vendor_id, "question_id": e.qid,
        "description": e.description, "approver": e.approver, "approved_on": e.approved_on,
        "expires_on": e.expires_on, "compensating_controls": e.compensating_controls,
    } for e in exceptions]
