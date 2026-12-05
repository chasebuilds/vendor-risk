"""Inherent tiering, questionnaire scoring and residual risk."""

from __future__ import annotations

from datetime import date

from vendor_risk.model import DEPTHS, Question, QuestionResult, Response, ScoreResult, Vendor

# Inherent risk -------------------------------------------------------------------------------


def inherent_points(v: Vendor, cfg: dict) -> int:
    inh = cfg["inherent"]
    return int(inh["data_types"][v.data_types] + inh["access_levels"][v.access_level]
               + inh["criticality"][v.criticality])


def max_inherent_points(cfg: dict) -> int:
    inh = cfg["inherent"]
    return int(sum(max(inh[k].values()) for k in ("data_types", "access_levels", "criticality")))


def _rule_matches(rule: dict, v: Vendor, points: int) -> bool:
    if "min_points" in rule and points < rule["min_points"]:
        return False
    if "data_types" in rule and v.data_types not in rule["data_types"]:
        return False
    if "access_levels" in rule and v.access_level not in rule["access_levels"]:
        return False
    return not ("criticality" in rule and v.criticality not in rule["criticality"])


def tier_vendor(v: Vendor, cfg: dict) -> dict:
    points = inherent_points(v, cfg)
    for rule in cfg["tier_rule"]:
        if _rule_matches(rule, v, points):
            tier = rule["tier"]
            t = cfg["tiers"][tier]
            return {
                "vendor_id": v.vendor_id,
                "vendor": v.name,
                "service": v.service,
                "data_types": v.data_types,
                "access_level": v.access_level,
                "criticality": v.criticality,
                "inherent_points": points,
                "inherent_index": round(100.0 * points / max_inherent_points(cfg), 1),
                "tier": tier,
                "tier_label": t["label"],
                "depth": t["depth"],
                "review_months": t["review_months"],
                "rule": rule.get("name", ""),
            }
    raise ValueError(f"no tier rule matched vendor {v.vendor_id}; add a catch-all rule")


# Questionnaire scoring -----------------------------------------------------------------------


def in_scope(questions: list[Question], depth: str) -> list[Question]:
    limit = DEPTHS.index(depth)
    return [q for q in questions if DEPTHS.index(q.depth) <= limit]


def effective_weight(q: Question, tier: str, cfg: dict) -> float:
    base = 1.0 if cfg["scoring"].get("flat_question_weights") else q.weight
    dw = cfg["domain_weights"].get(q.domain, 1.0)
    tm = cfg.get("tier_domain_multipliers", {}).get(tier, {}).get(q.domain, 1.0)
    return base * dw * tm


def _credit(q: Question, r: Response | None, assessed_on: date, sc: dict) -> tuple[float | None, str]:
    """Return (credit, status). credit None means the question is excluded (valid NA)."""
    if r is None:
        return sc["credit_no"], "unanswered"
    if r.answer == "na":
        return (None, "na") if q.na_allowed else (sc["credit_no"], "na_invalid")
    credit = {"yes": sc["credit_yes"], "partial": sc["credit_partial"], "no": sc["credit_no"]}[r.answer]
    if r.answer == "no":
        return credit, "fail"
    stale = (
        r.evidence_date is None and sc["missing_evidence_date_is_stale"]
    ) or (r.evidence_date is not None and (assessed_on - r.evidence_date).days > sc["evidence_max_age_days"])
    if stale and credit > sc["stale_credit"]:
        return sc["stale_credit"], "stale"
    return credit, ("ok" if r.answer == "yes" else "partial")


def score_vendor(
    vendor_id: str,
    tier: str,
    questions: list[Question],
    responses: dict[str, Response],
    assessed_on: date,
    cfg: dict,
    cycle: str = "",
    excepted_qids: frozenset[str] | set[str] = frozenset(),
) -> ScoreResult:
    """Score one vendor for one review cycle.

    score = min(raw, cap), raw = 100 * sum(w * credit) / sum(w) over in-scope questions that are
    not validly NA. cap is 100 unless an in-scope critical control failed (critical_fail_cap) or
    was only partly met (critical_partial_cap). An active exception on a critical question
    removes that question from the cap check only; its credit still counts in raw.
    """
    sc = cfg["scoring"]
    depth = cfg["tiers"][tier]["depth"]
    results: list[QuestionResult] = []
    num = den = 0.0
    dom_num: dict[str, float] = {}
    dom_den: dict[str, float] = {}
    cap, capped_by = 100.0, []
    for q in in_scope(questions, depth):
        r = responses.get(q.qid)
        credit, status = _credit(q, r, assessed_on, sc)
        w = effective_weight(q, tier, cfg)
        excepted = q.qid in excepted_qids
        results.append(
            QuestionResult(
                qid=q.qid, domain=q.domain, critical=q.critical, weight=round(w, 4),
                answer=r.answer if r else "", credit=credit, status=status,
                evidence_ref=r.evidence_ref if r else "", evidence_date=r.evidence_date if r else None,
                notes=r.notes if r else "", excepted=excepted,
            )
        )
        dom_num.setdefault(q.domain, 0.0)
        dom_den.setdefault(q.domain, 0.0)
        if credit is None:
            continue
        num += w * credit
        den += w
        dom_num[q.domain] += w * credit
        dom_den[q.domain] += w
        if q.critical and not excepted and credit < sc["credit_yes"]:
            this_cap = sc["critical_fail_cap"] if credit <= sc["credit_no"] else sc["critical_partial_cap"]
            if this_cap < 100.0:
                capped_by.append(q.qid)
            cap = min(cap, this_cap)
    raw = 100.0 * num / den if den else None
    # No scoreable answers: treat as the worst case rather than guessing.
    score = min(raw if raw is not None else 0.0, cap)
    domains = {d: (round(100.0 * dom_num[d] / dom_den[d], 1) if dom_den[d] else None) for d in dom_num}
    return ScoreResult(
        vendor_id=vendor_id, cycle=cycle, assessed_on=assessed_on, tier=tier, depth=depth,
        raw=None if raw is None else round(raw, 2), cap=cap, score=round(score, 2),
        capped_by=capped_by, questions=results, domain_scores=domains,
    )


# Residual risk -------------------------------------------------------------------------------


def residual(inherent_index: float, score: float, cfg: dict) -> tuple[float, str]:
    eff = cfg["residual"]["control_effectiveness"]
    value = inherent_index * (1.0 - eff * score / 100.0)
    for name, upper in cfg["residual"]["levels"]:
        if value < upper:
            return round(value, 2), name
    return round(value, 2), cfg["residual"]["levels"][-1][0]


def residual_levels(cfg: dict) -> list[str]:
    return [name for name, _ in cfg["residual"]["levels"]]
