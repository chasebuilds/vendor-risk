"""Evaluation. There is no ground truth for "risk", so the eval checks properties, a planted
scenario and sensitivity to the weight settings instead of accuracy."""

from __future__ import annotations

import random
from datetime import date, timedelta

from vendor_risk.config import deep_merge, load_config, load_questions
from vendor_risk.engine import run
from vendor_risk.generate import generate
from vendor_risk.model import Question, Response
from vendor_risk.scoring import residual, score_vendor

UPGRADE = {"no": "partial", "partial": "yes"}


def _random_case(rng: random.Random, questions: list[Question], cfg: dict, assessed: date):
    tier = rng.choice(sorted(cfg["tiers"]))
    resp: dict[str, Response] = {}
    for q in questions:
        if rng.random() < 0.05:
            continue
        options = ["yes", "partial", "no"] + (["na"] if rng.random() < 0.3 else [])
        ans = rng.choice(options)
        ev = None if rng.random() < 0.1 else assessed - timedelta(days=rng.randint(0, 700))
        resp[q.qid] = Response("X", "c", assessed, q.qid, ans, "ref", ev, "")
    return tier, resp


def property_checks(trials: int = 3000, seed: int = 11, cfg: dict | None = None) -> dict:
    """(1) Upgrading one answer (no to partial, partial to yes), answering an unanswered question
    with yes, or refreshing evidence never lowers the score or raises residual risk.
    (2) Whenever an in-scope critical control is "no" (no exception), score <= critical_fail_cap.
    (3) Whenever one is partial or stale, score <= critical_partial_cap."""
    cfg = cfg or load_config()
    questions = load_questions()
    rng = random.Random(seed)
    assessed = date(2026, 6, 1)
    sc = cfg["scoring"]
    out = {"trials": trials, "monotonic_checks": 0, "monotonic_violations": 0, "cap_checks": 0,
           "cap_violations": 0, "partial_cap_checks": 0, "partial_cap_violations": 0}
    for _ in range(trials):
        tier, resp = _random_case(rng, questions, cfg, assessed)
        base = score_vendor("X", tier, questions, resp, assessed, cfg)
        idx = rng.uniform(10, 100)
        base_res = residual(idx, base.score, cfg)[0]
        # pick a mutation
        q = rng.choice(questions)
        r = resp.get(q.qid)
        new = dict(resp)
        kind = rng.random()
        if r is None:
            new[q.qid] = Response("X", "c", assessed, q.qid, "yes", "ref", assessed, "")
        elif kind < 0.7 and r.answer in UPGRADE:
            new[q.qid] = Response("X", "c", assessed, q.qid, UPGRADE[r.answer], r.evidence_ref, r.evidence_date, "")
        elif r.answer in ("yes", "partial"):
            new[q.qid] = Response("X", "c", assessed, q.qid, r.answer, r.evidence_ref, assessed, "")
        else:
            continue
        after = score_vendor("X", tier, questions, new, assessed, cfg)
        out["monotonic_checks"] += 1
        if after.score < base.score - 1e-9 or residual(idx, after.score, cfg)[0] > base_res + 1e-9:
            out["monotonic_violations"] += 1
        for sr in (base, after):
            crit = [qr for qr in sr.questions if qr.critical and qr.credit is not None]
            if any(qr.credit <= sc["credit_no"] for qr in crit):
                out["cap_checks"] += 1
                out["cap_violations"] += sr.score > sc["critical_fail_cap"] + 1e-9
            elif any(qr.credit < sc["credit_yes"] for qr in crit):
                out["partial_cap_checks"] += 1
                out["partial_cap_violations"] += sr.score > sc["critical_partial_cap"] + 1e-9
    return out


def _top_decile(result: dict) -> list[str]:
    rows = result["vendors"]
    k = max(1, round(len(rows) / 10))
    return [r["vendor_id"] for r in rows[:k]]


def scenario_check(n_vendors: int = 200, seeds: tuple[int, ...] = (1, 2, 3, 4, 5), force_critical_fail: bool = True,
                   cfg: dict | None = None) -> dict:
    """Planted weak vendors (regulated data, system access, poor answers) should fill the top
    residual decile; decoys (same inherent profile, strong answers) should not."""
    cfg = cfg or load_config()
    questions = load_questions()
    per_seed = []
    for s in seeds:
        p = generate(n_vendors=n_vendors, seed=s, questions=questions, force_critical_fail=force_critical_fail)
        res = run(p.vendors, p.responses, p.exceptions, questions, cfg, date(2026, 11, 30))
        top = set(_top_decile(res))
        weak, decoy = set(p.truth["weak"]), set(p.truth["decoy"])
        per_seed.append({
            "seed": s,
            "top_decile": len(top),
            "planted_weak": len(weak),
            "weak_in_top": len(weak & top),
            "decoys_in_top": len(decoy & top),
        })
    tot_weak = sum(r["planted_weak"] for r in per_seed)
    tot_hit = sum(r["weak_in_top"] for r in per_seed)
    tot_top = sum(r["top_decile"] for r in per_seed)
    return {
        "n_vendors": n_vendors,
        "force_critical_fail": force_critical_fail,
        "per_seed": per_seed,
        "recall": round(tot_hit / tot_weak, 3) if tot_weak else None,
        "precision": round(tot_hit / tot_top, 3) if tot_top else None,
        "decoys_in_top": sum(r["decoys_in_top"] for r in per_seed),
    }


