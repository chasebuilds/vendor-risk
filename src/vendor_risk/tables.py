"""Read CSV, xlsx and JSON tables; parse them into records; write safe CSV, JSON and xlsx."""

from __future__ import annotations

import csv
import json
import re
from datetime import date, datetime
from pathlib import Path

from vendor_risk.model import ACCESS_LEVELS, CRITICALITY, DATA_TYPES, Response, RiskException, Vendor

FORMULA_LEADERS = ("=", "+", "-", "@", "\t", "\r", "\n")


# Reading -------------------------------------------------------------------------------------


def _norm_header(h: object) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(h or "").strip().lower()).strip("_")


def read_table(path: str | Path) -> list[dict[str, str]]:
    """Return rows as dicts with normalized lower_snake_case headers and string values."""
    p = Path(path)
    suffix = p.suffix.lower()
    if suffix == ".json":
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict):
            # Accept {"rows": [...]} or the first list value.
            data = data.get("rows") or next((v for v in data.values() if isinstance(v, list)), [])
        if not isinstance(data, list):
            raise ValueError(f"{p.name}: expected a JSON list of objects")
        return [{_norm_header(k): _to_str(v) for k, v in row.items()} for row in data if isinstance(row, dict)]
    if suffix in (".xlsx", ".xlsm"):
        try:
            from openpyxl import load_workbook
        except ImportError as exc:  # pragma: no cover - depends on extras
            raise SystemExit("reading .xlsx needs the xlsx extra: pip install 'vendor-risk[xlsx]'") from exc
        wb = load_workbook(p, read_only=True, data_only=True)
        try:
            rows = list(wb.worksheets[0].iter_rows(values_only=True))
        finally:
            wb.close()
        if not rows:
            return []
        headers = [_norm_header(h) for h in rows[0]]
        out = []
        for r in rows[1:]:
            if r is None or all(v is None or str(v).strip() == "" for v in r):
                continue
            out.append({h: _to_str(v) for h, v in zip(headers, r) if h})
        return out
    with p.open(encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        return [{_norm_header(k): (v or "").strip() for k, v in row.items() if k is not None} for row in reader]


def _to_str(v: object) -> str:
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def parse_date(value: str, where: str = "") -> date | None:
    value = (value or "").strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError as exc:
        raise ValueError(f"{where}: {value!r} is not an ISO date (YYYY-MM-DD)") from exc


def _enum(value: str, allowed: tuple[str, ...], where: str) -> str:
    v = re.sub(r"[^a-z0-9]+", "_", (value or "").strip().lower()).strip("_")
    v = {"user": "user_data", "userdata": "user_data", "prod": "production", "med": "medium", "": "none"}.get(v, v)
    if v not in allowed:
        raise ValueError(f"{where}: {value!r} is not one of {', '.join(allowed)}")
    return v


ANSWER_ALIASES = {
    "yes": "yes", "y": "yes", "true": "yes", "1": "yes",
    "no": "no", "n": "no", "false": "no", "0": "no",
    "partial": "partial", "partially": "partial", "part": "partial", "p": "partial",
    "na": "na", "n_a": "na", "not_applicable": "na", "": "",
}


def parse_answer(value: str, where: str) -> str:
    key = re.sub(r"[^a-z0-9]+", "_", (value or "").strip().lower()).strip("_")
    if key not in ANSWER_ALIASES:
        raise ValueError(f"{where}: answer {value!r} must be yes, no, partial or NA")
    return ANSWER_ALIASES[key]


def parse_vendors(rows: list[dict[str, str]]) -> list[Vendor]:
    out: list[Vendor] = []
    seen: set[str] = set()
    for i, r in enumerate(rows, start=2):
        where = f"inventory row {i}"
        vid = r.get("vendor_id", "").strip()
        if not vid:
            raise ValueError(f"{where}: vendor_id is required")
        if vid in seen:
            raise ValueError(f"{where}: duplicate vendor_id {vid}")
        seen.add(vid)
        out.append(
            Vendor(
                vendor_id=vid,
                name=r.get("vendor", "") or r.get("name", "") or vid,
                service=r.get("service", ""),
                data_types=_enum(r.get("data_types", ""), DATA_TYPES, f"{where} data_types"),
                access_level=_enum(r.get("access_level", ""), ACCESS_LEVELS, f"{where} access_level"),
                criticality=_enum(r.get("criticality", "") or "low", CRITICALITY, f"{where} criticality"),
                owner=r.get("owner", ""),
                website=r.get("website", ""),
                contract_start=parse_date(r.get("contract_start", ""), f"{where} contract_start"),
                contract_end=parse_date(r.get("contract_end", ""), f"{where} contract_end"),
                last_review=parse_date(r.get("last_review", ""), f"{where} last_review"),
            )
        )
    return out


def parse_responses(rows: list[dict[str, str]]) -> list[Response]:
    out = []
    for i, r in enumerate(rows, start=2):
        where = f"responses row {i}"
        vid, qid = r.get("vendor_id", "").strip(), r.get("question_id", "").strip()
        if not vid or not qid:
            raise ValueError(f"{where}: vendor_id and question_id are required")
        assessed = parse_date(r.get("assessed_on", ""), f"{where} assessed_on")
        if assessed is None:
            raise ValueError(f"{where}: assessed_on is required")
        answer = parse_answer(r.get("answer", ""), where)
        if not answer:
            continue  # blank answer = not answered; the scorer treats missing questions as unanswered
        out.append(
            Response(
                vendor_id=vid,
                cycle=r.get("cycle", "").strip() or assessed.isoformat()[:4],
                assessed_on=assessed,
                qid=qid,
                answer=answer,
                evidence_ref=r.get("evidence_ref", ""),
                evidence_date=parse_date(r.get("evidence_date", ""), f"{where} evidence_date"),
                notes=r.get("notes", ""),
            )
        )
    return out


def parse_exceptions(rows: list[dict[str, str]]) -> list[RiskException]:
    out = []
    for i, r in enumerate(rows, start=2):
        where = f"exceptions row {i}"
        eid = r.get("exception_id", "").strip() or f"EX-{i - 1:03d}"
        if not r.get("vendor_id", "").strip():
            raise ValueError(f"{where}: vendor_id is required")
        out.append(
            RiskException(
                exception_id=eid,
                vendor_id=r["vendor_id"].strip(),
                qid=r.get("question_id", "").strip(),
                description=r.get("description", ""),
                approver=r.get("approver", ""),
                approved_on=parse_date(r.get("approved_on", ""), f"{where} approved_on"),
                expires_on=parse_date(r.get("expires_on", ""), f"{where} expires_on"),
                compensating_controls=r.get("compensating_controls", ""),
            )
        )
    return out


# Writing -------------------------------------------------------------------------------------


def safe_cell(value: object) -> object:
    """Neutralize spreadsheet formula injection in untrusted text. Numbers pass through."""
    if isinstance(value, str) and value.startswith(FORMULA_LEADERS):
        return "'" + value
    return value


def _plain(value: object) -> object:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, float):
        return round(value, 2)
    if isinstance(value, (list, tuple)):
        return "; ".join(str(v) for v in value)
    return "" if value is None else value


