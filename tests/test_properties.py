import itertools
from datetime import timedelta

from conftest import AS_OF, resp

from vendor_risk.evaluate import property_checks, spearman
from vendor_risk.scoring import in_scope, score_vendor

ORDER = ("no", "partial", "yes")


def test_random_property_checks_have_no_violations():
    out = property_checks(trials=600, seed=3)
    assert out["monotonic_checks"] > 300
    assert out["cap_checks"] > 100
    assert out["monotonic_violations"] == 0
    assert out["cap_violations"] == 0
    assert out["partial_cap_violations"] == 0


def test_exhaustive_single_question_upgrades(cfg, questions):
    """For every lite question and every starting answer, upgrading it never lowers the score."""
    qs = in_scope(questions, "lite")
    base = {q.qid: resp(q.qid, "partial", evidence_date=AS_OF - timedelta(days=500)) for q in qs}
    for q in qs:
        for lo, hi in itertools.combinations(ORDER, 2):
            a = dict(base, **{q.qid: resp(q.qid, lo)})
            b = dict(base, **{q.qid: resp(q.qid, hi)})
            for tier in cfg["tiers"]:
                assert score_vendor("V", tier, questions, b, AS_OF, cfg).score >= \
                    score_vendor("V", tier, questions, a, AS_OF, cfg).score


def test_cap_applies_to_every_critical_question(cfg, questions):
    for q in (q for q in questions if q.critical):
        r = {x.qid: resp(x.qid, "yes") for x in questions}
        r[q.qid] = resp(q.qid, "no")
        for tier in cfg["tiers"]:
            assert score_vendor("V", tier, questions, r, AS_OF, cfg).score <= cfg["scoring"]["critical_fail_cap"]


def test_spearman():
    assert abs(spearman([1, 2, 3, 4], [10, 20, 30, 40]) - 1.0) < 1e-12
    assert abs(spearman([1, 2, 3, 4], [4, 3, 2, 1]) + 1.0) < 1e-12
    assert abs(spearman([1, 1, 2, 3], [1, 1, 2, 3]) - 1.0) < 1e-12
