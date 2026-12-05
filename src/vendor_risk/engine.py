"""Tie tiering, scoring, findings, exceptions, calendar and portfolio views together."""

from __future__ import annotations

import calendar as _cal
from collections import defaultdict
from datetime import date, timedelta

from vendor_risk.model import Question, Response, RiskException, ScoreResult, Vendor
from vendor_risk.scoring import residual, residual_levels, score_vendor, tier_vendor

SEVERITY_ORDER = ("critical", "high", "medium", "low")


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    year, month = d.year + y, m + 1
    return date(year, month, min(d.day, _cal.monthrange(year, month)[1]))


def group_responses(responses: list[Response]) -> dict[str, dict[str, list[Response]]]:
    """vendor_id -> cycle -> responses. Later rows for the same question win."""
    out: dict[str, dict[str, list[Response]]] = defaultdict(lambda: defaultdict(list))
    for r in responses:
        out[r.vendor_id][r.cycle].append(r)
    return out


def _cycle_date(rows: list[Response]) -> date:
    return max(r.assessed_on for r in rows)


def score_cycle(vendor: Vendor, tier: str, rows: list[Response], questions: list[Question], cfg: dict,
                exceptions: list[RiskException], cycle: str) -> ScoreResult:
    assessed = _cycle_date(rows)
    by_q = {r.qid: r for r in sorted(rows, key=lambda r: r.assessed_on)}
    excepted = {e.qid for e in exceptions if e.vendor_id == vendor.vendor_id and e.active_on(assessed)}
    return score_vendor(vendor.vendor_id, tier, questions, by_q, assessed, cfg, cycle=cycle, excepted_qids=excepted)


def _severity(q: Question, credit: float, cfg: dict) -> str:
    failed = credit <= cfg["scoring"]["credit_no"]
    if q.critical:
        return "critical" if failed else "high"
    if q.weight >= 3:
        return "high" if failed else "medium"
    if q.weight >= 2:
        return "medium" if failed else "low"
    return "low"


ISSUE_TEXT = {
    "fail": "Control not in place",
    "partial": "Control partly in place",
    "stale": "Evidence older than the freshness limit or undated",
    "unanswered": "No answer received",
    "na_invalid": "Answered NA where NA is not accepted",
}


def findings_for(sr: ScoreResult, vendor: Vendor, qmap: dict[str, Question], cfg: dict,
                 exceptions: list[RiskException], as_of: date) -> list[dict]:
    out = []
    due_days = cfg["findings"]["due_days"]
    for qr in sr.questions:
        if qr.credit is None or qr.credit >= cfg["scoring"]["credit_yes"]:
            continue
        q = qmap[qr.qid]
        sev = _severity(q, qr.credit, cfg)
        exc = next((e for e in exceptions if e.vendor_id == vendor.vendor_id and e.qid == q.qid), None)
        status = "open"
        if exc is not None:
            status = "accepted" if exc.active_on(as_of) else "exception_expired"
        due = sr.assessed_on + timedelta(days=int(due_days[sev]))
        out.append({
            "finding_id": f"{vendor.vendor_id}-{q.qid}-{sr.cycle}",
            "vendor_id": vendor.vendor_id,
            "vendor": vendor.name,
            "tier": sr.tier,
            "cycle": sr.cycle,
            "question_id": q.qid,
            "domain": q.domain,
            "critical_control": q.critical,
            "severity": sev,
            "issue": ISSUE_TEXT.get(qr.status, qr.status),
            "answer": qr.answer or "(none)",
            "vendor_notes": qr.notes,
            "remediation_ask": q.ask,
            "owner": vendor.owner,
            "due": due,
            "overdue": status == "open" and due < as_of,
            "status": status,
            "exception_id": exc.exception_id if exc else "",
        })
    out.sort(key=lambda f: (SEVERITY_ORDER.index(f["severity"]), f["due"]))
    return out


