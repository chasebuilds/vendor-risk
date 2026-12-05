# vendor-risk

Third-party (vendor) security risk tracker and questionnaire scorer for small GRC and IT teams.
Offline, standard library only (openpyxl is optional for Excel files).

It takes three spreadsheets you probably already keep in some form:

1. a **vendor inventory** (what each vendor does, what data it touches, how much access it has),
2. **questionnaire responses** (yes / no / partial / NA, with evidence references and dates),
3. an **exception register** (risks someone accepted, with an approver and an expiry date),

and turns them into inherent risk tiers, control scores, residual risk, a findings list with
remediation asks and due dates, a review calendar, and a portfolio view.

![Overview of the HTML report](docs/overview.png)

> **The score is a transparent heuristic, not a validated risk model.** There is no public ground
> truth that says which vendors will cause an incident, so nothing here is fitted or calibrated to
> outcomes. Every weight is in a TOML file you can read and change, and the eval section shows how
> much the rankings move when you do.

## Quickstart

```bash
pip install -e ".[xlsx]"            # or: pip install -e .   (CSV and JSON only)

vendor-risk generate --out examples   # synthetic portfolio: 40 fictional vendors, 3 review cycles
vendor-risk tier     --inventory examples/inventory.csv
vendor-risk score    --inventory examples/inventory.csv --responses examples/responses.csv \
                     --exceptions examples/exceptions.csv --as-of 2026-11-30
vendor-risk calendar --inventory examples/inventory.csv --responses examples/responses.csv \
                     --exceptions examples/exceptions.csv --as-of 2026-11-30
vendor-risk report   --inventory examples/inventory.csv --responses examples/responses.csv \
                     --exceptions examples/exceptions.csv --as-of 2026-11-30 --out out
vendor-risk eval
```

`python -m vendor_risk ...` works the same way. All inputs can be `.csv`, `.xlsx` or `.json`
(a list of objects). Headers are matched case-insensitively with spaces or underscores.

`report` writes to `--out`:

| File | What it holds |
|---|---|
| `vendors.csv` | one row per vendor: tier, rule that set it, score, cap, residual, rank |
| `findings.csv` | every control gap with severity, remediation ask, owner, due date, status |
| `calendar.csv` | last and next review, review status, contract end and renewal status |
| `exceptions.csv` | exception register with expiry status (active, expiring, expired, no expiry) |
| `history.csv` | score and residual per vendor per review cycle |
| `results.json` | everything above plus the heatmap, concentration and trend |
| `vendor_risk.xlsx` | the same tables as sheets (needs the `xlsx` extra) |
| `memos/<vendor_id>.md` | one Markdown summary memo per vendor |
| `report.html` | self-contained frosted-glass report, light and dark, no external requests |

Sample output from `vendor-risk score` on the bundled examples:

```
rank  vendor                                   tier  score  residual
   1  Vendor 006 (patient scheduling)          T1    41.8    66.5 critical
   2  Vendor 036 (patient scheduling)          T1    45.1    52.2 critical
   3  Vendor 020 (offsite backup)              T1    49.0    49.7 high
   4  Vendor 013 (offsite backup)              T1    49.1    49.7 high
   5  Vendor 008 (offsite backup)              T1    50.0    49.1 high
```

## Input formats

**Inventory**: `vendor_id, vendor, service, website, data_types, access_level, criticality,
contract_start, contract_end, owner, last_review`

- `data_types`: `none | internal | confidential | regulated`
- `access_level`: `none | user_data | production | network`
- `criticality` (business dependence): `low | medium | high | critical`
- dates are ISO `YYYY-MM-DD`; `last_review` is optional (the latest questionnaire date is used too)

**Responses** (one row per answered question): `vendor_id, cycle, assessed_on, question_id,
answer, evidence_ref, evidence_date, notes`. `answer` accepts `yes/y`, `no/n`, `partial`,
`na/n/a/not applicable`. A blank answer counts as unanswered. `cycle` defaults to the year of
`assessed_on`. When a question appears twice in one cycle, the later row wins.

