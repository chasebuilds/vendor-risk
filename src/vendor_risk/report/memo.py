"""Markdown vendor summary memo."""

from __future__ import annotations

import re
from datetime import date

_MD_SPECIAL = re.compile(r"([\\`*_\[\]<>|#])")


def md(text: object) -> str:
    """Escape untrusted text for a Markdown table cell or line."""
    s = "" if text is None else str(text)
    s = re.sub(r"[\r\n\t]+", " ", s)
    return _MD_SPECIAL.sub(r"\\\1", s).strip()


def _fmt(v: object) -> str:
    if v is None or v == "":
        return "n/a"
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, float):
        return f"{v:.1f}"
    return str(v)


def vendor_memo(row: dict, findings: list[dict], exceptions: list[dict], cal: dict | None, as_of: date) -> str:
    lines = [
        f"# Vendor risk summary: {md(row['vendor'])}",
        "",
        f"Prepared {as_of.isoformat()} by vendor-risk. Scores are a transparent heuristic, not a validated risk model.",
        "",
        "| Item | Value |",
        "|---|---|",
        f"| Vendor ID | {md(row['vendor_id'])} |",
        f"| Service | {md(row['service'])} |",
        f"| Data handled | {md(row['data_types'])} |",
        f"| Access level | {md(row['access_level'])} |",
        f"| Business criticality | {md(row['criticality'])} |",
        f"| Owner | {md(row.get('owner'))} |",
        f"| Inherent tier | {row['tier']} ({row['tier_label']}), rule: {md(row['rule'])} |",
        f"| Inherent points / index | {row['inherent_points']} / {_fmt(row['inherent_index'])} |",
        f"| Questionnaire depth | {row['depth']} |",
        f"| Latest cycle | {md(row.get('cycle')) or 'never assessed'} ({_fmt(row.get('assessed_on'))}) |",
        f"| Control score | {_fmt(row.get('score'))} (raw {_fmt(row.get('raw_score'))}, cap {_fmt(row.get('cap'))}) |",
        f"| Residual risk | {_fmt(row['residual'])} ({row['residual_level']}) |",
        "",
    ]
    if row.get("capped_by"):
        lines += [f"Score capped by critical controls: {', '.join(md(q) for q in row['capped_by'])}.", ""]
    if row.get("domain_scores"):
        lines += ["## Domain scores", "", "| Domain | Score |", "|---|---:|"]
        lines += [f"| {md(d)} | {_fmt(s)} |" for d, s in sorted(row["domain_scores"].items())]
        lines.append("")
    lines += ["## Findings", ""]
    if findings:
        lines += ["| Severity | Question | Issue | Remediation ask | Due | Status |", "|---|---|---|---|---|---|"]
        lines += [
            f"| {f['severity']} | {md(f['question_id'])} | {md(f['issue'])} | {md(f['remediation_ask'])} | "
            f"{_fmt(f['due'])}{' (overdue)' if f['overdue'] else ''} | {md(f['status'])} |"
            for f in findings
        ]
    else:
        lines.append("No open findings." if row.get("assessed") else "Not assessed yet; send the questionnaire.")
    lines.append("")
    if exceptions:
        lines += ["## Accepted risks", "", "| ID | Question | Approver | Expires | Status | Compensating controls |",
                  "|---|---|---|---|---|---|"]
        lines += [
            f"| {md(e['exception_id'])} | {md(e['question_id'])} | {md(e['approver'])} | {_fmt(e['expires_on'])} | "
            f"{e['status']} | {md(e['compensating_controls'])} |"
            for e in exceptions
        ]
        lines.append("")
    if cal:
        lines += ["## Schedule", "",
                  f"- Next review: {_fmt(cal['next_review'])} ({cal['review_status'].replace('_', ' ')})",
                  f"- Contract end: {_fmt(cal['contract_end'])} ({cal['renewal_status'].replace('_', ' ')})", ""]
    return "\n".join(lines)
