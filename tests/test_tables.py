import csv
import json

import pytest

from vendor_risk.tables import (
    parse_answer,
    parse_responses,
    parse_vendors,
    read_table,
    safe_cell,
    safe_filename,
    write_csv,
    write_xlsx,
)

INV = [{"vendor_id": "V1", "vendor": "Vendor 001 (file sync)", "data_types": "Regulated", "access_level": "User Data",
        "criticality": "HIGH", "contract_end": "2027-01-31"}]


@pytest.mark.parametrize("bad", ["=1+1", "+cmd", "-2+3", "@SUM(A1)", "\tx", "\rx"])
def test_safe_cell_neutralizes_formulas(bad):
    assert safe_cell(bad).startswith("'")


def test_safe_cell_leaves_numbers_and_plain_text():
    assert safe_cell(-5) == -5
    assert safe_cell("plain") == "plain"


def test_csv_export_guards_formulas(tmp_path):
    p = write_csv(tmp_path / "o.csv", [{"a": "=HYPERLINK(\"http://x\")", "b": 3}])
    rows = list(csv.DictReader(p.open(encoding="utf-8", newline="")))
    assert rows[0]["a"].startswith("'=")
    assert rows[0]["b"] == "3"


def test_xlsx_export_stores_text_not_formula(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    p = write_xlsx(tmp_path / "o.xlsx", {"S": [{"a": "=1+1", "b": "ok"}]})
    ws = openpyxl.load_workbook(p).active
    assert ws["A2"].value == "'=1+1" and ws["A2"].data_type == "s"


def test_read_csv_json_xlsx_agree(tmp_path):
    write_csv(tmp_path / "inv.csv", INV)
    (tmp_path / "inv.json").write_text(json.dumps(INV), encoding="utf-8")
    a = parse_vendors(read_table(tmp_path / "inv.csv"))
    b = parse_vendors(read_table(tmp_path / "inv.json"))
    assert a == b
    assert a[0].access_level == "user_data" and a[0].data_types == "regulated" and a[0].criticality == "high"
    if write_xlsx(tmp_path / "inv.xlsx", {"Inventory": INV}):
        assert parse_vendors(read_table(tmp_path / "inv.xlsx")) == a


def test_header_normalization_and_bom(tmp_path):
    p = tmp_path / "inv.csv"
    p.write_text("﻿Vendor ID,Vendor,Data Types,Access Level,Criticality\nV9,Vendor 009 (x),none,none,low\n",
                 encoding="utf-8")
    assert parse_vendors(read_table(p))[0].vendor_id == "V9"


def test_bad_values_raise_with_row():
    with pytest.raises(ValueError, match="row 2"):
        parse_vendors([dict(INV[0], data_types="secret")])
    with pytest.raises(ValueError, match="duplicate"):
        parse_vendors(INV + INV)
    with pytest.raises(ValueError, match="ISO date"):
        parse_vendors([dict(INV[0], contract_end="31/01/2027")])
    with pytest.raises(ValueError, match="answer"):
        parse_answer("maybe", "x")


def test_answer_aliases_and_blank_skipped():
    rows = [{"vendor_id": "V1", "question_id": "AC-01", "assessed_on": "2026-05-01", "answer": "N/A"},
            {"vendor_id": "V1", "question_id": "AC-02", "assessed_on": "2026-05-01", "answer": ""},
            {"vendor_id": "V1", "question_id": "AC-03", "assessed_on": "2026-05-01", "answer": "Partially"}]
    out = parse_responses(rows)
    assert [r.answer for r in out] == ["na", "partial"]
    assert out[0].cycle == "2026"


def test_safe_filename():
    assert safe_filename("../../etc/passwd") == "etc_passwd"
    assert safe_filename("CON") == "_CON"
    assert safe_filename("V001") == "V001"
    assert "/" not in safe_filename("a/b\\c:d")
