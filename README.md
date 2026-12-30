# Silsila Aid سلسلة — deduplicate beneficiaries without sharing names

**Two charities, one beneficiary list each, and neither will hand the other
its names. Who is double-counted?** Silsila Aid is a self-hosted platform
for zakat funds, charities and NGO consortia that finds probable duplicate
beneficiaries across organisations — in Arabic, where a name is a
patronymic chain and the hardest false match is a brother — without raw
names ever crossing the boundary, and without ever auto-denying aid.

![CI](https://github.com/sharifalmahmodi/silsila-aid/actions/workflows/ci.yml/badge.svg)
![License: MIT](https://img.shields.io/badge/license-MIT-green)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![Zero dependencies](https://img.shields.io/badge/dependencies-zero-brightgreen)

![Review queue: probable duplicate flagged, brother not merged](docs/screenshots/01-review-queue.png)

## Measured on real Arabic names (11,628 names, 35,579 pairs)

Base names are real Arabic Wikipedia person titles; the second registry is
simulated with a documented corruption model (hamza/alef, ta-marbuta,
middle-token omission, bin insertion, dot-confusable typos, kunya prefix),
with sibling and same-nisba hard negatives. Name-only scoring. Full method,
ablations and limits in [docs/benchmarks.md](docs/benchmarks.md); rerun with
`scripts/fetch_data.py` + `scripts/benchmark.py`.

| Method | AUC | AP |
|---|---:|---:|
| Exact folded match | 0.719 | 0.701 |
| Plain Levenshtein (unadapted) | 0.957 | 0.921 |
| Token Jaccard | 0.915 | 0.876 |
| SILSILA without sibling inhibition | 0.985 | 0.978 |
| **SILSILA** | **0.994** | **0.990** |

- 96.4% of true duplicates caught (link + human-review bands);
  **sibling false-link rate 0.23%** — brothers are not merged.
- Privacy mode (CLK Bloom filters, no raw names): Dice AUC **0.938**,
  mean Dice 0.859 same person vs 0.533 different.
- Blocking: 20,000-record registry → 789,184 candidate pairs instead of
  199,990,000 all-pairs (0.77s). API load: ~870 POST/s, ~1,170 GET/s
  on the build VM (stdlib HTTP, SQLite).

### Cross-script lists (0.2.0): Arabic list vs Latin list
Agency/UN intake is often Latin-script while local lists are Arabic; before
0.2.0 the same person across scripts scored ~0. A script-independent
consonant skeleton (محمد/Mohammed/Muhammad → `mhmd`, خالد/Khaled → `xld`)
now feeds scoring, blocking and CLK privacy encoding, capped so ambiguous
isms (محمد/محمود, حسن/حسين — identical skeletons) never auto-link on names
alone. Measured on **2,881 real Arabic↔Latin name pairs** (arwiki titles +
enwiki langlinks, human transliteration): **90.1%** of true pairs in
link+review bands (was 0%), AUC **0.975**, sibling false-link **0.59%**,
blocking recall 93.1%. Rerun: `scripts/cross_script_benchmark.py`;
results in [docs/cross-script.json](docs/cross-script.json). 0.2.0 also
fixes transitive cluster merging (a person confirmed across 3+ lists now
ends in one cluster, so overlap warnings fire).

### Field encodings (0.3.0): same person, different registry conventions
Organisations encode the same fields differently — sex `M`/`male`/`ذكر`,
district case/article variants, `birth_year` as int vs JSON/CSV string.
Before 0.3.0 these compared raw: equivalent encodings scored as mismatches
(sex −3.2 log-odds) and a string year crashed scoring. Fields are now
canonicalised once at the `Record` boundary; unknown/implausible values
become missing (no evidence), never disagreement. Measured on **2,000
same-person pairs** (real Arabic names, disclosed equivalent field
variants): link band **7 → 1,999**, crashes **667 → 0** — identical to the
same-encoding control; true sex/district mismatches still penalised
(−3.2/−0.7). Rerun: `scripts/field_benchmark.py`; results in
[docs/field-canonicalisation.json](docs/field-canonicalisation.json).

![Field canonicalisation benchmark](docs/screenshots/05-field-canonicalisation.png)

### Registry corrections (0.4.0): re-import and re-dedupe stay honest
Registries correct records. Before 0.4.0 a corrected `phone_hash` or
`household_id` on re-import was silently dropped, re-running dedupe left
stale probability/evidence in the review queue, a pair corrected to a
different person stayed pending at 0.9863, and already-decided pairs came
back as new flags. Now corrections apply (omitted fields preserve, never
wipe), pending evidence refreshes, no-longer-flagged pending pairs are
withdrawn (kept for audit, never decided rows), and decided pairs are not
re-flagged. Measured in
[docs/reimport-contract.json](docs/reimport-contract.json), rerun with
`scripts/reimport_benchmark.py`.

![Reimport contract benchmark](docs/screenshots/06-reimport-contract.png)


![Cross-script benchmark](docs/screenshots/04-cross-script.png)
![Benchmark table](docs/screenshots/02-benchmark.png)
![Privacy mode and scale](docs/screenshots/03-privacy-scale.png)

### Ledger integrity (0.5.0): concurrent registrars cannot fork the chain
The aid ledger is hash-chained and append-only — but before 0.5.0 the
`prev_hash` read and the insert were not atomic on the shared connection
behind the threaded server. Measured live on 0.4.0: 10 threads × 3
distributions landed **18/30** entries with thread errors, duplicated
`prev_hash` values, and `verify_ledger()` **False on untampered data**;
unknown beneficiaries, negative/zero/NaN amounts, empty aid types and
bogus review ids were appended permanently. Appends are now serialised
and invalid entries refused by field name before writing (API: named
400s): same workload lands **30/30**, chain verifies, invalid grid
refused 6/6. Rerun: `scripts/ledger_benchmark.py`; results in
[docs/ledger-integrity.json](docs/ledger-integrity.json).

![Ledger integrity benchmark](docs/screenshots/07-ledger-integrity.png)

### CI sibling-safety gate (0.6.0): a config change cannot merge brothers silently
Before 0.6.0 there was no gate and no GitHub Action, and `silsila match`
exited 0 whatever band it printed — disabling sibling inhibition, the
protection SILSILA exists for, passed any pipeline. `silsila gate --pairs
--baseline --candidate` now scores the same labelled
duplicate/sibling/distinct pairs under two matcher configs and exits 1
naming violations when caught duplicates drop, sibling false-link/flag
rates rise, overall false-links rise, or the review queue floods
(refusals by name exit 3). On the shipped fixture (36 hand-built labelled
pairs, disclosed): passing config exit 0 (caught 100%, sibling flag
8.3%); sibling inhibition off exit 1 (sibling flag **8.3% → 91.7%**,
review share 11.1% → 38.9% — the similar-ism cap keeps brothers in
review rather than auto-link, so the flag rate is the honest alarm).
Composite `action.yml` included; CI runs the shipped action and asserts
the regressed fixture fails. Rerun: `scripts/ci_gate_benchmark.py`;
results in [docs/ci-gate.json](docs/ci-gate.json).

![CI sibling-safety gate](docs/screenshots/08-ci-gate.png)

### Review-decision finality (0.7.0): a human's decision cannot be flipped
The human review queue is the safety core — but before 0.7.0
`decide_review` updated any row unconditionally. Measured live on 0.6.0
(hand-built identical-name pair, review p=0.964): a reviewer's
`confirmed_distinct` could be flipped to `confirmed_duplicate`
afterwards, merging the two people they had separated (clusters
None/None → 1/1); the reverse flip left the cluster merged under a
"distinct" status, overlap warnings still firing; a withdrawn pair
could be merged on stale evidence; a nonexistent review id silently
"succeeded" (API 200) or crashed with `TypeError`; an empty actor was
audit-logged. Decisions now follow a state machine — pending and
needs_visit are decidable, confirmed decisions are final, withdrawn
pairs must be re-flagged on current evidence first — with named
refusals (API 400) and serialised check+update. Illegal grid refused
**15/15** with state unchanged **15/15**; legal controls unchanged;
10 racing reviewers → 1 accepted, 9 refused, 1 audit row. Declared
loss: a mistaken final decision cannot be flipped via the API in
0.7.0 (no reopen/unmerge path yet — by design, not silent overwrite),
and repeating a final decision is a named refusal, not silent success.
Rerun: `scripts/review_finality_benchmark.py`; results in
[docs/review-finality.json](docs/review-finality.json). Screenshot
below is a PIL rendering of the real benchmark output.

![Review-decision finality benchmark](docs/screenshots/09-review-finality.png)

### Beneficiary identity (0.8.0): a blank id cannot merge two people
Distributions and review decisions were validated — but the identity
rows everything keys on were not. Measured live on 0.7.0: two different
people imported with `external_id=""` collapsed into **one row** (the
second name overwrote the first, dedupe never saw the first person, and
distributions attach to the merged row — a silent identity merge with no
human review); `external_id=None` manufactured a duplicate on every
re-import; empty, title-only and digit-only names were stored, and two
nameless records CLK-encoded to the identical padding-only filter
(privacy dice **1.0** between two different people; `hashes=0` made every
CLK identical); an API key for a nonexistent org authenticated; a
duplicate org name crashed unnamed. Identity writes now refuse by field
name and store nothing — store, API (named 400), CLI (exit 3; CSV import
validates every row first, names the offending line, imports atomically)
and the CLK boundary. Invalid grids refused **21/21 + 8/8 + 12/12**, 0
rows stored; controls unchanged (identical pair link p=0.9954, CLK same
1.0 / different 0.5586). Declared loss: registries must supply real
external ids and names — blank-id imports now fail loudly instead of
merging people quietly. Rerun:
`scripts/beneficiary_identity_benchmark.py`; results in
[docs/beneficiary-identity.json](docs/beneficiary-identity.json).
Screenshot below is a PIL rendering of the real benchmark output.

![Beneficiary identity benchmark](docs/screenshots/10-beneficiary-identity.png)

### Resource envelope (0.9.0): a tiny argument cannot buy unbounded work
Measured live on 0.8.0: CLK `bits=800000` (one small int) built a
100KB filter with a 400,000-iteration padding loop (**0.785s**),
`hashes=5000` cost **0.717s** of HMAC; scoring is quadratic in name
size (one differing 2,000-char token **5.063s**, 400 tokens
**15.654s**) and `Record` accepted any length at every door; an HTTP
`Content-Length: 100000000` with a 2-byte body blocked the handler in
`read()` with no response after 2.0s (body read unbounded, before
auth); `find_candidates(org_ids=<200k list>)` over 2,000 rows took
**3.801s** of linear scans, and 100 identical rows re-parsed and
re-scored their way to 4,950 flags in **3.492s**; 1MB
`external_id`/`district`/`aid_type` values and a 5MB job payload were
stored verbatim. Now named caps are refused **by field name before
allocation** at every door (SDK exception, API 400, CLI exit 3, client
pre-check before network, worker named job failure):

| Cap | Value | Cap | Value |
|---|---:|---|---:|
| `MAX_NAME_CHARS` / `MAX_NAME_TOKENS` | 256 / 32 | `MAX_BODY_BYTES` | 65,536 |
| `MAX_CLK_BITS` / `MAX_CLK_HASHES` | 16,384 / 64 | `MAX_EXTERNAL_ID_CHARS` | 128 |
| `MAX_CLK_BYTES` / `MAX_SECRET_BYTES` | 2,048 / 1,024 | `MAX_TEXT_FIELD_CHARS` | 256 |
| `MAX_ORG_IDS` / `MAX_GATE_PAIRS` | 1,000 / 5,000 | `MAX_IMPORT_ROWS` | 20,000 |
| `MAX_JOB_PAYLOAD_BYTES` | 16,384 | `MAX_ORG_NAME_CHARS` | 200 |

Boundaries accepted and measured (256-char name, 32 tokens,
bits=16384+hashes=64 in 0.022s, 5,000 gate pairs, 20,000-row import,
65,536-byte body → 201); bounded token/skeleton caches and parse-once
records cut 100-identical-row dedupe **3.492s → 0.303s** with the same
4,950 flags; controls byte-identical (identical pair link p=0.9954,
CLK same 1.0 / different 0.5586). Declared breaking: names/fields,
CLK parameters, bodies, gate fixtures, imports and job payloads above
the caps are now refused (split imports; CLKs encoded above 16,384
bits can no longer be compared). Declared residuals: no pagination on
GET list endpoints yet, and dedupe candidate pairs still scale with
the operator's own registry (a pair cap below the documented
789,184-pair blocking scale would refuse legitimate runs, so repeated
work was cached instead). Rerun:
`scripts/resource_envelope_benchmark.py`; results in
[docs/resource-envelope.json](docs/resource-envelope.json).
Headline linkage metrics unchanged (declared, not re-run; no scoring
weights or thresholds touched). Screenshot below is a PIL rendering
of the real benchmark output.

![Resource envelope benchmark](docs/screenshots/11-resource-envelope.png)

## Why this exists
UNHCR's Refugee Zakat Fund alone reached over 1,000,000 beneficiaries in
2025; WFP assisted 2.939M people in Yemen while 5.8M were excluded by
funding cuts. Every duplicated parcel displaces someone else — yet
charities cannot simply merge lists: names are sensitive, brothers look
identical to generic matchers, and heavy social-protection platforms
(OpenSPP/OpenG2P/MOSIP) assume Kubernetes teams or national biometrics.
Silsila runs on a charity-office laptop, in Arabic, with a human deciding
every flag. Prior art and market: [docs/prior-art-and-market.md](docs/prior-art-and-market.md).

## The SILSILA algorithm
**SILSILA** (Skeleton-Indexed Linkage with Sibling Inhibition and Ledger
Audit), by Sharif Ahmed Mohammed Musaed AL-MAHMODI (AI-assisted):
Arabic chain parsing (ism/nasab/nisba/kunya), confusable-aware token
distance, Needleman–Wunsch chain alignment with position-priced gaps,
registry-frequency (IDF) token weights, specificity scaling so محمد أحمد
never auto-links, sibling inhibition, Fellegi–Sunter field evidence, and
link/review/distinct bands. Adapted known methods are credited with
before/after numbers in [docs/algorithms.md](docs/algorithms.md).

## The giant system (not a matcher script)
- **API + Arabic RTL console** — role-checked keys (admin/reviewer/
  registrar/readonly), review queue with evidence and sibling warnings
- **Worker job queue** — dedupe batches; **Prometheus `/metrics`**, `/health`
- **Multi-organisation store** — one SQLite file; hashed API keys;
  audit log of every review decision
- **Hash-chained aid ledger** — append-only distributions, overlap
  warnings for same cluster + aid type + period, tamper-evident verify
- **Privacy mode** — CLK Bloom-filter encoding locally; only bit arrays
  are compared across organisations (threat model documented)
- **SDK + CLI** — CSV import, dedupe, review, ledger verify, encode/match
- **Self-host** — Docker/compose, zero runtime dependencies, backup =
  copy one file; rollback = restore it

## Quickstart
```bash
pip install .
silsila --db silsila.db init-org "Charity A"
silsila --db silsila.db issue-key 1 admin
silsila --db silsila.db import 1 beneficiaries.csv
silsila --db silsila.db dedupe
silsila --db silsila.db review
silsila --db silsila.db serve --port 8765   # Arabic console at /console
# or: docker compose up
PYTHONPATH=src python examples/two_charities.py
```

## Safety rules
A match flag **never denies aid**: overlaps warn, humans decide, decisions
are audit-logged. CLK filters are defence-in-depth, not anonymity — read
[docs/operations-and-safety.md](docs/operations-and-safety.md) before
exchanging them. Eligibility/Sharia governance stays with your organisation.

## Limits (printed, not buried)
Benchmark proves matching mechanics on real names with a simulated second
registry — not field accuracy; a real-registry pilot is the next gate.
Homonyms with identical chain + birth year need field visits. Dialect
nicknames are roadmap; Latin transliterations shipped in 0.2.0 (above) but dialect spellings beyond the skeleton rules still miss. District/
consortium scale, not national-ID scale.

## Docs
[Algorithms & provenance](docs/algorithms.md) ·
[Benchmarks](docs/benchmarks.md) · [Architecture](docs/architecture.md) ·
[Prior art & market](docs/prior-art-and-market.md) ·
[Operations & safety](docs/operations-and-safety.md) ·
[CLI reference](docs/cli-reference.md) · [FAQ](docs/faq.md) ·
[Scorecard & harsh judge](docs/scorecard-and-harsh-judge.md) ·
[ADRs](docs/adr/)

MIT. Built with AI assistance; algorithm design, evaluation choices and
safety rules are the maintainer's and documented for defence.