VARIANTS: dict[str, dict] = {
    "default": {},
    "flat question weights": {"scoring": {"flat_question_weights": True}},
    "no domain or tier multipliers": {},  # handled in _variant_cfg (tables are cleared, not merged)
    "no freshness decay": {"scoring": {"stale_credit": 1.0, "missing_evidence_date_is_stale": False}},
    "no critical-control cap": {"scoring": {"critical_fail_cap": 100.0, "critical_partial_cap": 100.0}},
    "harsh partial (0.25)": {"scoring": {"credit_partial": 0.25}},
    "control effectiveness 0.6": {"residual": {"control_effectiveness": 0.6}},
    "control effectiveness 0.95": {"residual": {"control_effectiveness": 0.95}},
}


def _variant_cfg(name: str) -> dict:
    over = VARIANTS[name]
    cfg = load_config()
    if name == "no domain or tier multipliers":
        cfg["domain_weights"] = {}
        cfg["tier_domain_multipliers"] = {}
        return cfg
    return deep_merge(cfg, over)


def spearman(a: list[float], b: list[float]) -> float:
    def ranks(xs: list[float]) -> list[float]:
        order = sorted(range(len(xs)), key=lambda i: xs[i])
        out = [0.0] * len(xs)
        i = 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
                j += 1
            for k in range(i, j + 1):
                out[order[k]] = (i + j) / 2 + 1
            i = j + 1
        return out

    ra, rb = ranks(a), ranks(b)
    n = len(a)
    ma, mb = sum(ra) / n, sum(rb) / n
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    va = sum((x - ma) ** 2 for x in ra) ** 0.5
    vb = sum((y - mb) ** 2 for y in rb) ** 0.5
    return cov / (va * vb) if va and vb else 1.0


def sensitivity(n_vendors: int = 200, seed: int = 1) -> list[dict]:
    questions = load_questions()
    p = generate(n_vendors=n_vendors, seed=seed, questions=questions)
    as_of = date(2026, 11, 30)
    weak = set(p.truth["weak"])
    base = run(p.vendors, p.responses, p.exceptions, questions, load_config(), as_of)
    base_res = {r["vendor_id"]: r["residual"] for r in base["vendors"]}
    base_rank = {r["vendor_id"]: r["rank"] for r in base["vendors"]}
    base_top = set(_top_decile(base))
    ids = sorted(base_res)
    rows = []
    for name in VARIANTS:
        res = run(p.vendors, p.responses, p.exceptions, questions, _variant_cfg(name), as_of)
        vr = {r["vendor_id"]: r["residual"] for r in res["vendors"]}
        rank = {r["vendor_id"]: r["rank"] for r in res["vendors"]}
        top = set(_top_decile(res))
        moves = [abs(rank[i] - base_rank[i]) for i in ids]
        rows.append({
            "variant": name,
            "spearman_vs_default": round(spearman([base_res[i] for i in ids], [vr[i] for i in ids]), 3),
            "top_decile_overlap": round(len(top & base_top) / len(base_top), 3),
            "median_rank_move": sorted(moves)[len(moves) // 2],
            "max_rank_move": max(moves),
            "planted_weak_in_top": f"{len(top & weak)}/{len(weak)}",
            "high_or_critical": sum(1 for r in res["vendors"] if r["residual_level"] in ("high", "critical")),
        })
    return rows


def run_all(trials: int = 3000, n_vendors: int = 200) -> dict:
    return {
        "properties": property_checks(trials=trials),
        "scenario": scenario_check(n_vendors=n_vendors),
        "scenario_no_forced_critical_fail": scenario_check(n_vendors=n_vendors, force_critical_fail=False),
        "sensitivity": sensitivity(n_vendors=n_vendors),
    }


def markdown(ev: dict) -> str:
    p = ev["properties"]
    lines = ["## Property checks", "", "| Check | Cases | Violations |", "|---|---:|---:|",
             f"| Improving one answer or its evidence never lowers the score or raises residual | "
             f"{p['monotonic_checks']} | {p['monotonic_violations']} |",
             f"| A failed critical control caps the score at the fail cap | {p['cap_checks']} | "
             f"{p['cap_violations']} |",
             f"| A partial or stale critical control caps the score at the partial cap | "
             f"{p['partial_cap_checks']} | {p['partial_cap_violations']} |", ""]
    for key, title in (("scenario", "Planted scenario (weak vendors fail one critical control)"),
                       ("scenario_no_forced_critical_fail", "Planted scenario (no forced critical failure)")):
        s = ev[key]
        lines += [f"## {title}", "",
                  f"{s['n_vendors']} vendors per seed, top decile = top {round(s['n_vendors'] / 10)} by residual.", "",
                  "| Seed | Planted weak | Weak in top decile | Decoys in top decile |", "|---:|---:|---:|---:|"]
        lines += [f"| {r['seed']} | {r['planted_weak']} | {r['weak_in_top']} | {r['decoys_in_top']} |"
                  for r in s["per_seed"]]
        lines += ["", f"Recall {s['recall']:.3f}, precision {s['precision']:.3f}, decoys in top decile "
                  f"{s['decoys_in_top']} in total.", ""]
    lines += ["## Sensitivity (seed 1, 200 vendors)", "",
              "| Variant | Spearman vs default | Top-decile overlap | Median rank move | Max rank move "
              "| Planted weak in top decile | High or critical residual |",
              "|---|---:|---:|---:|---:|---:|---:|"]
    lines += [f"| {r['variant']} | {r['spearman_vs_default']:.3f} | {r['top_decile_overlap']:.3f} | "
              f"{r['median_rank_move']} | {r['max_rank_move']} | {r['planted_weak_in_top']} | {r['high_or_critical']} |"
              for r in ev["sensitivity"]]
    return "\n".join(lines) + "\n"