def exception_alerts(exceptions: list[RiskException], vendors: dict[str, Vendor], as_of: date, cfg: dict) -> list[dict]:
    warn = int(cfg["calendar"]["exception_warning_days"])
    out = []
    for e in exceptions:
        if e.expires_on is None:
            status, days = "no_expiry", None
        else:
            days = (e.expires_on - as_of).days
            status = "expired" if days < 0 else "expiring" if days <= warn else "active"
        out.append({
            "exception_id": e.exception_id,
            "vendor_id": e.vendor_id,
            "vendor": vendors[e.vendor_id].name if e.vendor_id in vendors else "(unknown vendor)",
            "question_id": e.qid,
            "description": e.description,
            "approver": e.approver,
            "approved_on": e.approved_on,
            "expires_on": e.expires_on,
            "days_left": days,
            "compensating_controls": e.compensating_controls,
            "status": status,
        })
    rank = {"expired": 0, "no_expiry": 1, "expiring": 2, "active": 3}
    out.sort(key=lambda a: (rank[a["status"]], a["days_left"] if a["days_left"] is not None else 0))
    return out


def review_calendar(vendors: list[Vendor], tiers: dict[str, dict], last_assessed: dict[str, date], as_of: date,
                    cfg: dict) -> list[dict]:
    soon = int(cfg["calendar"]["due_soon_days"])
    notice = int(cfg["calendar"]["renewal_notice_days"])
    out = []
    for v in vendors:
        t = tiers[v.vendor_id]
        candidates = [d for d in (v.last_review, last_assessed.get(v.vendor_id)) if d]
        last = max(candidates) if candidates else None
        if last is None:
            nxt, status, days = None, "never_reviewed", None
        else:
            nxt = add_months(last, int(t["review_months"]))
            days = (nxt - as_of).days
            status = "overdue" if days < 0 else "due_soon" if days <= soon else "scheduled"
        if v.contract_end is None:
            renewal, rdays = "no_end_date", None
        else:
            rdays = (v.contract_end - as_of).days
            renewal = "ended" if rdays < 0 else "renewal_due" if rdays <= notice else "ok"
        out.append({
            "vendor_id": v.vendor_id, "vendor": v.name, "tier": t["tier"], "owner": v.owner,
            "review_months": t["review_months"], "last_review": last, "next_review": nxt,
            "review_status": status, "days_to_review": days,
            "contract_end": v.contract_end, "renewal_status": renewal, "days_to_contract_end": rdays,
        })
    rank = {"never_reviewed": 0, "overdue": 1, "due_soon": 2, "scheduled": 3}
    out.sort(key=lambda r: (rank[r["review_status"]],
                            r["days_to_review"] if r["days_to_review"] is not None else -10**6))
    return out


def run(vendors: list[Vendor], responses: list[Response], exceptions: list[RiskException],
        questions: list[Question], cfg: dict, as_of: date) -> dict:
    qmap = {q.qid: q for q in questions}
    vmap = {v.vendor_id: v for v in vendors}
    warnings: list[str] = []
    tiers = {v.vendor_id: tier_vendor(v, cfg) for v in vendors}
    grouped = group_responses(responses)
    for vid in grouped:
        if vid not in vmap:
            warnings.append(f"responses for vendor {vid} which is not in the inventory were ignored")
    unknown_q = sorted({r.qid for r in responses if r.qid not in qmap})
    if unknown_q:
        warnings.append(f"responses to unknown question ids were ignored: {', '.join(unknown_q[:10])}")
    for e in exceptions:
        if e.vendor_id not in vmap:
            warnings.append(f"exception {e.exception_id} names unknown vendor {e.vendor_id}")
        elif e.qid and e.qid not in qmap:
            warnings.append(f"exception {e.exception_id} names unknown question {e.qid}")

    history: list[dict] = []
    latest: dict[str, ScoreResult] = {}
    for v in vendors:
        cycles = grouped.get(v.vendor_id, {})
        t = tiers[v.vendor_id]
        for cycle in sorted(cycles, key=lambda c: _cycle_date(cycles[c])):
            sr = score_cycle(v, t["tier"], cycles[cycle], questions, cfg, exceptions, cycle)
            res, level = residual(t["inherent_index"], sr.score, cfg)
            history.append({"vendor_id": v.vendor_id, "cycle": cycle, "assessed_on": sr.assessed_on,
                            "score": sr.score, "residual": res, "residual_level": level})
            latest[v.vendor_id] = sr

    vendor_rows: list[dict] = []
    findings: list[dict] = []
    for v in vendors:
        t = tiers[v.vendor_id]
        sr = latest.get(v.vendor_id)
        if sr is None:
            # Never assessed: score unknown, residual equals inherent (no credit for controls).
            res, level = residual(t["inherent_index"], 0.0, cfg)
            row = {**t, "owner": v.owner, "cycle": "", "assessed_on": None, "score": None, "raw_score": None,
                   "cap": None, "capped_by": [], "residual": res, "residual_level": level, "assessed": False,
                   "open_findings": 0, "counts": {}, "domain_scores": {}}
        else:
            res, level = residual(t["inherent_index"], sr.score, cfg)
            vf = findings_for(sr, v, qmap, cfg, exceptions, as_of)
            findings.extend(vf)
            row = {**t, "owner": v.owner, "cycle": sr.cycle, "assessed_on": sr.assessed_on, "score": sr.score,
                   "raw_score": sr.raw, "cap": sr.cap, "capped_by": sr.capped_by, "residual": res,
                   "residual_level": level, "assessed": True,
                   "open_findings": sum(1 for f in vf if f["status"] != "accepted"),
                   "counts": sr.counts, "domain_scores": sr.domain_scores}
        vendor_rows.append(row)
    # Ties (common when several vendors sit at the critical-control cap) go to the lower raw score.
    findings.sort(key=lambda f: (SEVERITY_ORDER.index(f["severity"]), -cfg["tiers"][f["tier"]]["rank"], f["due"]))
    vendor_rows.sort(key=lambda r: (-r["residual"], r["raw_score"] if r["raw_score"] is not None else -1.0))
    for i, r in enumerate(vendor_rows, start=1):
        r["rank"] = i

    last_assessed = {vid: sr.assessed_on for vid, sr in latest.items()}
    cal = review_calendar(vendors, tiers, last_assessed, as_of, cfg)
    alerts = exception_alerts(exceptions, vmap, as_of, cfg)
    return {
        "as_of": as_of,
        "vendors": vendor_rows,
        "findings": findings,
        "exceptions": alerts,
        "calendar": cal,
        "history": history,
        "portfolio": portfolio(vendor_rows, vmap, history, cfg),
        "warnings": warnings,
        "latest": latest,
    }