**Exceptions**: `exception_id, vendor_id, question_id, description, approver, approved_on,
expires_on, compensating_controls`.

## How the numbers are made

All of the values below are defaults from `src/vendor_risk/data/config.toml`. Pass
`--config my.toml` to override any table; keys you leave out keep their defaults.

### 1. Inherent risk and tier

```
inherent_points = data_points + access_points + criticality_points
                  (none 0, internal 1, confidential 3, regulated 4)
                  (none 0, user_data 2, production 3, network 4)
                  (low 0, medium 1, high 2, critical 3)
inherent_index  = 100 * inherent_points / 11
```

The tier comes from an ordered rule table. The first rule whose conditions all hold wins:

| Rule | Condition | Tier |
|---|---|---|
| regulated data with system access | regulated data and access is user_data, production or network | T1 |
| very high inherent points | points >= 9 | T1 |
| network or production access to confidential data | confidential or regulated data and production or network access | T2 |
| high inherent points | points >= 6 | T2 |
| moderate inherent points | points >= 3 | T3 |
| everything else | (none) | T4 |

| Tier | Label | Questionnaire depth | Review every |
|---|---|---|---|
| T1 | critical | full (44 questions) | 6 months |
| T2 | high | full (44) | 12 months |
| T3 | moderate | standard (30) | 24 months |
| T4 | low | lite (11) | 36 months |

### 2. Control score

For each in-scope question:

```
credit  = 1.0 yes, 0.5 partial, 0.0 no
          unanswered                    -> 0.0
          NA where the question allows  -> excluded from numerator and denominator
          NA where it does not allow it -> 0.0 (and flagged na_invalid)
stale   = yes/partial whose evidence_date is more than 365 days before assessed_on,
          or a yes/partial with no evidence date
credit  = min(credit, 0.5) when stale   (stale evidence counts as partial)
weight  = question_weight (1..3) x domain_weight x tier_domain_multiplier
raw     = 100 x sum(weight x credit) / sum(weight)
cap     = 50 if any in-scope critical control has credit 0
          75 if any in-scope critical control has 0 < credit < 1
          100 otherwise
score   = min(raw, cap)
```

- Domain weights: access control 1.3, encryption 1.3, incident response 1.2, data handling 1.2,
  vulnerability management 1.2, logging 1.0, continuity 1.0, subprocessors 1.0, privacy 1.0,
  secure SDLC 0.9, physical 0.6.
- Tier multipliers: T1 gives access control and encryption x1.5, incident response and
  vulnerability management x1.3; T2 gives access control and encryption x1.25, incident
  response x1.15.
- The five critical controls (all in the lite set, so every tier gets them): MFA for workforce
  accounts (AC-01), encryption in transit (EN-01), encryption at rest (EN-02), breach notice
  within 72 hours (IR-01), critical patches within 14 days (VM-01).
- A vendor whose every answer is a valid NA, or who sent nothing, gets score 0 (worst case),
  not a blank.
- An **active exception** on a critical question removes that question from the cap check only.
  Its credit still counts in `raw`. Accepted findings are marked `accepted`; findings whose
  exception has expired are marked `exception_expired`.

### 3. Residual risk

```
residual = inherent_index x (1 - 0.8 x score / 100)
level    = low < 20 <= medium < 35 <= high < 50 <= critical
```

The 0.8 says that even a perfect questionnaire removes at most 80 percent of the inherent risk;
a questionnaire is a self-attestation, not an audit. Vendors never assessed get `score = 0`, so
their residual equals their inherent index. Ties in residual (common at the cap) are ranked by the
lower raw score first.

### 4. Findings, exceptions, calendar

- **Severity**: critical control at 0 credit = critical; critical control partial or stale = high;
  weight-3 question failed = high, partial = medium; weight-2 failed = medium, partial = low;
  weight-1 = low.
