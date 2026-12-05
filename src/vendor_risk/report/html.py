"""Self-contained frosted-glass HTML report. Data is embedded as escaped JSON and rendered with
text escaping in the page, so vendor-supplied text cannot inject markup."""

from __future__ import annotations

import json
from datetime import date, datetime
from importlib.resources import files

MAX_FINDINGS = 120


def _default(o: object) -> object:
    if isinstance(o, (date, datetime)):
        return o.isoformat()
    raise TypeError(type(o).__name__)


def embed_json(data: object) -> str:
    """JSON that is safe inside a <script> element: no '<', '>' or '&' survive literally."""
    s = json.dumps(data, default=_default, ensure_ascii=False, separators=(",", ":"))
    return (s.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def payload(result: dict, title: str = "Vendor risk portfolio") -> dict:
    vendors = result["vendors"]
    findings = [f for f in result["findings"] if f["status"] != "accepted"]
    cal = result["calendar"]
    exc = result["exceptions"]
    high = set(result["portfolio"]["levels"][-2:])
    return {
        "title": title,
        "as_of": result["as_of"],
        "summary": {
            "vendors": len(vendors),
            "assessed": sum(1 for v in vendors if v["assessed"]),
            "t1": sum(1 for v in vendors if v["tier"] == "T1"),
            "high_residual": sum(1 for v in vendors if v["residual_level"] in high),
            "open_findings": len(findings),
            "critical_findings": sum(1 for f in findings if f["severity"] == "critical"),
            "overdue_findings": sum(1 for f in findings if f["overdue"]),
            "overdue_reviews": sum(1 for c in cal if c["review_status"] in ("overdue", "never_reviewed")),
            "renewals_due": sum(1 for c in cal if c["renewal_status"] in ("renewal_due", "ended")),
            "exceptions_expired": sum(1 for e in exc if e["status"] == "expired"),
            "exceptions_expiring": sum(1 for e in exc if e["status"] == "expiring"),
        },
        "heat": result["portfolio"]["heatmap"],
        "tiers": result["portfolio"]["tiers"],
        "levels": result["portfolio"]["levels"],
        "conc": result["portfolio"]["concentration"],
        "trend": result["portfolio"]["trend"],
        "vendors": [{
            "id": v["vendor_id"], "name": v["vendor"], "service": v["service"], "tier": v["tier"],
            "label": v["tier_label"], "points": v["inherent_points"], "index": v["inherent_index"],
            "score": v["score"], "raw": v["raw_score"], "cap": v["cap"], "capped_by": v["capped_by"],
            "residual": v["residual"], "level": v["residual_level"], "open": v["open_findings"],
            "owner": v["owner"], "assessed_on": v["assessed_on"], "rule": v["rule"], "rank": v["rank"],
        } for v in vendors],
        "findings": [{
            "vendor": f["vendor"], "tier": f["tier"], "q": f["question_id"], "domain": f["domain"],
            "sev": f["severity"], "issue": f["issue"], "ask": f["remediation_ask"], "owner": f["owner"],
            "due": f["due"], "overdue": f["overdue"], "status": f["status"], "notes": f["vendor_notes"],
        } for f in findings[:MAX_FINDINGS]],
        "findings_total": len(findings),
        "calendar": [c for c in cal
                     if c["review_status"] != "scheduled" or c["renewal_status"] in ("renewal_due", "ended")],
        "exceptions": exc,
        "warnings": result["warnings"],
    }


def render_html(result: dict, title: str = "Vendor risk portfolio") -> str:
    template = files("vendor_risk").joinpath("report", "template.html").read_text(encoding="utf-8")
    return template.replace("/*__DATA__*/null", embed_json(payload(result, title)), 1)
