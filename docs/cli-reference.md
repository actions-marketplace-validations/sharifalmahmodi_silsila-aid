# CLI reference
```
silsila --db silsila.db init-org "Charity A"
silsila --db silsila.db issue-key 1 admin --label office
silsila --db silsila.db import 1 beneficiaries.csv   # external_id,name,birth_year,sex,district
silsila --db silsila.db dedupe
silsila --db silsila.db review
silsila --db silsila.db stats
silsila --db silsila.db verify-ledger
silsila --db silsila.db worker
silsila match "أحمد محمد علي الحداد" "احمد محمد الحداد" --left-year 1990 --right-year 1990
silsila encode "أحمد محمد الحداد" --year 1990 --secret "$SHARED_SECRET"
silsila clk-match <clk-b64> <clk-b64>
silsila gate --pairs examples/ci-gate/pairs.json --baseline examples/ci-gate/baseline.json --candidate examples/ci-gate/passing.json  # exit 0 pass / 1 violations / 3 refusal
silsila --db silsila.db serve --port 8765   # console at /console
```
API: `GET /health /stats /beneficiaries /review /ledger/verify /metrics`,
`POST /beneficiaries /dedupe /review/{id} /distributions
/privacy/encode /privacy/match`. Bearer API key; roles
admin > reviewer > registrar > readonly.

Identity contract (0.8.0): `import` validates every CSV row before
inserting any (a bad row is refused by line number, exit 3, nothing
imported); blank `external_id`, nameless/title-only `name`, implausible
`birth_year` and unknown orgs are refused by field name across CLI, API
(named 400) and store. Optional CSV columns: `phone_hash,household_id`.

Resource envelope (0.9.0): oversized inputs are refused by name with
exit 3 before work starts — `match`/`encode` names over 256 chars or
32 tokens, `import` over 20,000 rows (split larger registries; a CSV
field over the csv module limit is a named refusal, not a crash),
`gate` fixtures over 5,000 pairs, encode secrets over 1,024 bytes.
The API caps request bodies at 65,536 bytes (named 400 before
reading) and the SDK client mirrors the caps before any network call.
