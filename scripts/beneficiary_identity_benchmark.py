"""Beneficiary-identity contract benchmark (0.8.0).

Gap (measured live on unmodified 0.7.0, 2026-12-30): the store validated
distributions (0.5.0) and review decisions (0.7.0) but not the identity
rows everything else keys on. `add_beneficiary` accepted anything:
- two different people imported with external_id="" collapsed into ONE
  row (UNIQUE(org_id, external_id) + upsert): the second name overwrote
  the first, dedupe never saw the first person, and later distributions
  attach to the merged row — a silent identity merge with no review;
- external_id=None re-imported as a new row every time (SQLite UNIQUE
  admits many NULLs), manufacturing a duplicate of the same person;
- empty / whitespace / title-only / punctuation-only / digit-only /
  None / int names were stored; a title-only name parses to zero
  identity tokens, and two such records CLK-encode to the identical
  padding-only filter: privacy dice 1.0 between two nameless records,
  and hashes=0 made every CLK identical (dice 1.0 for different people);
- orphan org_id beneficiaries and API keys for nonexistent orgs were
  accepted (the key authenticates); duplicate org names crashed with an
  unnamed sqlite3.IntegrityError; empty/None/int org names were stored;
- wrong-typed fields were stored raw or crashed unnamed in sqlite
  (district list -> ProgrammingError), and re-importing with empty-string
  optional fields wiped stored sex/district/phone/household (COALESCE
  only preserves NULL).

Pre-registered pass bars for current code (fixed before the fix):
B1. Every invalid beneficiary case in the grid is refused with a named
    ValueError and stores nothing (row count unchanged).
B2. Identity collapse prevented: two distinct people with blank
    external_id are both refused, 0 rows; None external_id re-import
    refused, no manufactured duplicate.
B3. Org/key contract: duplicate org name, empty/None/int org name,
    orphan-org API key and non-string key label refused by name
    (no IntegrityError, no authenticating orphan key).
B4. CLK identity: empty/title-only name, empty secret, hashes=0,
    non-multiple-of-8 or zero bits, empty dice input and invalid/empty
    base64 refused by name; no padding-only CLK can be produced.
B5. Controls unchanged: valid add + re-import correction + omitted-field
    preservation still work, empty-string optional fields preserve
    stored values, string birth_year canonicalises to int, valid CLK
    same-person dice > different-person dice, identical-name pair still
    flags in the link band, dedupe still flags the cross-org pair.

Fixture data is hand-built and disclosed; this measures identity-row
integrity, not field accuracy. Headline linkage metrics are unchanged
(declared, not re-run): no scoring code is touched.
"""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from silsila.linkage import Record, score_pair  # noqa: E402
from silsila.privacy import dice, encode, from_b64  # noqa: E402
from silsila.store import Store  # noqa: E402

LEGACY_0_7_0 = {
    "B1_invalid_beneficiary_refused": "0/21 (19 stored, 2 unnamed sqlite "
                                      "ProgrammingError crashes)",
    "B2_blank_external_collapse": "two distinct people, external_id='' "
                                  "-> 1 row, second name overwrote first",
    "B2_none_external_reimport": "same person, external_id=None -> 2 rows",
    "B3_org_key_refused": "0/8 (duplicate org crashed IntegrityError; "
                          "orphan-org key authenticated)",
    "B4_clk_refused": "1/12 (empty vs title-only name CLK dice 1.0; "
                      "hashes=0 accepted; bits=100/0 crashed unnamed)",
    "B5_empty_string_reimport": "wiped stored sex/district/phone_hash/"
                                "household_id to ''",
    "controls": "identical pair link p=0.9954, dedupe flags 1, "
                "CLK same 1.0 / different 0.5586",
}


def fresh():
    store = Store(tempfile.mktemp(suffix=".db"))
    return store, store.create_org("A")


def attempt(fn):
    try:
        return f"ACCEPTED {fn()!r}"
    except ValueError as exc:
        return f"refused: {exc}"
    except Exception as exc:  # noqa: BLE001 - a crash is a failed bar
        return f"CRASH {type(exc).__name__}: {exc}"