def write_csv(path: str | Path, rows: list[dict], fields: list[str] | None = None) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fields = fields or (list(rows[0].keys()) if rows else [])
    with p.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: safe_cell(_plain(r.get(k))) for k in fields})
    return p


def _json_default(o: object) -> object:
    if isinstance(o, (date, datetime)):
        return o.isoformat()
    raise TypeError(f"not JSON serializable: {type(o).__name__}")


def to_json(data: object) -> str:
    return json.dumps(data, indent=2, default=_json_default, ensure_ascii=False)


def write_json(path: str | Path, data: object) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(to_json(data) + "\n", encoding="utf-8")
    return p


def write_xlsx(path: str | Path, sheets: dict[str, list[dict]]) -> Path | None:
    """Write one sheet per table. Returns None when openpyxl is not installed."""
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font
    except ImportError:
        return None
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(title=re.sub(r"[\[\]:*?/\\]", "_", name)[:31])
        fields = list(rows[0].keys()) if rows else ["(empty)"]
        ws.append(fields)
        for c in ws[1]:
            c.font = Font(bold=True)
        for r in rows:
            ws.append([safe_cell(_plain(r.get(k))) for k in fields])
            for c in ws[ws.max_row]:
                if isinstance(c.value, str):
                    c.data_type = "s"  # never let openpyxl treat text as a formula
        ws.freeze_panes = "A2"
        for i, k in enumerate(fields, start=1):
            width = max([len(str(k))] + [len(str(_plain(r.get(k)))) for r in rows[:200]])
            ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = min(max(width + 2, 8), 60)
    wb.save(p)
    return p


def safe_filename(text: str) -> str:
    """Filename stem that is valid on Windows and Linux."""
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("._") or "item"
    if stem.upper().split(".")[0] in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
                                       *(f"LPT{i}" for i in range(1, 10))}:
        stem = "_" + stem
    return stem[:80]
