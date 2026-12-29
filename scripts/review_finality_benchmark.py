"""Review-decision finality benchmark (0.7.0).

Gap (measured live on unmodified 0.6.0, 2026-12-29, hand-built fixture:
identical name + birth year on two org lists, flagged review p=0.964):
decide_review updated any review_queue row unconditionally, so
- confirmed_distinct -> confirmed_duplicate was ACCEPTED and merged the
  two people a reviewer had separated (clusters None/None -> 1/1);
- confirmed_duplicate -> confirmed_distinct was ACCEPTED but the cluster
  stayed merged, so same-period overlap warnings kept firing under a
  status claiming the pair is distinct;
- a withdrawn pair (evidence no longer flags it) could be decided and
  merged on stale evidence;
- a nonexistent review_id silently "succeeded" for confirmed_distinct /
  needs_visit (API returned 200) and crashed with TypeError
  ('NoneType' object is not subscriptable) for confirmed_duplicate;
- an empty actor was accepted and audit-logged as decided_by=''.

Pre-registered pass bars for current code (fixed before the fix):
1. Every illegal transition in the grid below is refused with a named
   ValueError (no silent success, no crash): final->other-final,
   final->same-final (repeat), final->needs_visit, withdrawn->any,
   nonexistent id x3 decisions, empty/whitespace actor, unknown decision.
2. After each refusal the row status, decided_by and both cluster_ids
   are byte-identical to before the attempt.
3. Legal controls unchanged: pending->confirmed_duplicate merges,
   pending->confirmed_distinct does not, pending->needs_visit->
   confirmed_duplicate merges, needs_visit->confirmed_distinct and
   needs_visit->needs_visit are accepted.
4. Overlap-warning consistency: after a refused duplicate->distinct
   flip, status still says confirmed_duplicate and the warning fires;
   after a refused distinct->duplicate flip, no merge and no warning.
5. Concurrency: 10 threads racing final decisions on one pending pair
   -> exactly 1 accepted, 9 named refusals, one audit decision row.

Fixture data is hand-built and disclosed; this measures decision-state
integrity, not field accuracy. Headline linkage metrics are unchanged
(declared, not re-run): no scoring code is touched.
"""
import json
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from silsila.store import Store  # noqa: E402

LEGACY_0_6_0 = {
    "distinct_to_duplicate": "ACCEPTED, clusters None/None -> 1/1 (merged)",
    "duplicate_to_distinct": "ACCEPTED, status=confirmed_distinct but "
                             "clusters stayed 1/1, overlap warning fired",
    "withdrawn_to_duplicate": "ACCEPTED, merged on stale evidence",
    "nonexistent_confirmed_distinct": "silent success (API 200)",
    "nonexistent_needs_visit": "silent success (API 200)",
    "nonexistent_confirmed_duplicate":
        "crash TypeError: 'NoneType' object is not subscriptable",
    "empty_actor": "ACCEPTED, decided_by=''",
    "needs_visit_to_duplicate": "accepted, merged (legal control)",
}


def fresh():
    store = Store(tempfile.mktemp(suffix=".db"))
    o1, o2 = store.create_org("A"), store.create_org("B")
    a = store.add_beneficiary(o1, "a1", "محمد أحمد علي الحداد", 1990)
    b = store.add_beneficiary(o2, "b1", "محمد أحمد علي الحداد", 1990)
    store.find_candidates()
    rid = store.review_queue()[0]["id"]
    return store, rid, a, b, o1, o2


def snapshot(store, rid):
    row = store.db.execute(
        "SELECT status,decided_by FROM review_queue WHERE id=?",
        (rid,)).fetchone()
    clusters = [r["cluster_id"] for r in store.beneficiaries()]
    return (tuple(row) if row else None, clusters)


def attempt(store, rid, decision, actor="reviewer2"):
    before = snapshot(store, rid)
    try:
        store.decide_review(rid, decision, actor)
        return {"result": "ACCEPTED", "state_unchanged":
                snapshot(store, rid) == before}
    except ValueError as exc:
        return {"result": f"refused: {exc}",
                "state_unchanged": snapshot(store, rid) == before}
    except Exception as exc:  # noqa: BLE001 - a crash is a failed bar
        return {"result": f"CRASH {type(exc).__name__}: {exc}",
                "state_unchanged": snapshot(store, rid) == before}