- **Due date** = assessment date + 30 / 60 / 90 / 180 days for critical / high / medium / low.
  `overdue` is true when the due date is before `--as-of` and the finding is still open.
- **Exception alerts**: `expired`, `expiring` (within 30 days), `active`, or `no_expiry`.
- **Review calendar**: next review = last review + tier cadence (month arithmetic, end-of-month
  clamped). Status `never_reviewed`, `overdue`, `due_soon` (within 60 days) or `scheduled`.
  Contracts ending within 90 days are `renewal_due`; past their end date, `ended`.

### 5. Portfolio view

- **Heatmap**: inherent tier (rows) by residual level (columns).
- **Concentration**: vendors holding regulated data, how many of those are business-critical,
  how many have production or network access, and how many sit at high or critical residual,
  plus the services with the most T1 and T2 vendors.
- **Trend**: per review cycle, mean and median score and count of vendors at high or critical
  residual.

## Evaluation

There is no ground truth for "risk", so `vendor-risk eval` does not report accuracy. It checks
three things. All numbers below are from `vendor-risk eval` with default settings (3000 property
trials, 200-vendor portfolios) on Windows, Python 3.14; the eval is seeded and deterministic.

### (a) Property checks

Random questionnaires across all four tiers, with random NA, missing answers and evidence ages.
Each trial upgrades one answer (no to partial, partial to yes), answers an unanswered question
with yes, or refreshes a yes or partial's evidence date.

| Check | Cases | Violations |
|---|---:|---:|
| Improving one answer or its evidence never lowers the score or raises residual | 2532 | 0 |
| A failed critical control caps the score at the fail cap | 4674 | 0 |
| A partial or stale critical control caps the score at the partial cap | 390 | 0 |

The test suite also runs an exhaustive version (every lite question, every pair of answers,
every tier) and checks the cap for each critical question one at a time.

What monotonicity does *not* cover: changing an answer to or from NA. Moving a valid NA to
"partial" adds a question with half credit and can lower the score; that is intended (NA means
"does not apply", not "full marks").

### (b) Planted scenario

The generator plants two groups in each 200-vendor portfolio:

- **weak** (10 percent): regulated data, system access, high or critical business dependence,
  answer quality 0.15 to 0.40;
- **decoys** (10 percent): the same inherent profile with answer quality 0.90 to 0.99.

The check is how many planted weak vendors land in the top residual decile (top 20 of 200), and
how many decoys get in there by mistake.

| Variant | Seeds | Weak in top decile | Recall | Decoys in top decile |
|---|---:|---:|---:|---:|
| weak vendors also fail one critical control | 5 | 80 of 100 | 0.80 | 12 of 100 |
| no forced critical failure | 5 | 77 of 100 | 0.77 | 9 of 100 |

Per seed (forced critical failure): 14, 17, 18, 15, 16 of 20 weak vendors in the top decile;
4, 2, 1, 2, 3 decoys.

Where the misses come from (seed 1, inspected by hand): the weak vendors that fall just outside
the top 20 have a lower inherent index (72.7 or 81.8; 72.7 is regulated data with user_data
access and high criticality) than most of the vendors above them (90.9 to 100). Residual multiplies by the
inherent index, so a T1 vendor with very high inherent risk and a single failed critical control
(score capped at 50) can outrank a weak vendor with somewhat lower inherent risk. The decoys
that get in are strong vendors that answered "no" to one critical control or had stale or undated
evidence on one, which caps them at 50 or 75. Whether that is a bug or the point of a critical
control is a policy call; the cap is configurable.

Caveat: the generator and the scorer were written by the same person with the same idea of what
"weak" means, so this check shows the pipeline behaves as designed. It does not show that the
design matches real-world risk.

### (c) Sensitivity to weight settings

