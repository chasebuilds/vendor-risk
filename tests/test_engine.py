from datetime import date, timedelta

from conftest import AS_OF, resp, vendor

from vendor_risk.engine import add_months, run
from vendor_risk.generate import generate
from vendor_risk.model import RiskException


def test_add_months_clamps_day():
    assert add_months(date(2026, 8, 31), 6) == date(2027, 2, 28)
    assert add_months(date(2027, 8, 31), 6) == date(2028, 2, 29)
    assert add_months(date(2026, 1, 15), 36) == date(2029, 1, 15)


def _portfolio(cfg, questions):
    vs = [
        vendor("A", data="regulated", access="production", crit="critical", contract_end=AS_OF + timedelta(days=30)),
        vendor("B", data="internal", access="user_data", crit="low", contract_end=AS_OF - timedelta(days=3)),
        vendor("C", data="none", access="none", crit="low"),
    ]
    rs = [resp(q.qid, "yes", vendor="A", assessed=date(2026, 1, 10), evidence_date=date(2026, 1, 1))
          for q in questions]
    rs.append(resp("AC-01", "no", vendor="A", assessed=date(2026, 1, 10)))  # later row wins
    rs += [resp(q.qid, "partial", vendor="B", assessed=date(2025, 3, 1), cycle="2025", evidence_date=date(2025, 2, 1))
           for q in questions]
    rs += [resp(q.qid, "yes", vendor="B", assessed=date(2026, 3, 1), evidence_date=date(2026, 2, 1))
           for q in questions]
    ex = [
        RiskException("EX-1", "A", "LG-04", "x", "CISO", date(2026, 1, 1), AS_OF - timedelta(days=1)),
        RiskException("EX-2", "B", "LG-01", "y", "CISO", date(2026, 1, 1), AS_OF + timedelta(days=10)),
        RiskException("EX-3", "ZZZ", "", "z", "CISO", None, None),
    ]
    return run(vs, rs, ex, questions, cfg, AS_OF)


def test_run_end_to_end(cfg, questions):
    res = _portfolio(cfg, questions)
    rows = {r["vendor_id"]: r for r in res["vendors"]}
    assert rows["A"]["tier"] == "T1" and rows["A"]["score"] == cfg["scoring"]["critical_fail_cap"]
    assert rows["A"]["capped_by"] == ["AC-01"]
    assert rows["C"]["assessed"] is False and rows["C"]["score"] is None
    assert res["vendors"][0]["vendor_id"] == "A"
    # A has one critical finding due 30 days after assessment, overdue as of AS_OF
    fa = [f for f in res["findings"] if f["vendor_id"] == "A"]
    assert len(fa) == 1 and fa[0]["severity"] == "critical" and fa[0]["overdue"]
    assert fa[0]["due"] == date(2026, 2, 9)
    # calendar
    cal = {c["vendor_id"]: c for c in res["calendar"]}
    assert cal["A"]["review_status"] == "overdue" and cal["A"]["next_review"] == date(2026, 7, 10)
    assert cal["A"]["renewal_status"] == "renewal_due"
    assert cal["B"]["renewal_status"] == "ended" and cal["B"]["review_status"] == "scheduled"
    assert cal["C"]["review_status"] == "never_reviewed"
    # exceptions
    ex = {e["exception_id"]: e for e in res["exceptions"]}
    assert ex["EX-1"]["status"] == "expired" and ex["EX-2"]["status"] == "expiring"
    assert ex["EX-3"]["status"] == "no_expiry"
    assert any("EX-3" in w for w in res["warnings"])
    # trend has both cycles; B improved
    assert [t["cycle"] for t in res["portfolio"]["trend"]] == ["2025", "2026"]
    # heatmap counts every vendor once
    assert sum(sum(c.values()) for c in res["portfolio"]["heatmap"].values()) == 3


def test_unknown_vendor_responses_warn(cfg, questions):
    res = run([vendor("A")], [resp("AC-01", "yes", vendor="Q"), resp("ZZ-99", "yes", vendor="A")], [],
              questions, cfg, AS_OF)
    assert any("Q" in w for w in res["warnings"])
    assert any("ZZ-99" in w for w in res["warnings"])


def test_generator_is_synthetic_and_deterministic(questions):
    a = generate(30, seed=5, questions=questions)
    b = generate(30, seed=5, questions=questions)
    assert [v.name for v in a.vendors] == [v.name for v in b.vendors]
    assert len(a.responses) == len(b.responses)
    for v in a.vendors:
        assert v.name.startswith("Vendor ") and v.website.endswith(".example.com")
        assert v.owner.endswith("@example.com")
    assert a.truth["weak"] and a.truth["decoy"]


def test_findings_sorted_by_severity_then_tier(cfg, questions):
    p = generate(20, seed=2, questions=questions)
    res = run(p.vendors, p.responses, p.exceptions, questions, cfg, AS_OF)
    order = ("critical", "high", "medium", "low")
    keys = [(order.index(f["severity"]), -cfg["tiers"][f["tier"]]["rank"]) for f in res["findings"]]
    assert keys == sorted(keys)