def main() -> None:
    illegal = {}
    # final -> anything (both directions, repeat, needs_visit)
    for first in ("confirmed_distinct", "confirmed_duplicate"):
        for second in ("confirmed_duplicate", "confirmed_distinct",
                       "needs_visit"):
            store, rid, *_ = fresh()
            store.decide_review(rid, first, "reviewer1")
            illegal[f"{first}->{second}"] = attempt(store, rid, second)
    # withdrawn -> any
    for decision in ("confirmed_duplicate", "confirmed_distinct",
                     "needs_visit"):
        store, rid, *_ = fresh()
        store.db.execute("UPDATE review_queue SET status='withdrawn'"
                         " WHERE id=?", (rid,))
        store.db.commit()
        illegal[f"withdrawn->{decision}"] = attempt(store, rid, decision)
    # nonexistent id, empty/whitespace actor, unknown decision
    store, rid, *_ = fresh()
    for decision in ("confirmed_duplicate", "confirmed_distinct",
                     "needs_visit"):
        illegal[f"nonexistent->{decision}"] = attempt(store, 99999, decision)
    illegal["pending->duplicate empty actor"] = attempt(
        store, rid, "confirmed_duplicate", actor="")
    illegal["pending->duplicate whitespace actor"] = attempt(
        store, rid, "confirmed_duplicate", actor="   ")
    illegal["pending->unknown decision"] = attempt(store, rid, "merge_them")

    # legal controls
    controls = {}
    store, rid, a, b, o1, o2 = fresh()
    store.decide_review(rid, "confirmed_duplicate", "r1")
    controls["pending->duplicate merges"] = \
        [r["cluster_id"] for r in store.beneficiaries()]
    store, rid, *_ = fresh()
    store.decide_review(rid, "confirmed_distinct", "r1")
    controls["pending->distinct clusters"] = \
        [r["cluster_id"] for r in store.beneficiaries()]
    store, rid, *_ = fresh()
    store.decide_review(rid, "needs_visit", "r1")
    store.decide_review(rid, "needs_visit", "r2")
    store.decide_review(rid, "confirmed_duplicate", "r3")
    controls["pending->needs_visit->needs_visit->duplicate clusters"] = \
        [r["cluster_id"] for r in store.beneficiaries()]
    store, rid, *_ = fresh()
    store.decide_review(rid, "needs_visit", "r1")
    store.decide_review(rid, "confirmed_distinct", "r2")
    controls["needs_visit->distinct clusters"] = \
        [r["cluster_id"] for r in store.beneficiaries()]

    # overlap-warning consistency after refused flips
    store, rid, a, b, o1, o2 = fresh()
    store.decide_review(rid, "confirmed_distinct", "r1")
    attempt(store, rid, "confirmed_duplicate")
    store.record_distribution(a, o1, "food", 10, "YER", "2026-12")
    warn_distinct = store.record_distribution(
        b, o2, "food", 10, "YER", "2026-12")["overlap_warning"]
    store, rid, a, b, o1, o2 = fresh()
    store.decide_review(rid, "confirmed_duplicate", "r1")
    attempt(store, rid, "confirmed_distinct")
    store.record_distribution(a, o1, "food", 10, "YER", "2026-12")
    warn_duplicate = store.record_distribution(
        b, o2, "food", 10, "YER", "2026-12")["overlap_warning"]

    # concurrency: 10 reviewers race final decisions on one pair
    store, rid, *_ = fresh()
    outcomes = []

    def race(n):
        try:
            store.decide_review(
                rid, "confirmed_duplicate" if n % 2
                else "confirmed_distinct", f"racer{n}")
            outcomes.append("accepted")
        except ValueError:
            outcomes.append("refused")

    threads = [threading.Thread(target=race, args=(n,)) for n in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    audit_rows = store.db.execute(
        "SELECT COUNT(*) FROM audit WHERE action='review_decision'"
    ).fetchone()[0]

    refused = sum(1 for v in illegal.values()
                  if v["result"].startswith("refused"))
    unchanged = sum(1 for v in illegal.values() if v["state_unchanged"])
    bars = {
        "illegal_grid_refused_by_name": f"{refused}/{len(illegal)}",
        "state_unchanged_after_refusal": f"{unchanged}/{len(illegal)}",
        "legal_controls_ok": (
            controls["pending->duplicate merges"] == [1, 1]
            and controls["pending->distinct clusters"] == [None, None]
            and controls["pending->needs_visit->needs_visit->duplicate "
                         "clusters"] == [1, 1]
            and controls["needs_visit->distinct clusters"] == [None, None]),
        "overlap_consistency": (
            warn_distinct == [] and len(warn_duplicate) == 1),
        "concurrent_race": {
            "accepted": outcomes.count("accepted"),
            "refused": outcomes.count("refused"),
            "audit_decision_rows": audit_rows},
    }
    passed = (refused == len(illegal) and unchanged == len(illegal)
              and bars["legal_controls_ok"] and bars["overlap_consistency"]
              and outcomes.count("accepted") == 1
              and outcomes.count("refused") == 9 and audit_rows == 1)
    result = {
        "fixture": "hand-built identical-name pair on two orgs, disclosed; "
                   "not field data",
        "legacy_0_6_0_measured_live": LEGACY_0_6_0,
        "illegal_grid_current": illegal,
        "legal_controls_current": controls,
        "overlap_warning_after_refused_distinct_to_duplicate": warn_distinct,
        "overlap_warning_after_refused_duplicate_to_distinct":
            warn_duplicate,
        "pre_registered_bars": bars,
        "passed": passed,
        "headline_linkage_metrics": "unchanged (declared, not re-run)",
    }
    out = (Path(__file__).resolve().parents[1] / "docs"
           / "review-finality.json")
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print("PASS" if passed else "FAIL")
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