One 200-vendor portfolio (seed 1), re-scored under each variant and compared with the default
ranking by residual.

| Variant | Spearman vs default | Top-decile overlap | Median rank move | Max rank move | Planted weak in top decile | High or critical residual |
|---|---:|---:|---:|---:|---:|---:|
| default | 1.000 | 1.000 | 0 | 0 | 14/20 | 55 |
| flat question weights | 0.999 | 0.950 | 1 | 22 | 14/20 | 56 |
| no domain or tier multipliers | 0.999 | 1.000 | 0 | 22 | 14/20 | 57 |
| no freshness decay | 0.961 | 1.000 | 6 | 71 | 14/20 | 52 |
| no critical-control cap | 0.950 | 0.700 | 10 | 54 | 19/20 | 33 |
| harsh partial (0.25) | 0.997 | 0.850 | 2 | 22 | 17/20 | 58 |
| control effectiveness 0.6 | 0.976 | 1.000 | 9 | 53 | 14/20 | 101 |
| control effectiveness 0.95 | 0.971 | 1.000 | 7 | 44 | 14/20 | 40 |

How to read it:

- Question, domain and tier weights barely matter for the ranking (Spearman 0.999). The
  inherent index and the critical-control cap do most of the work.
- The **cap** is the most influential setting. Removing it moves the top decile the most (70
  percent overlap) and puts 19 of 20 planted weak vendors in the top decile, but it also cuts the
  number of high or critical vendors from 55 to 33, because a vendor with good answers and one
  missing MFA control no longer counts as serious. Keeping the cap is a deliberate choice that
  one missing essential control matters more than many good answers; this table shows its cost.
- **Freshness decay** reshuffles the middle of the ranking (median move 6) without changing the
  top decile.
- **Control effectiveness** changes how many vendors land in the high and critical levels (40 to
  101) much more than it changes the order, so treat the level thresholds as tunable, not as
  facts.

## Limits

- The scoring is a heuristic. The weights, caps, thresholds and tier rules are judgment calls,
  not fitted to breach or incident data, and no claim is made that a higher residual predicts an
  incident.
- Questionnaire answers are self-reported. Evidence references are recorded, not verified; the
  tool cannot tell whether an attached policy says what the vendor claims.
- Evidence freshness uses `evidence_date` only. A recent date on old evidence will look fresh.
- The concentration view counts vendors; it does not model shared fourth parties (two vendors
  using the same cloud host) beyond the per-vendor subprocessor questions.
- The HTML report shows at most 120 open findings; `findings.csv` has all of them.
- The eval data is synthetic and was generated with the same assumptions the scorer uses.

## Data and question bank

- **Synthetic data only.** Every vendor in `examples/` and in the generator is invented
  ("Vendor 017 (file sync)"), domains are under `example.com`, and owners are role mailboxes
  under `example.com`. No real company or person is represented.
- **The question bank is original.** The 44 questions in
  `src/vendor_risk/data/questions.toml` (11 domains: access control, encryption, logging,
  incident response, continuity, subprocessors, data handling and retention, vulnerability
  management, secure development, privacy, physical) were written for this project. No text was
  copied from any published or proprietary questionnaire. You can replace the bank with
  `--questions my_bank.toml` using the same fields.
- Untrusted text from vendors (answers, notes, names) is escaped in the HTML report and the
  Markdown memos, and CSV and xlsx exports prefix cells that start with `=`, `+`, `-`, `@`, tab or
  carriage return so a spreadsheet will not run them as formulas.

## Development

```bash
pip install -e ".[dev,xlsx]"
ruff check .
pytest
```

CI runs ruff and pytest on Ubuntu and Windows with Python 3.11 and 3.14.

## Related projects

- [access-review](https://github.com/chasebuilds/access-review): user access review automation
- [retention-sched](https://github.com/chasebuilds/retention-sched): records retention schedule engine with legal holds

## License

MIT, see [LICENSE](LICENSE).
