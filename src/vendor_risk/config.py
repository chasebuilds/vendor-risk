"""Load the default config and question bank, with optional user overrides."""

from __future__ import annotations

import copy
import tomllib
from importlib.resources import files
from pathlib import Path

from vendor_risk.model import DEPTHS, Question


def _read_packaged(name: str) -> dict:
    return tomllib.loads(files("vendor_risk").joinpath("data", name).read_text(encoding="utf-8"))


def deep_merge(base: dict, extra: dict) -> dict:
    """Merge extra into a copy of base. Tables merge per key; lists and scalars replace."""
    out = copy.deepcopy(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def load_config(path: str | Path | None = None, overrides: dict | None = None) -> dict:
    cfg = _read_packaged("config.toml")
    if path:
        cfg = deep_merge(cfg, tomllib.loads(Path(path).read_text(encoding="utf-8")))
    if overrides:
        cfg = deep_merge(cfg, overrides)
    validate_config(cfg)
    return cfg


def validate_config(cfg: dict) -> None:
    tiers = cfg.get("tiers", {})
    if not tiers:
        raise ValueError("config has no [tiers] table")
    for name, t in tiers.items():
        if t.get("depth") not in DEPTHS:
            raise ValueError(f"tier {name}: depth must be one of {', '.join(DEPTHS)}")
        if int(t.get("review_months", 0)) <= 0:
            raise ValueError(f"tier {name}: review_months must be positive")
    rules = cfg.get("tier_rule", [])
    if not rules:
        raise ValueError("config has no [[tier_rule]] entries")
    for r in rules:
        if r.get("tier") not in tiers:
            raise ValueError(f"tier rule {r.get('name', '?')!r} points at unknown tier {r.get('tier')!r}")
    sc = cfg["scoring"]
    if not 0 <= sc["credit_no"] <= sc["credit_partial"] <= sc["credit_yes"] <= 1:
        raise ValueError("scoring credits must satisfy 0 <= no <= partial <= yes <= 1")
    if not 0 <= sc["stale_credit"] <= 1:
        raise ValueError("stale_credit must be between 0 and 1")
    if not 0 <= cfg["residual"]["control_effectiveness"] <= 1:
        raise ValueError("control_effectiveness must be between 0 and 1")


def load_questions(path: str | Path | None = None) -> list[Question]:
    data = tomllib.loads(Path(path).read_text(encoding="utf-8")) if path else _read_packaged("questions.toml")
    out: list[Question] = []
    seen: set[str] = set()
    for q in data.get("question", []):
        qid = str(q["id"]).strip()
        if qid in seen:
            raise ValueError(f"duplicate question id {qid}")
        seen.add(qid)
        if q["depth"] not in DEPTHS:
            raise ValueError(f"{qid}: depth must be one of {', '.join(DEPTHS)}")
        out.append(
            Question(
                qid=qid,
                domain=q["domain"],
                text=q["text"],
                weight=float(q["weight"]),
                depth=q["depth"],
                critical=bool(q.get("critical", False)),
                na_allowed=bool(q.get("na", False)),
                ask=q.get("ask", ""),
            )
        )
    if not out:
        raise ValueError("question bank is empty")
    return out
