"""CLI: init, import CSV, dedupe, review, ledger, privacy encode, serve."""
from __future__ import annotations

import argparse
import csv
import json
import sys

from .linkage import Record, score_pair
from .privacy import dice, encode, from_b64, to_b64
from .store import Store

# Resource envelope (0.9.0): import validates every row before
# inserting any, so an unbounded CSV is an unbounded in-memory batch.
# Refused by name (exit 3) before validation; split larger registries.
MAX_IMPORT_ROWS = 20000


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="silsila",
                                description="Silsila Aid — beneficiary "
                                            "deduplication without sharing names")
    p.add_argument("--db", default="silsila.db")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("init-org"); s.add_argument("name")
    s = sub.add_parser("issue-key"); s.add_argument("org_id", type=int)
    s.add_argument("role"); s.add_argument("--label", default="")
    s = sub.add_parser("import"); s.add_argument("org_id", type=int)
    s.add_argument("csv_path")
    sub.add_parser("dedupe"); sub.add_parser("review")
    sub.add_parser("stats"); sub.add_parser("verify-ledger")
    sub.add_parser("worker")
    s = sub.add_parser("match"); s.add_argument("left"); s.add_argument("right")
    s.add_argument("--left-year", type=int); s.add_argument("--right-year", type=int)
    s = sub.add_parser("encode"); s.add_argument("name")
    s.add_argument("--year", type=int); s.add_argument("--secret", required=True)
    s = sub.add_parser("clk-match"); s.add_argument("left"); s.add_argument("right")
    s = sub.add_parser("gate")
    s.add_argument("--pairs", required=True)
    s.add_argument("--baseline", required=True)
    s.add_argument("--candidate", required=True)
    s.add_argument("--max-caught-drop-pp", type=float, default=2.0)
    s.add_argument("--max-sibling-false-link-increase-pp", type=float, default=1.0)
    s.add_argument("--max-sibling-flag-increase-pp", type=float, default=5.0)
    s.add_argument("--max-false-link-increase-pp", type=float, default=1.0)
    s.add_argument("--max-review-share-increase-pp", type=float, default=5.0)
    s.add_argument("--format", choices=("text", "json"), default="text")
    s = sub.add_parser("serve"); s.add_argument("--port", type=int, default=8765)
    s.add_argument("--host", default="127.0.0.1")
    args = p.parse_args(argv)
    if args.cmd == "gate":
        from .gate import GateRefusal, compare_configs
        try:
            bodies = []
            for path in (args.pairs, args.baseline, args.candidate):
                with open(path, encoding="utf-8") as fh:
                    bodies.append(json.load(fh))
            report = compare_configs(
                bodies[0], bodies[1], bodies[2],
                max_caught_drop_pp=args.max_caught_drop_pp,
                max_sibling_false_link_increase_pp=
                args.max_sibling_false_link_increase_pp,
                max_sibling_flag_increase_pp=
                args.max_sibling_flag_increase_pp,
                max_false_link_increase_pp=args.max_false_link_increase_pp,
                max_review_share_increase_pp=
                args.max_review_share_increase_pp)
        except (OSError, json.JSONDecodeError, GateRefusal) as exc:
            print(f"gate refused: {exc}", file=sys.stderr)
            return 3
        if args.format == "json":
            print(json.dumps(report, ensure_ascii=False, indent=1))
        else:
            for side in ("baseline", "candidate"):
                m = report[side]
                print(f"{side}: caught {m['caught_duplicate_rate']:.3f} "
                      f"sibling_false_link {m['sibling_false_link_rate']:.3f} "
                      f"sibling_flag {m['sibling_flag_rate']:.3f} "
                      f"false_link {m['false_link_rate']:.3f} "
                      f"review_share {m['review_share']:.3f}")
            for violation in report["violations"]:
                print(f"VIOLATION: {violation}")
            print("gate PASS" if report["passed"] else "gate FAIL")
        return 0 if report["passed"] else 1
    store = Store(args.db)
    try:
        return _run(store, args)
    except ValueError as exc:
        # Named refusal (identity/ledger/review contracts), exit 3 —
        # same convention as gate refusals; never a traceback.
        print(f"refused: {exc}", file=sys.stderr)
        return 3


def _run(store, args) -> int:
    if args.cmd == "init-org":
        print(json.dumps({"org_id": store.create_org(args.name)}))
    elif args.cmd == "issue-key":
        print(store.issue_key(args.org_id, args.role, args.label))
    elif args.cmd == "import":
        # Atomic import (0.8.0): validate every row first, naming the
        # offending CSV line, so a blank external_id halfway through a
        # file cannot silently merge people or leave a partial import.
        try:
            with open(args.csv_path, encoding="utf-8-sig") as fh:
                reader = csv.DictReader(fh)
                fields = set(reader.fieldnames or [])
                if not {"external_id", "name"} <= fields:
                    raise ValueError(
                        "csv must have external_id,name columns, got "
                        f"{sorted(fields)}")
                rows = list(reader)
        except csv.Error as exc:
            raise ValueError(f"csv refused: {exc}") from exc
        if len(rows) > MAX_IMPORT_ROWS:
            raise ValueError(
                f"csv rows exceed MAX_IMPORT_ROWS={MAX_IMPORT_ROWS} "
                f"({len(rows)} rows); split the import")
        parsed = []
        for i, row in enumerate(rows, start=2):
            try:
                parsed.append(store.validate_beneficiary(
                    args.org_id, row.get("external_id"), row.get("name"),
                    row.get("birth_year") or None, row.get("sex") or None,
                    row.get("district") or None,
                    row.get("phone_hash") or None,
                    row.get("household_id") or None))
            except ValueError as exc:
                raise ValueError(f"csv line {i}: {exc}") from exc
        for v in parsed:
            store.add_beneficiary(**v)
        print(json.dumps({"imported": len(parsed)}))
    elif args.cmd == "dedupe":
        flags = store.find_candidates()
        print(json.dumps({"flags": len(flags), "top": flags[:10]},
                         ensure_ascii=False, indent=1))
    elif args.cmd == "review":
        for r in store.review_queue():
            print(f"#{r['id']} {r['probability']:.3f} {r['band']} "
                  f"{r['left_name']} <-> {r['right_name']}"
                  f"{' [SIBLING PATTERN]' if r['sibling'] else ''}")
    elif args.cmd == "stats":
        print(json.dumps(store.stats(), indent=1))
    elif args.cmd == "verify-ledger":
        ok = store.verify_ledger(); print(json.dumps({"valid": ok}))
        return 0 if ok else 1
    elif args.cmd == "worker":
        print(json.dumps(store.run_next_job()))
    elif args.cmd == "match":
        s = score_pair(Record(args.left, args.left_year),
                       Record(args.right, args.right_year))
        print(json.dumps({"probability": round(s.probability, 4),
                          "band": s.band, "chain_score": round(s.chain_score, 4),
                          "sibling_pattern": s.sibling_pattern,
                          "evidence": {k: round(v, 3)
                                       for k, v in s.evidence.items()}},
                         ensure_ascii=False, indent=1))
    elif args.cmd == "encode":
        print(to_b64(encode(Record(args.name, args.year),
                            args.secret.encode())))
    elif args.cmd == "clk-match":
        print(json.dumps({"dice": round(dice(from_b64(args.left),
                                             from_b64(args.right)), 4)}))
    elif args.cmd == "serve":
        from .server import serve
        serve(args.db, args.host, args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
