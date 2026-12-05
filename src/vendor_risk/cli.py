"""Command line interface: vendor-risk generate | tier | score | calendar | report | eval."""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from vendor_risk import __version__
from vendor_risk.config import load_config, load_questions
from vendor_risk.engine import run
from vendor_risk.scoring import tier_vendor
from vendor_risk.tables import (
    parse_exceptions,
    parse_responses,
    parse_vendors,
    read_table,
    safe_filename,
    write_csv,
    write_json,
    write_xlsx,
)

VENDOR_FIELDS = ["rank", "vendor_id", "vendor", "service", "owner", "data_types", "access_level", "criticality",
                 "inherent_points", "inherent_index", "tier", "tier_label", "depth", "rule", "cycle", "assessed_on",
                 "raw_score", "cap", "capped_by", "score", "residual", "residual_level", "open_findings"]
TIER_FIELDS = ["vendor_id", "vendor", "service", "data_types", "access_level", "criticality", "inherent_points",
               "inherent_index", "tier", "tier_label", "depth", "review_months", "rule"]
FINDING_FIELDS = ["finding_id", "vendor_id", "vendor", "tier", "cycle", "question_id", "domain", "critical_control",
                  "severity", "issue", "answer", "vendor_notes", "remediation_ask", "owner", "due", "overdue",
                  "status", "exception_id"]
CAL_FIELDS = ["vendor_id", "vendor", "tier", "owner", "review_months", "last_review", "next_review", "review_status",
              "days_to_review", "contract_end", "renewal_status", "days_to_contract_end"]
EXC_FIELDS = ["exception_id", "vendor_id", "vendor", "question_id", "description", "approver", "approved_on",
              "expires_on", "days_left", "status", "compensating_controls"]


def _date(s: str) -> date:
    try:
        return date.fromisoformat(s)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"{s!r} is not a date (YYYY-MM-DD)") from exc


def _common(p: argparse.ArgumentParser, responses: bool = True) -> None:
    p.add_argument("--inventory", required=True, type=Path, help="vendor inventory (.csv, .xlsx or .json)")
    if responses:
        p.add_argument("--responses", type=Path, help="questionnaire responses (.csv, .xlsx or .json)")
        p.add_argument("--exceptions", type=Path, help="exception register (.csv, .xlsx or .json)")
    p.add_argument("--config", type=Path, help="TOML config overriding the defaults")
    p.add_argument("--questions", type=Path, help="TOML question bank replacing the built-in one")


def _load(args: argparse.Namespace, as_of: date) -> tuple[dict, dict]:
    cfg = load_config(args.config)
    questions = load_questions(args.questions)
    vendors = parse_vendors(read_table(args.inventory))
    responses = parse_responses(read_table(args.responses)) if getattr(args, "responses", None) else []
    exceptions = parse_exceptions(read_table(args.exceptions)) if getattr(args, "exceptions", None) else []
    return run(vendors, responses, exceptions, questions, cfg, as_of), cfg


def _write_tables(result: dict, out: Path) -> list[Path]:
    written = [
        write_csv(out / "vendors.csv", result["vendors"], VENDOR_FIELDS),
        write_csv(out / "findings.csv", result["findings"], FINDING_FIELDS),
        write_csv(out / "calendar.csv", result["calendar"], CAL_FIELDS),
        write_csv(out / "exceptions.csv", result["exceptions"], EXC_FIELDS),
        write_csv(out / "history.csv", result["history"]),
        write_json(out / "results.json", {k: v for k, v in result.items() if k != "latest"}),
    ]
    return written


def cmd_generate(args: argparse.Namespace) -> int:
    from vendor_risk.generate import exception_rows, generate, response_rows, vendor_rows

    p = generate(n_vendors=args.vendors, seed=args.seed, cycles=args.cycles, as_of=args.as_of)
    out = args.out
    files = [
        write_csv(out / "inventory.csv", vendor_rows(p.vendors)),
        write_csv(out / "responses.csv", response_rows(p.responses)),
        write_csv(out / "exceptions.csv", exception_rows(p.exceptions)),
    ]
    if args.truth:
        files.append(write_json(out / "scenario_truth.json", p.truth))
    for f in files:
        print(f"wrote {f}")
    return 0


