"""Plain data records shared across modules."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

DEPTHS = ("lite", "standard", "full")
DATA_TYPES = ("none", "internal", "confidential", "regulated")
ACCESS_LEVELS = ("none", "user_data", "production", "network")
CRITICALITY = ("low", "medium", "high", "critical")
ANSWERS = ("yes", "partial", "no", "na")


@dataclass(frozen=True)
class Question:
    qid: str
    domain: str
    text: str
    weight: float
    depth: str
    critical: bool
    na_allowed: bool
    ask: str = ""


@dataclass
class Vendor:
    vendor_id: str
    name: str
    service: str
    data_types: str
    access_level: str
    criticality: str
    owner: str = ""
    website: str = ""
    contract_start: date | None = None
    contract_end: date | None = None
    last_review: date | None = None


@dataclass
class Response:
    vendor_id: str
    cycle: str
    assessed_on: date
    qid: str
    answer: str
    evidence_ref: str = ""
    evidence_date: date | None = None
    notes: str = ""


@dataclass
class RiskException:
    exception_id: str
    vendor_id: str
    qid: str
    description: str
    approver: str
    approved_on: date | None
    expires_on: date | None
    compensating_controls: str = ""

    def active_on(self, day: date) -> bool:
        started = self.approved_on is None or self.approved_on <= day
        return started and self.expires_on is not None and day <= self.expires_on


@dataclass
class QuestionResult:
    qid: str
    domain: str
    critical: bool
    weight: float
    answer: str
    credit: float | None  # None = excluded (valid NA)
    status: str  # ok, partial, fail, stale, na, na_invalid, unanswered
    evidence_ref: str = ""
    evidence_date: date | None = None
    notes: str = ""
    excepted: bool = False


@dataclass
class ScoreResult:
    vendor_id: str
    cycle: str
    assessed_on: date
    tier: str
    depth: str
    raw: float | None
    cap: float
    score: float
    capped_by: list[str] = field(default_factory=list)
    questions: list[QuestionResult] = field(default_factory=list)
    domain_scores: dict[str, float | None] = field(default_factory=dict)

    @property
    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for q in self.questions:
            out[q.status] = out.get(q.status, 0) + 1
        return out
