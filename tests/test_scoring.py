from datetime import timedelta

import pytest
from conftest import AS_OF, resp, vendor

from vendor_risk.config import load_config
from vendor_risk.scoring import in_scope, residual, score_vendor, tier_vendor


def all_yes(questions, tier, cfg):
    qs = in_scope(questions, cfg["tiers"][tier]["depth"])
    return {q.qid: resp(q.qid, "yes") for q in qs}


def test_all_yes_scores_100(cfg, questions):
    for tier in cfg["tiers"]:
        sr = score_vendor("V1", tier, questions, all_yes(questions, tier, cfg), AS_OF, cfg)
        assert sr.score == 100.0 and sr.cap == 100.0 and not sr.capped_by


def test_depth_controls_question_count(cfg, questions):
    lite = in_scope(questions, "lite")
    std = in_scope(questions, "standard")
    full = in_scope(questions, "full")
    assert len(lite) < len(std) < len(full) == len(questions)
    assert all(q.critical for q in questions if q.critical and q in lite)
    assert {q.qid for q in questions if q.critical} <= {q.qid for q in lite}


def test_critical_fail_caps_score(cfg, questions):
    r = all_yes(questions, "T1", cfg)
    r["AC-01"] = resp("AC-01", "no")
    sr = score_vendor("V1", "T1", questions, r, AS_OF, cfg)
    assert sr.raw > 90
    assert sr.score == cfg["scoring"]["critical_fail_cap"]
    assert sr.capped_by == ["AC-01"]


def test_critical_partial_caps_at_partial_cap(cfg, questions):
    r = all_yes(questions, "T3", cfg)
    r["EN-01"] = resp("EN-01", "partial")
    sr = score_vendor("V1", "T3", questions, r, AS_OF, cfg)
    assert sr.score == cfg["scoring"]["critical_partial_cap"]


def test_stale_evidence_counts_as_partial(cfg, questions):
    r = all_yes(questions, "T4", cfg)
    r["LG-01"] = resp("LG-01", "yes", evidence_date=AS_OF - timedelta(days=400))
    sr = score_vendor("V1", "T4", questions, r, AS_OF, cfg)
    qr = next(q for q in sr.questions if q.qid == "LG-01")
    assert qr.status == "stale" and qr.credit == 0.5
    assert sr.score < 100


def test_undated_yes_is_stale_by_default_and_configurable(cfg, questions):
    r = all_yes(questions, "T4", cfg)
    r["LG-01"] = resp("LG-01", "yes", evidence_date=None)
    assert score_vendor("V1", "T4", questions, r, AS_OF, cfg).score < 100
    cfg2 = load_config(overrides={"scoring": {"missing_evidence_date_is_stale": False}})
    assert score_vendor("V1", "T4", questions, r, AS_OF, cfg2).score == 100


def test_na_allowed_is_excluded_and_na_not_allowed_is_no(cfg, questions):
    r = all_yes(questions, "T1", cfg)
    r["SD-01"] = resp("SD-01", "na")  # na allowed
    sr = score_vendor("V1", "T1", questions, r, AS_OF, cfg)
    assert sr.score == 100
    assert next(q for q in sr.questions if q.qid == "SD-01").credit is None
    r["AC-02"] = resp("AC-02", "na")  # na not allowed
    sr = score_vendor("V1", "T1", questions, r, AS_OF, cfg)
    qr = next(q for q in sr.questions if q.qid == "AC-02")
    assert qr.status == "na_invalid" and qr.credit == 0.0
    assert sr.score < 100


def test_critical_na_not_allowed_triggers_cap(cfg, questions):
    r = all_yes(questions, "T2", cfg)
    r["IR-01"] = resp("IR-01", "na")
    assert score_vendor("V1", "T2", questions, r, AS_OF, cfg).score == cfg["scoring"]["critical_fail_cap"]


def test_unanswered_counts_as_no(cfg, questions):
    r = all_yes(questions, "T4", cfg)
    del r["VM-01"]
    sr = score_vendor("V1", "T4", questions, r, AS_OF, cfg)
    assert next(q for q in sr.questions if q.qid == "VM-01").status == "unanswered"
    assert sr.score == cfg["scoring"]["critical_fail_cap"]


def test_no_scoreable_answers_is_worst_case(cfg, questions):
    sr = score_vendor("V1", "T4", questions, {}, AS_OF, cfg)
    assert sr.score == 0.0


def test_exception_lifts_cap_but_not_credit(cfg, questions):
    r = all_yes(questions, "T1", cfg)
    r["AC-01"] = resp("AC-01", "no")
    sr = score_vendor("V1", "T1", questions, r, AS_OF, cfg, excepted_qids={"AC-01"})
    assert sr.score == sr.raw < 100
    assert sr.score > cfg["scoring"]["critical_fail_cap"]


def test_tier_multiplier_changes_weight(cfg, questions):
    r = all_yes(questions, "T1", cfg)
    r["AC-02"] = resp("AC-02", "no")
    t1 = score_vendor("V1", "T1", questions, r, AS_OF, cfg)
    t2 = score_vendor("V1", "T2", questions, r, AS_OF, cfg)
    flat = load_config(overrides={"tier_domain_multipliers": {"T1": {"access_control": 1.0}}})
    t1_flat = score_vendor("V1", "T1", questions, r, AS_OF, flat)
    assert t1.score < t1_flat.score
    assert t1.score != t2.score


def test_tier_rules_first_match(cfg):
    assert tier_vendor(vendor(data="regulated", access="user_data", crit="low"), cfg)["tier"] == "T1"
    assert tier_vendor(vendor(data="confidential", access="network", crit="low"), cfg)["tier"] == "T2"
    assert tier_vendor(vendor(data="internal", access="user_data", crit="low"), cfg)["tier"] == "T3"
    t = tier_vendor(vendor(data="none", access="none", crit="medium"), cfg)
    assert t["tier"] == "T4" and t["rule"] == "everything else" and t["depth"] == "lite"
    # regulated data but no system access falls to points-based rules
    assert tier_vendor(vendor(data="regulated", access="none", crit="low"), cfg)["tier"] == "T3"


def test_residual_monotone_in_score_and_inherent(cfg):
    assert residual(80, 90, cfg)[0] < residual(80, 40, cfg)[0]
    assert residual(90, 50, cfg)[0] > residual(40, 50, cfg)[0]
    assert residual(100, 100, cfg)[0] == pytest.approx(20.0)
    assert residual(10, 0, cfg)[1] == "low"
    assert residual(100, 0, cfg)[1] == "critical"


def test_bad_config_rejected():
    with pytest.raises(ValueError):
        load_config(overrides={"scoring": {"credit_partial": 1.5}})
    with pytest.raises(ValueError):
        load_config(overrides={"tier_rule": [{"name": "x", "tier": "T9"}]})
    with pytest.raises(ValueError):
        load_config(overrides={"tiers": {"T1": {"depth": "huge"}}})