def cmd_tier(args: argparse.Namespace) -> int:
    cfg = load_config(args.config)
    vendors = parse_vendors(read_table(args.inventory))
    rows = [tier_vendor(v, cfg) for v in vendors]
    if args.out:
        write_csv(args.out, rows, TIER_FIELDS)
        print(f"wrote {args.out}")
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["tier"]] = counts.get(r["tier"], 0) + 1
    for t in sorted(cfg["tiers"]):
        tc = cfg["tiers"][t]
        print(f"{t} {tc['label']:<9} depth={tc['depth']:<8} review every {tc['review_months']:>2} months: "
              f"{counts.get(t, 0)} vendors")
    return 0


def cmd_score(args: argparse.Namespace) -> int:
    result, _ = _load(args, args.as_of)
    for w in result["warnings"]:
        print(f"warning: {w}", file=sys.stderr)
    if args.out:
        for f in _write_tables(result, args.out):
            print(f"wrote {f}")
    print(f"{'rank':>4}  {'vendor':<40} tier  score  residual")
    for r in result["vendors"][: args.top]:
        score = "  n/a" if r["score"] is None else f"{r['score']:5.1f}"
        print(f"{r['rank']:>4}  {r['vendor'][:40]:<40} {r['tier']:<4} {score}  "
              f"{r['residual']:6.1f} {r['residual_level']}")
    return 0


def cmd_calendar(args: argparse.Namespace) -> int:
    result, _ = _load(args, args.as_of)
    rows = result["calendar"]
    if args.out:
        write_csv(args.out, rows, CAL_FIELDS)
        print(f"wrote {args.out}")
    due = [r for r in rows if r["review_status"] != "scheduled"]
    print(f"Reviews as of {args.as_of}: {len(due)} need action")
    for r in due:
        when = r["next_review"].isoformat() if r["next_review"] else "never reviewed"
        print(f"  {r['review_status']:<15} {r['tier']}  {r['vendor'][:40]:<40} {when}")
    renew = [r for r in rows if r["renewal_status"] in ("renewal_due", "ended")]
    print(f"Contracts ending within notice window or already ended: {len(renew)}")
    for r in renew:
        print(f"  {r['renewal_status']:<15} {r['vendor'][:40]:<40} {r['contract_end']}")
    alerts = [e for e in result["exceptions"] if e["status"] in ("expired", "expiring", "no_expiry")]
    print(f"Exception alerts: {len(alerts)}")
    for e in alerts:
        print(f"  {e['status']:<15} {e['exception_id']} {e['vendor'][:40]} {e['question_id']} "
              f"expires {e['expires_on']}")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    from vendor_risk.report.html import render_html
    from vendor_risk.report.memo import vendor_memo

    result, _ = _load(args, args.as_of)
    out: Path = args.out
    written = _write_tables(result, out)
    sheets = {
        "Vendors": [{k: r.get(k) for k in VENDOR_FIELDS} for r in result["vendors"]],
        "Findings": [{k: f.get(k) for k in FINDING_FIELDS} for f in result["findings"]],
        "Calendar": result["calendar"],
        "Exceptions": [{k: e.get(k) for k in EXC_FIELDS} for e in result["exceptions"]],
        "Trend": result["portfolio"]["trend"],
        "Heatmap": [{"tier": t, **cells} for t, cells in result["portfolio"]["heatmap"].items()],
    }
    xlsx = write_xlsx(out / "vendor_risk.xlsx", sheets)
    if xlsx:
        written.append(xlsx)
    else:
        print("note: openpyxl not installed, skipped the xlsx workbook (pip install 'vendor-risk[xlsx]')")
    memo_dir = out / "memos"
    memo_dir.mkdir(parents=True, exist_ok=True)
    cal = {c["vendor_id"]: c for c in result["calendar"]}
    memo_rows = result["vendors"] if args.memos == "all" else result["vendors"][: int(args.memos)]
    for r in memo_rows:
        vf = [f for f in result["findings"] if f["vendor_id"] == r["vendor_id"]]
        ve = [e for e in result["exceptions"] if e["vendor_id"] == r["vendor_id"]]
        path = memo_dir / f"{safe_filename(r['vendor_id'])}.md"
        path.write_text(vendor_memo(r, vf, ve, cal.get(r["vendor_id"]), result["as_of"]), encoding="utf-8")
    html = out / "report.html"
    html.write_text(render_html(result, args.title), encoding="utf-8")
    written.append(html)
    for f in written:
        print(f"wrote {f}")
    print(f"wrote {len(memo_rows)} memos to {memo_dir}")
    for w in result["warnings"]:
        print(f"warning: {w}", file=sys.stderr)
    return 0