def portfolio(rows: list[dict], vmap: dict[str, Vendor], history: list[dict], cfg: dict) -> dict:
    tiers = sorted(cfg["tiers"], key=lambda t: -cfg["tiers"][t]["rank"])
    levels = residual_levels(cfg)
    heat = {t: dict.fromkeys(levels, 0) for t in tiers}
    for r in rows:
        heat[r["tier"]][r["residual_level"]] += 1
    regulated = [r for r in rows if vmap[r["vendor_id"]].data_types == "regulated"]
    crit_reg = [r for r in regulated if vmap[r["vendor_id"]].criticality == "critical"]
    high_levels = set(levels[-2:])
    concentration = {
        "vendors": len(rows),
        "regulated_data_vendors": len(regulated),
        "critical_vendors_with_regulated_data": len(crit_reg),
        "regulated_with_high_residual": sum(1 for r in regulated if r["residual_level"] in high_levels),
        "regulated_with_production_or_network_access": sum(
            1 for r in regulated if vmap[r["vendor_id"]].access_level in ("production", "network")),
        "by_service": _top_services(rows, vmap),
    }
    by_cycle: dict[str, list[dict]] = defaultdict(list)
    for h in history:
        by_cycle[h["cycle"]].append(h)
    trend = []
    for cycle in sorted(by_cycle):
        hs = by_cycle[cycle]
        scores = sorted(h["score"] for h in hs)
        trend.append({
            "cycle": cycle,
            "assessed": len(hs),
            "mean_score": round(sum(scores) / len(scores), 1),
            "median_score": round(scores[len(scores) // 2] if len(scores) % 2 else
                                  (scores[len(scores) // 2 - 1] + scores[len(scores) // 2]) / 2, 1),
            "high_or_critical_residual": sum(1 for h in hs if h["residual_level"] in high_levels),
        })
    return {"tiers": tiers, "levels": levels, "heatmap": heat, "concentration": concentration, "trend": trend}


def _top_services(rows: list[dict], vmap: dict[str, Vendor]) -> list[dict]:
    counts: dict[str, int] = defaultdict(int)
    for r in rows:
        if r["tier"] in ("T1", "T2"):
            counts[vmap[r["vendor_id"]].service or "(unspecified)"] += 1
    return [{"service": s, "t1_t2_vendors": n} for s, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:8]]
