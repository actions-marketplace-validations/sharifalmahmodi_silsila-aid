# Changelog
## 0.8.0 — 2026-12-30
- Beneficiary-identity contract: orgs, API keys and beneficiary rows —
  the identity everything else keys on — were the only unvalidated
  writes. Measured live on 0.7.0: two different people imported with
  `external_id=""` collapsed into one row (second name overwrote the
  first; dedupe never saw the first person), `external_id=None`
  manufactured a duplicate on every re-import, empty/title-only/
  digit-only names and orphan-org rows/keys were stored (the orphan key
  authenticated), duplicate org names crashed with an unnamed
  `IntegrityError`, wrong-typed fields stored raw or crashed in sqlite,
  empty-string optional fields wiped stored values on re-import, and two
  nameless records CLK-encoded to the identical padding-only filter
  (privacy dice 1.0; `hashes=0` made every CLK identical). Now
  `add_beneficiary`/`validate_beneficiary`, `create_org`, `issue_key`,
  `Record` and the CLK encode/dice/base64 boundary refuse by field name
  and store nothing (API: named 400; CLI: exit 3, CSV import validates
  every row first and names the offending line — atomic, no partial
  import). Invalid grids refused 21/21 + 8/8 + 12/12 with 0 rows stored;
  controls unchanged (identical pair link p=0.9954, dedupe flags 1, CLK
  same 1.0 / different 0.5586)
  (docs/beneficiary-identity.json,
  scripts/beneficiary_identity_benchmark.py). Declared losses: imports
  that relied on blank external ids or placeholder names now fail until
  the source registry supplies real ids/names; `external_id` and org
  names are stripped, so ids differing only by surrounding whitespace
  are the same identity; implausible birth years are refused at the
  store boundary instead of stored-and-ignored (Record-level unknown
  fields still become missing). Headline linkage metrics unchanged
  (declared, not re-run; no scoring code touched).
## 0.7.0 — 2026-12-29
- Review-decision finality: `decide_review` now enforces a state machine
  (pending/needs_visit decidable; confirmed_duplicate/confirmed_distinct
  final; withdrawn not decidable), refuses nonexistent review ids and
  empty actors by name (API: named 400 instead of 200/crash), and
  serialises check+update so racing reviewers cannot both decide.
  Legacy measured live on 0.6.0 (hand-built identical-name pair, review
  p=0.964): confirmed_distinct flipped to confirmed_duplicate merged the
  separated pair (clusters None/None -> 1/1); the reverse flip left the
  cluster merged under a "distinct" status with overlap warnings still
  firing; a withdrawn pair merged on stale evidence; nonexistent ids
  silently succeeded (distinct/needs_visit) or crashed with TypeError
  (duplicate); empty actor audit-logged. Now: illegal grid refused by
  name 15/15 with state unchanged 15/15, legal controls unchanged,
  10-thread race -> 1 accepted / 9 refused / 1 audit row
  (docs/review-finality.json, scripts/review_finality_benchmark.py).
  Declared losses: a mistaken final decision can no longer be flipped
  through the API/store (0.7.0 adds no reopen/unmerge path — that needs
  a deliberate design, not a silent overwrite), and repeating the same
  final decision is now a named refusal instead of a silent success, so
  retrying clients must treat "already decided" as done. Headline
  linkage metrics unchanged (declared, not re-run; no scoring touched).
## 0.6.0 — 2026-12-27
- CI sibling-safety gate: `silsila gate --pairs --baseline --candidate`
  scores the same labelled duplicate/sibling/distinct pairs under two
  matcher configs and exits 1 naming violations when caught duplicates
  drop, sibling false-link/flag rates rise, overall false-links rise, or
  the review queue floods; refusals by name exit 3. Composite
  `action.yml` + CI job run the shipped action on the passing fixture
  and assert the regressed fixture (sibling inhibition off: sibling
  flag rate 8.3% -> 91.7%, review share 11.1% -> 38.9%) fails
  (docs/ci-gate.json, scripts/ci_gate_benchmark.py). Before 0.6.0 there
  was no gate/action and `match` exited 0 whatever band it printed.
  Headline linkage metrics unchanged.
## 0.5.0 — 2026-12-26
- Ledger integrity: distribution appends are serialised, so concurrent
  registrars can no longer fork the hash chain (legacy measured live on
  0.4.0: 10 threads x 3 -> 18/30 entries, duplicated prev_hash, 
  verify_ledger False on untampered data). Invalid entries (unknown
  beneficiary/org/review, non-positive or non-finite amount, empty
  aid_type/currency/period) are refused by field name before writing;
  API returns named 400s instead of dropping the connection
  (docs/ledger-integrity.json, scripts/ledger_benchmark.py). Headline
  linkage metrics unchanged.
## 0.4.0 — 2026-12-25
- Reimport contract: re-importing a beneficiary now applies corrected
  phone_hash/household_id (silently dropped before 0.4.0); omitted optional
  fields preserve stored values instead of wiping them. Re-running dedupe
  refreshes pending-pair probability/band/evidence, withdraws pending pairs
  a correction made distinct (status='withdrawn', kept for audit; decided
  rows never withdrawn), revives withdrawn pairs that flag again, and no
  longer returns already-decided pairs as new flags. Legacy measured live
  on 0.3.0: correction dropped, decided pair re-flagged, corrected pair
  still pending at 0.9863 (docs/reimport-contract.json,
  scripts/reimport_benchmark.py). Headline linkage metrics unchanged.
## 0.3.0 — 2026-12-24
- Field canonicalisation at the Record boundary: sex (M/male/ذكر,
  F/female/أنثى), district (case/article/مدينة-محافظة prefixes) and
  birth_year (int/float/string, plausibility window) encodings from
  different registries now agree; unknown/implausible values are missing,
  never mismatch or crash. Measured on 2,000 same-person pairs (real
  names, disclosed equivalent variants): link 7 -> 1,999, crashes
  667 -> 0; true mismatches still -3.2/-0.7
  (docs/field-canonicalisation.json, scripts/field_benchmark.py).
## 0.2.0 — 2026-12-23
- Cross-script Arabic<->Latin matching: script-independent consonant
  skeleton in scoring (capped 0.89; ambiguous isms review, never auto-link
  on names alone), blocking keys, and CLK privacy features. Latin chain
  parsing (al-/el-/ben-/abdul/kunya/titles, Maghreb ch/ben- forms,
  surname-first and omission handling). Measured on 2,881 real ar/en
  pairs: link+review 0% -> 90.1%, AUC 0.500 -> 0.975, sibling false-link
  0.59% (docs/cross-script.json, scripts/cross_script_benchmark.py).
- Transitive cluster merge in decide_review: a person confirmed across
  3+ organisations ends in one cluster in any decision order; overlap
  ledger warnings now fire for every later distribution.
- Arabic-Arabic benchmark rerun: AUC 0.9934 (was 0.9943), positive caught
  96.8%, sibling false-link 0.50% (was 0.23%) — printed, not buried.
## 0.1.0 — 2026-12-20
- SILSILA linkage: Arabic chain alignment, IDF weights, sibling inhibition,
  Fellegi–Sunter field evidence, link/review/distinct bands.
- CLK privacy-preserving cross-organisation matching.
- Multi-org store: hashed role API keys, human review queue, hash-chained
  distribution ledger with overlap warnings, job queue, audit log.
- HTTP API + Arabic RTL console, SDK, CLI, Docker/compose, CI.
- Benchmark on real Arabic person names with sibling hard negatives.