def main() -> None:
    name = "محمد أحمد علي الحداد"
    # B1 invalid beneficiary grid: (label, kwargs overrides)
    grid = [
        ("external_id blank", dict(external_id="")),
        ("external_id whitespace", dict(external_id="   ")),
        ("external_id None", dict(external_id=None)),
        ("external_id int", dict(external_id=123)),
        ("name empty", dict(name="")),
        ("name whitespace", dict(name="   ")),
        ("name title-only", dict(name="الشيخ الحاج")),
        ("name punctuation-only", dict(name="!!!")),
        ("name digit-only", dict(name="12345")),
        ("name None", dict(name=None)),
        ("name int", dict(name=123)),
        ("org_id orphan", dict(org_id=999)),
        ("org_id bool", dict(org_id=True)),
        ("org_id string", dict(org_id="1")),
        ("birth_year text", dict(birth_year="abc")),
        ("birth_year implausible", dict(birth_year=1700)),
        ("birth_year bool", dict(birth_year=True)),
        ("sex int", dict(sex=123)),
        ("district list", dict(district=["صنعاء"])),
        ("phone_hash int", dict(phone_hash=999)),
        ("household_id list", dict(household_id=["hh1"])),
    ]
    invalid = {}
    for label, over in grid:
        store, org = fresh()
        kw = dict(org_id=org, external_id="e1", name=name, birth_year=1990)
        kw.update(over)
        before = len(store.beneficiaries())
        result = attempt(lambda: store.add_beneficiary(**kw))
        invalid[label] = {"result": result,
                          "rows_stored": len(store.beneficiaries()) - before}

    # B2 identity collapse / manufactured duplicate
    store, org = fresh()
    r1 = attempt(lambda: store.add_beneficiary(org, "", name, 1990))
    r2 = attempt(lambda: store.add_beneficiary(
        org, "", "فاطمة علي النجار", 1985))
    collapse = {"first": r1, "second": r2,
                "rows": len(store.beneficiaries(org)),
                "names": [r["name"] for r in store.beneficiaries(org)]}
    store, org = fresh()
    n1 = attempt(lambda: store.add_beneficiary(org, None, name, 1990))
    n2 = attempt(lambda: store.add_beneficiary(org, None, name, 1990))
    none_ext = {"first": n1, "second": n2,
                "rows": len(store.beneficiaries(org))}

    # B3 org / key contract
    store, org = fresh()
    org_grid = {
        "duplicate org name": attempt(lambda: store.create_org("A")),
        "org name empty": attempt(lambda: store.create_org("")),
        "org name whitespace": attempt(lambda: store.create_org("  ")),
        "org name None": attempt(lambda: store.create_org(None)),
        "org name int": attempt(lambda: store.create_org(123)),
        "key for orphan org": attempt(
            lambda: bool(store.authenticate(
                store.issue_key(999, "admin")))),
        "key label int": attempt(lambda: store.issue_key(org, "admin", 7)),
        "key org bool": attempt(lambda: store.issue_key(True, "admin")),
    }

    # B4 CLK identity contract
    real = Record(name, 1990)
    clk_grid = {
        "encode empty name": attempt(lambda: encode(Record(""), b"s")),
        "encode title-only name": attempt(
            lambda: encode(Record("الشيخ الحاج"), b"s")),
        "encode empty secret": attempt(lambda: encode(real, b"")),
        "encode secret str": attempt(lambda: encode(real, "secret")),
        "encode hashes=0": attempt(lambda: encode(real, b"s", hashes=0)),
        "encode hashes bool": attempt(
            lambda: encode(real, b"s", hashes=True)),
        "encode bits=100": attempt(lambda: encode(real, b"s", bits=100)),
        "encode bits=0": attempt(lambda: encode(real, b"s", bits=0)),
        "dice empty": attempt(lambda: dice(b"", b"")),
        "dice str input": attempt(lambda: dice("abc", "abc")),
        "from_b64 invalid": attempt(lambda: from_b64("!!!not-b64!!!")),
        "from_b64 empty": attempt(lambda: from_b64("")),
    }
    # legacy-only evidence, recomputed only if the old behaviour exists
    try:
        legacy_clk_dice = dice(encode(Record(""), b"s"),
                               encode(Record("الشيخ"), b"s"))
    except Exception:  # noqa: BLE001
        legacy_clk_dice = None

    # B5 controls
    store, org = fresh()
    org_b = store.create_org("B")
    a = store.add_beneficiary(org, "a1", name, "1990", "M", "صنعاء",
                              "phoneOLD", "hhOLD")
    b = store.add_beneficiary(org_b, "b1", name, 1990, "M", "صنعاء")
    store.add_beneficiary(org, "a1", name, 1990, "M", "صنعاء",
                          "phoneNEW", "hhNEW")       # correction applies
    store.add_beneficiary(org, "a1", name)            # omitted preserves
    store.add_beneficiary(org, "a1", name, None, "", "", "", "")
    row = [r for r in store.beneficiaries(org) if r["id"] == a][0]
    flags = store.find_candidates()
    pair = score_pair(Record(name, 1990), Record(name, 1990))
    clk_same = dice(encode(real, b"s"), encode(Record(name, 1990), b"s"))
    clk_diff = dice(encode(real, b"s"),
                    encode(Record("فاطمة علي النجار", 1985), b"s"))
    controls = {
        "stored_row": {k: row[k] for k in
                       ("external_id", "birth_year", "sex", "district",
                        "phone_hash", "household_id")},
        "dedupe_flags": len(flags),
        "identical_pair_band": pair.band,
        "identical_pair_probability": round(pair.probability, 4),
        "clk_same_dice": round(clk_same, 4),
        "clk_diff_dice": round(clk_diff, 4),
        "beneficiaries_total": len(store.beneficiaries()),
    }

    def refused(d):
        return sum(1 for v in d.values()
                   if (v["result"] if isinstance(v, dict) else v)
                   .startswith("refused"))

    bars = {
        "B1_invalid_beneficiary_refused":
            f"{refused(invalid)}/{len(invalid)}",
        "B1_rows_stored_by_invalid":
            sum(v["rows_stored"] for v in invalid.values()),
        "B2_blank_external_collapse": collapse,
        "B2_none_external_reimport": none_ext,
        "B3_org_key_refused": f"{refused(org_grid)}/{len(org_grid)}",
        "B4_clk_refused": f"{refused(clk_grid)}/{len(clk_grid)}",
        "B5_controls": controls,
    }
    passed = (
        refused(invalid) == len(invalid)
        and bars["B1_rows_stored_by_invalid"] == 0
        and collapse["rows"] == 0 and none_ext["rows"] == 0
        and refused(org_grid) == len(org_grid)
        and refused(clk_grid) == len(clk_grid)
        and row["birth_year"] == 1990 and row["sex"] == "M"
        and row["district"] == "صنعاء" and row["phone_hash"] == "phoneNEW"
        and row["household_id"] == "hhNEW"
        and len(flags) == 1 and pair.band == "link"
        and clk_same == 1.0 and clk_diff < clk_same)
    result = {
        "fixture": "hand-built identity cases, disclosed; not field data",
        "legacy_0_7_0_measured_live": LEGACY_0_7_0,
        "legacy_clk_empty_vs_title_dice": legacy_clk_dice,
        "invalid_beneficiary_grid_current": invalid,
        "org_key_grid_current": org_grid,
        "clk_grid_current": clk_grid,
        "pre_registered_bars": bars,
        "passed": passed,
        "headline_linkage_metrics": "unchanged (declared, not re-run)",
    }
    out = (Path(__file__).resolve().parents[1] / "docs"
           / "beneficiary-identity.json")
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print("PASS" if passed else "FAIL")
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