def cmd_eval(args: argparse.Namespace) -> int:
    from vendor_risk.evaluate import markdown, run_all

    ev = run_all(trials=args.trials, n_vendors=args.vendors)
    text = markdown(ev)
    print(text)
    if args.out:
        write_json(args.out / "eval.json", ev)
        (args.out / "eval.md").write_text(text, encoding="utf-8")
        print(f"wrote {args.out / 'eval.json'} and eval.md")
    p = ev["properties"]
    return 1 if (p["monotonic_violations"] or p["cap_violations"] or p["partial_cap_violations"]) else 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="vendor-risk", description=__doc__)
    ap.add_argument("--version", action="version", version=f"vendor-risk {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("generate", help="write a synthetic portfolio (fictional vendors, example.com)")
    g.add_argument("--out", type=Path, default=Path("examples"))
    g.add_argument("--vendors", type=int, default=40)
    g.add_argument("--seed", type=int, default=7)
    g.add_argument("--cycles", type=int, default=3)
    g.add_argument("--as-of", type=_date, default=date(2026, 11, 30))
    g.add_argument("--truth", action="store_true", help="also write scenario_truth.json (planted weak vendors)")
    g.set_defaults(func=cmd_generate)

    t = sub.add_parser("tier", help="inherent risk tier per vendor from the inventory")
    _common(t, responses=False)
    t.add_argument("--out", type=Path, help="CSV path for the tier table")
    t.set_defaults(func=cmd_tier)

    s = sub.add_parser("score", help="score questionnaires and rank vendors by residual risk")
    _common(s)
    s.add_argument("--as-of", type=_date, default=date.today())
    s.add_argument("--out", type=Path, help="directory for CSV and JSON outputs")
    s.add_argument("--top", type=int, default=15)
    s.set_defaults(func=cmd_score)

    c = sub.add_parser("calendar", help="reviews due, contract renewals and exception expiries")
    _common(c)
    c.add_argument("--as-of", type=_date, default=date.today())
    c.add_argument("--out", type=Path, help="CSV path for the full calendar")
    c.set_defaults(func=cmd_calendar)

    r = sub.add_parser("report", help="CSV, JSON, xlsx, markdown memos and the HTML report")
    _common(r)
    r.add_argument("--as-of", type=_date, default=date.today())
    r.add_argument("--out", type=Path, default=Path("out"))
    r.add_argument("--title", default="Vendor risk portfolio")
    r.add_argument("--memos", default="all", help="'all' or the number of top-residual vendors to write memos for")
    r.set_defaults(func=cmd_report)

    e = sub.add_parser("eval", help="property checks, planted scenario and weight sensitivity")
    e.add_argument("--trials", type=int, default=3000)
    e.add_argument("--vendors", type=int, default=200)
    e.add_argument("--out", type=Path)
    e.set_defaults(func=cmd_eval)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    try:
        return args.func(args)
    except (ValueError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
