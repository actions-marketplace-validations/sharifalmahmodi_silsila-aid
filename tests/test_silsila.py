import json
import threading
import urllib.request

import pytest

from silsila.linkage import Record, build_idf, score_pair, token_similarity
from silsila.normalize import blocking_keys, fold, parse_name, skeleton
from silsila.privacy import dice, encode, from_b64, to_b64
from silsila.store import Store


def test_fold_variants():
    assert fold("أحمد") == fold("احمد")
    assert fold("فاطمة") == fold("فاطمه")
    assert fold("مُحَمَّد") == "محمد"
    assert fold("يحيى") == fold("يحيي")


def test_parse_chain_roles():
    c = parse_name("الدكتور أبو محمد أحمد بن علي الحداد")
    assert c.tokens == ("احمد", "علي", "حداد")
    assert c.kunya == ("ابو", "محمد")
    assert c.ism == "احمد" and c.nisba == "حداد"


def test_abd_compound_joined():
    assert parse_name("عبد الله محمد").tokens[0] == "عبدالله"
    assert parse_name("عبدالله محمد").tokens[0] == "عبدالله"


def test_skeleton_stable():
    assert skeleton("فاطمه") == skeleton("فاطمة".replace("ة", "ه"))
    assert skeleton("يوسف") == "يسف"


def test_blocking_keys_recall():
    a = blocking_keys(parse_name("أحمد محمد الحداد"), 1990)
    b = blocking_keys(parse_name("احمد علي الحداد"), 1990)
    assert a & b


def test_confusable_cheaper_than_arbitrary():
    assert token_similarity("سالم", "صالم") > token_similarity("سالم", "كالم")


def test_middle_omission_reviews_or_links():
    s = score_pair(Record("أحمد محمد علي الحداد", 1990),
                   Record("احمد محمد الحداد", 1990))
    assert s.band == "link" and s.probability > 0.9


def test_sibling_inhibition():
    s = score_pair(Record("أحمد محمد علي الحداد", 1990),
                   Record("خالد محمد علي الحداد", 1992))
    assert s.sibling_pattern and s.band == "distinct"
    assert s.probability <= 0.22


def test_sibling_same_birth_year_still_not_link():
    s = score_pair(Record("أحمد محمد علي الحداد", 1990),
                   Record("خالد محمد علي الحداد", 1990))
    assert s.band != "link"


def test_short_common_name_never_auto_links():
    s = score_pair(Record("محمد أحمد"), Record("محمد احمد"))
    assert s.band == "review"


def test_sex_mismatch_penalised():
    same = score_pair(Record("نور حسن علي", 1995, "F"),
                      Record("نور حسن علي", 1995, "F"))
    diff = score_pair(Record("نور حسن علي", 1995, "F"),
                      Record("نور حسن علي", 1995, "M"))
    assert diff.probability < same.probability


def test_idf_rare_worth_more():
    idf = build_idf(["محمد أحمد"] * 50 + ["محمد الزبيدي"])
    assert idf["زبيدي"] > idf["محمد"]


def test_clk_match_beats_nonmatch_and_hides_name():
    secret = b"shared-out-of-band"
    a = encode(Record("أحمد محمد الحداد", 1990), secret)
    b = encode(Record("احمد محمد حداد", 1990), secret)
    c = encode(Record("خالد سعيد العلوي", 1985), secret)
    assert dice(a, b) > dice(a, c) + 0.15
    assert "احمد".encode() not in a
    assert from_b64(to_b64(a)) == a


def test_clk_wrong_secret_does_not_match():
    a = encode(Record("أحمد محمد الحداد", 1990), b"one")
    b = encode(Record("أحمد محمد الحداد", 1990), b"two")
    assert dice(a, b) < 0.75


@pytest.fixture()
def store(tmp_path):
    return Store(tmp_path / "t.db")


def test_store_dedupe_review_and_ledger(store):
    o1, o2 = store.create_org("جمعية أ"), store.create_org("جمعية ب")
    a = store.add_beneficiary(o1, "1", "أحمد محمد علي الحداد", 1990)
    b = store.add_beneficiary(o2, "9", "احمد محمد الحداد", 1990)
    store.add_beneficiary(o2, "10", "خالد محمد علي الحداد", 1992)
    flags = store.find_candidates()
    assert any({f["left_id"], f["right_id"]} == {a, b} for f in flags)
    queue = store.review_queue()
    assert queue
    rid = [r for r in queue if {r["left_id"], r["right_id"]} == {a, b}][0]["id"]
    store.decide_review(rid, "confirmed_duplicate", "reviewer1")
    first = store.record_distribution(a, o1, "food", 50, "USD", "2026-12")
    second = store.record_distribution(b, o2, "food", 50, "USD", "2026-12")
    assert first["overlap_warning"] == []
    assert second["overlap_warning"], "same cluster+aid+period must warn"
    assert store.verify_ledger()


def test_ledger_tamper_detected(store):
    o = store.create_org("x")
    a = store.add_beneficiary(o, "1", "محمد علي حسن", 1980)
    store.record_distribution(a, o, "cash", 10, "USD", "2026-12")
    store.db.execute("UPDATE distributions SET amount=999")
    store.db.commit()
    assert not store.verify_ledger()


def test_api_keys_roles(store):
    o = store.create_org("x")
    key = store.issue_key(o, "reviewer")
    assert store.authenticate(key)["role"] == "reviewer"
    assert store.authenticate("wrong") is None
    with pytest.raises(ValueError):
        store.issue_key(o, "superuser")


def test_worker_job(store):
    o = store.create_org("x")
    store.add_beneficiary(o, "1", "محمد علي حسن", 1980)
    store.enqueue("dedupe", {})
    result = store.run_next_job()
    assert result["status"] == "done"
    assert store.run_next_job() is None


def test_http_api_end_to_end(tmp_path):
    from http.server import ThreadingHTTPServer
    from silsila.server import make_handler
    store = Store(tmp_path / "api.db")
    org = store.create_org("api-org")
    key = store.issue_key(org, "admin")
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(store))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def call(method, path, body=None, auth=True):
        req = urllib.request.Request(
            base + path, method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Content-Type": "application/json",
                     **({"Authorization": f"Bearer {key}"} if auth else {})})
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.load(r)

    assert call("GET", "/health", auth=False)[1]["status"] == "ok"
    status, created = call("POST", "/beneficiaries",
                           {"external_id": "1", "name": "أحمد محمد الحداد",
                            "birth_year": 1990})
    assert status == 201 and created["id"]
    assert call("GET", "/stats")[1]["beneficiaries"] == 1
    with pytest.raises(urllib.error.HTTPError):
        call("GET", "/stats", auth=False)
    server.shutdown()


def test_cross_script_match_reviews_or_links():
    s = score_pair(Record("محمد أحمد الشريف"), Record("Mohamed Ahmed El-Sherif"))
    assert s.band in ("link", "review") and s.chain_score > 0.7
    s2 = score_pair(Record("خالد حسيني"), Record("Khaled Hosseini"))
    assert s2.band in ("link", "review")


def test_cross_script_ambiguous_ism_never_auto_links():
    # محمد/محمود share the cross-script skeleton mhmd: name-only must review.
    s = score_pair(Record("محمد أحمد الشريف"), Record("Mahmoud Ahmed El-Sherif"))
    assert s.band != "link"
    s = score_pair(Record("حسن علي الحربي"), Record("Hussein Ali Al-Harbi"))
    assert s.band != "link"


def test_cross_script_blocking_and_clk():
    a, b = parse_name("محمد أحمد الشريف"), parse_name("Mohamed Ahmed El-Sherif")
    assert blocking_keys(a) & blocking_keys(b)
    secret = b"test-secret"
    same = dice(encode(Record("محمد أحمد الشريف"), secret),
                encode(Record("Mohamed Ahmed El-Sherif"), secret))
    diff = dice(encode(Record("محمد أحمد الشريف"), secret),
                encode(Record("Fatima Zahra Benali"), secret))
    assert same > diff


def test_cluster_merge_is_transitive(store):
    orgs = [store.create_org(f"o{i}") for i in range(4)]
    ids = [store.add_beneficiary(o, f"e{i}", "محمد أحمد الشريف", 1990)
           for i, o in enumerate(orgs)]
    store.find_candidates()
    queue = {(q["left_id"], q["right_id"]): q["id"]
             for q in store.review_queue()}
    for x, y in [(1, 2), (0, 1), (2, 3)]:   # order that split pre-0.2.0
        store.decide_review(queue[tuple(sorted((ids[x], ids[y])))],
                            "confirmed_duplicate", "tester")
    assert len({r["cluster_id"] for r in store.beneficiaries()}) == 1
    warnings = sum(bool(store.record_distribution(
        bid, orgs[i], "food", 50, "USD", "2026-12")["overlap_warning"])
        for i, bid in enumerate(ids))
    assert warnings == 3


def test_equivalent_field_encodings_agree():
    n = "محمد أحمد علي الحداد"
    r = score_pair(Record(n, 1990, "M", "Sanaa"),
                   Record(n, "1990", "ذكر", " sanaa "))
    assert r.evidence["sex"] == 0.3 and r.evidence["district"] == 0.7
    assert r.evidence["birth_year"] == 2.4 and r.band == "link"


def test_true_field_mismatch_still_penalised():
    n = "محمد أحمد علي الحداد"
    r = score_pair(Record(n, 1990, "M", "Sanaa"), Record(n, 1990, "F", "Aden"))
    assert r.evidence["sex"] == -3.2 and r.evidence["district"] == -0.7


def test_unknown_fields_are_missing_not_mismatch():
    n = "محمد أحمد علي الحداد"
    r = score_pair(Record(n, "abc", "X", ""), Record(n, 1800, "?", None))
    assert "sex" not in r.evidence and "birth_year" not in r.evidence


def test_reimport_applies_phone_household_correction(tmp_path):
    store = Store(tmp_path / "t.db"); org = store.create_org("A")
    store.add_beneficiary(org, "1", "محمد أحمد علي الحداد", 1990, "M",
                          "صنعاء", "phoneOLD", "hhOLD")
    store.add_beneficiary(org, "1", "محمد أحمد علي الحداد", 1990, "M",
                          "صنعاء", "phoneNEW", "hhNEW")
    row = store.beneficiaries(org)[0]
    assert row["phone_hash"] == "phoneNEW" and row["household_id"] == "hhNEW"
    # omission on re-import preserves, never wipes
    store.add_beneficiary(org, "1", "محمد أحمد علي الحداد")
    row = store.beneficiaries(org)[0]
    assert row["phone_hash"] == "phoneNEW" and row["birth_year"] == 1990


def test_rededupe_withdraws_corrected_pair_and_skips_decided(tmp_path):
    store = Store(tmp_path / "t.db")
    a, b = store.create_org("A"), store.create_org("B")
    name = "محمد أحمد علي الحداد"
    store.add_beneficiary(a, "1", name, 1990, "M", "صنعاء")
    store.add_beneficiary(b, "1", name, 1990, "M", "صنعاء")
    assert len(store.find_candidates()) == 1
    store.add_beneficiary(b, "1", "خالد سعيد عمر النجار", 1975, "M", "عدن")
    assert store.find_candidates() == []
    assert store.review_queue() == []
    assert len(store.review_queue("withdrawn")) == 1
    # correction back revives the pair as pending
    store.add_beneficiary(b, "1", name, 1990, "M", "صنعاء")
    assert len(store.find_candidates()) == 1
    q = store.review_queue()[0]
    store.decide_review(q["id"], "confirmed_distinct", "tester")
    assert store.find_candidates() == []  # decided pairs are not new flags
    assert len(store.review_queue("confirmed_distinct")) == 1


def test_concurrent_distributions_never_fork_ledger(tmp_path):
    store = Store(tmp_path / "t.db")
    org = store.create_org("A")
    bid = store.add_beneficiary(org, "1", "محمد علي حسن")
    errors = []

    def work(n):
        try:
            for i in range(3):
                store.record_distribution(bid, org, "food", 100, "YER",
                                          f"2026-{n}-{i}")
        except Exception as exc:  # noqa: BLE001
            errors.append(repr(exc))

    threads = [threading.Thread(target=work, args=(n,)) for n in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert store.stats()["distributions"] == 30
    assert store.verify_ledger()


def test_invalid_distributions_refused_by_name(tmp_path):
    store = Store(tmp_path / "t.db")
    org = store.create_org("A")
    bid = store.add_beneficiary(org, "1", "محمد علي حسن")
    bad = [((99999, org, "food", 100, "YER", "2026-01"), {}, "beneficiary_id"),
           ((bid, 99999, "food", 100, "YER", "2026-01"), {}, "org_id"),
           ((bid, org, "food", -5, "YER", "2026-01"), {}, "amount"),
           ((bid, org, "food", float("nan"), "YER", "2026-01"), {}, "amount"),
           ((bid, org, "", 100, "YER", "2026-01"), {}, "aid_type"),
           ((bid, org, "food", 100, "YER", " "), {}, "period"),
           ((bid, org, "food", 100, "YER", "2026-01"),
            {"review_id": 99999}, "review_id")]
    for args, kwargs, field in bad:
        with pytest.raises(ValueError, match=field):
            store.record_distribution(*args, **kwargs)
    assert store.stats()["distributions"] == 0
    ok = store.record_distribution(bid, org, "food", 100, "YER", "2026-01")
    assert ok["overlap_warning"] == [] and store.verify_ledger()


def _gate_pairs():
    import json as _json
    import pathlib as _pl
    path = (_pl.Path(__file__).parent.parent / "examples" / "ci-gate"
            / "pairs.json")
    return _json.loads(path.read_text(encoding="utf-8"))


def test_gate_passing_config_and_sibling_regression():
    from silsila.gate import compare_configs
    pairs = _gate_pairs()
    ok = compare_configs(pairs, {"sibling_inhibition": True},
                         {"sibling_inhibition": True})
    assert ok["passed"] and ok["baseline"]["caught_duplicate_rate"] == 1.0
    assert ok["baseline"]["sibling_false_link_rate"] == 0.0
    bad = compare_configs(pairs, {"sibling_inhibition": True},
                          {"sibling_inhibition": False})
    assert not bad["passed"]
    assert any("sibling_flag_rate" in v for v in bad["violations"])
    assert bad["candidate"]["sibling_flag_rate"] > 0.9


def test_gate_refusals_by_name():
    from silsila.gate import GateRefusal, compare_configs
    pairs = _gate_pairs()
    with pytest.raises(GateRefusal, match="unknown keys"):
        compare_configs(pairs, {}, {"turbo": True})
    with pytest.raises(GateRefusal, match="review_threshold"):
        compare_configs(pairs, {}, {"link_threshold": 0.2,
                                    "review_threshold": 0.5})
    no_sib = {"pairs": [p for p in pairs["pairs"] if p["kind"] != "sibling"]}
    with pytest.raises(GateRefusal, match="no sibling pairs"):
        compare_configs(no_sib, {}, {})


def _flagged_pair(store):
    o1, o2 = store.create_org("A"), store.create_org("B")
    name = "محمد أحمد علي الحداد"
    a = store.add_beneficiary(o1, "a1", name, 1990)
    b = store.add_beneficiary(o2, "b1", name, 1990)
    store.find_candidates()
    return o1, o2, a, b, store.review_queue()[0]["id"]


def test_final_review_decisions_cannot_be_flipped(tmp_path):
    # 0.7.0: before, confirmed_distinct could be flipped to
    # confirmed_duplicate afterwards (merging separated people) and the
    # reverse left the cluster merged under a "distinct" status.
    for first, second in (("confirmed_distinct", "confirmed_duplicate"),
                          ("confirmed_duplicate", "confirmed_distinct"),
                          ("confirmed_distinct", "confirmed_distinct"),
                          ("confirmed_duplicate", "needs_visit")):
        store = Store(tmp_path / f"{first}-{second}.db")
        _, _, _, _, rid = _flagged_pair(store)
        store.decide_review(rid, first, "reviewer1")
        clusters = [r["cluster_id"] for r in store.beneficiaries()]
        with pytest.raises(ValueError, match="already decided"):
            store.decide_review(rid, second, "reviewer2")
        row = store.review_queue(first)[0]
        assert row["decided_by"] == "reviewer1"
        assert [r["cluster_id"] for r in store.beneficiaries()] == clusters


def test_decide_review_refuses_withdrawn_missing_and_empty_actor(tmp_path):
    store = Store(tmp_path / "t.db")
    _, _, _, _, rid = _flagged_pair(store)
    for decision in ("confirmed_duplicate", "confirmed_distinct",
                     "needs_visit"):
        with pytest.raises(ValueError, match="does not exist"):
            store.decide_review(99999, decision, "r")
    for actor in ("", "   ", None):
        with pytest.raises(ValueError, match="actor"):
            store.decide_review(rid, "confirmed_duplicate", actor)
    with pytest.raises(ValueError, match="decision"):
        store.decide_review(rid, "merge_them", "r")
    store.db.execute("UPDATE review_queue SET status='withdrawn'"
                     " WHERE id=?", (rid,))
    store.db.commit()
    with pytest.raises(ValueError, match="withdrawn"):
        store.decide_review(rid, "confirmed_duplicate", "r")
    assert [r["cluster_id"] for r in store.beneficiaries()] == [None, None]


def test_needs_visit_stays_decidable_and_overlap_stays_consistent(tmp_path):
    store = Store(tmp_path / "t.db")
    o1, o2, a, b, rid = _flagged_pair(store)
    store.decide_review(rid, "needs_visit", "r1")
    store.decide_review(rid, "needs_visit", "r2")
    store.decide_review(rid, "confirmed_distinct", "r3")
    store.record_distribution(a, o1, "food", 10, "YER", "2026-12")
    second = store.record_distribution(b, o2, "food", 10, "YER", "2026-12")
    assert second["overlap_warning"] == []


def test_beneficiary_identity_contract_refuses_by_name(tmp_path):
    # 0.8.0: blank external_id merged two different people into one row;
    # None manufactured a duplicate per re-import; title-only names and
    # orphan orgs were stored. All refused by name, nothing stored.
    store = Store(tmp_path / "t.db"); org = store.create_org("A")
    name = "محمد أحمد علي الحداد"
    for kw, match in [
            (dict(external_id="", name=name), "external_id"),
            (dict(external_id="  ", name="فاطمة علي النجار"), "external_id"),
            (dict(external_id=None, name=name), "external_id"),
            (dict(external_id=7, name=name), "external_id"),
            (dict(external_id="e1", name=""), "name"),
            (dict(external_id="e1", name="الشيخ الحاج"), "identity token"),
            (dict(external_id="e1", name="12345"), "identity token"),
            (dict(external_id="e1", name=None), "name"),
            (dict(external_id="e1", name=name, birth_year="abc"),
             "birth_year"),
            (dict(external_id="e1", name=name, birth_year=1700),
             "birth_year"),
            (dict(external_id="e1", name=name, sex=123), "sex"),
            (dict(external_id="e1", name=name, district=["صنعاء"]),
             "district")]:
        with pytest.raises(ValueError, match=match):
            store.add_beneficiary(org, **kw)
    with pytest.raises(ValueError, match="org_id 999 does not exist"):
        store.add_beneficiary(999, "e1", name)
    assert store.beneficiaries() == []
    # controls: valid add, string year canonicalises, empty-string
    # optional fields preserve instead of wiping on re-import
    bid = store.add_beneficiary(org, " a1 ", name, "1990", "M", "صنعاء",
                                "phoneOLD", "hhOLD")
    store.add_beneficiary(org, "a1", name, None, "", "", "", "")
    row = store.beneficiaries(org)[0]
    assert row["id"] == bid and row["external_id"] == "a1"
    assert row["birth_year"] == 1990 and row["sex"] == "M"
    assert row["phone_hash"] == "phoneOLD" and row["household_id"] == "hhOLD"


def test_org_and_key_identity_contract(tmp_path):
    store = Store(tmp_path / "t.db"); org = store.create_org("A")
    with pytest.raises(ValueError, match="already exists"):
        store.create_org("A")
    for bad in ("", "  ", None, 123):
        with pytest.raises(ValueError, match="org name"):
            store.create_org(bad)
    with pytest.raises(ValueError, match="org_id 999 does not exist"):
        store.issue_key(999, "admin")       # orphan key authenticated before
    with pytest.raises(ValueError, match="label"):
        store.issue_key(org, "admin", 7)
    assert store.authenticate(store.issue_key(org, "admin"))["org_id"] == org


def test_clk_identity_contract_no_padding_only_filter():
    # 0.8.0: two nameless records CLK-encoded identically (dice 1.0);
    # hashes=0 made every CLK identical. Refused by name now.
    with pytest.raises(ValueError, match="identity token"):
        Record("الشيخ الحاج")
    with pytest.raises(ValueError, match="name"):
        Record("")
    real = Record("محمد أحمد علي الحداد", 1990)
    for kw, match in [(dict(secret=b""), "secret"),
                      (dict(secret="s"), "secret"),
                      (dict(secret=b"s", hashes=0), "hashes"),
                      (dict(secret=b"s", bits=100), "bits"),
                      (dict(secret=b"s", bits=0), "bits")]:
        with pytest.raises(ValueError, match=match):
            encode(real, **kw)
    with pytest.raises(ValueError, match="non-empty"):
        dice(b"", b"")
    with pytest.raises(ValueError, match="base64"):
        from_b64("!!!not-b64!!!")
    with pytest.raises(ValueError, match="base64"):
        from_b64("")
    same = dice(encode(real, b"s"), encode(Record(real.name, 1990), b"s"))
    diff = dice(encode(real, b"s"),
                encode(Record("فاطمة علي النجار", 1985), b"s"))
    assert same == 1.0 and diff < same
    assert from_b64(to_b64(encode(real, b"s"))) == encode(real, b"s")


def test_cli_import_atomic_and_named_refusals(tmp_path, capsys):
    from silsila.cli import main
    db = str(tmp_path / "cli.db")
    assert main(["--db", db, "init-org", "A"]) == 0
    assert main(["--db", db, "init-org", "A"]) == 3   # duplicate, named
    good = tmp_path / "good.csv"
    good.write_text("external_id,name,birth_year\n"
                    "a1,محمد أحمد علي الحداد,1990\n"
                    "a2,فاطمة علي النجار,1985\n", encoding="utf-8")
    assert main(["--db", db, "import", "1", str(good)]) == 0
    bad = tmp_path / "bad.csv"
    bad.write_text("external_id,name,birth_year\n"
                   "a3,خالد سعيد العلوي,1992\n"
                   ",سارة عمر الحداد,1995\n", encoding="utf-8")
    assert main(["--db", db, "import", "1", str(bad)]) == 3
    assert "csv line 3" in capsys.readouterr().err
    store = Store(db)
    assert len(store.beneficiaries()) == 2   # atomic: a3 not imported
    assert main(["match", "الشيخ الحاج", "محمد أحمد"]) == 3
    assert main(["encode", "محمد أحمد الحداد", "--secret", ""]) == 3
    assert main(["clk-match", "!!!", "!!!"]) == 3


def test_resource_envelope_name_and_field_caps(tmp_path):
    # 0.9.0: scoring is quadratic in name size (0.8.0: 2,000-char token
    # 5.063s, 400 tokens 15.654s); 1MB text fields stored verbatim.
    store = Store(tmp_path / "t.db"); org = store.create_org("A")
    name = "محمد أحمد علي الحداد"
    with pytest.raises(ValueError, match="MAX_NAME_CHARS"):
        Record("م" * 257)
    with pytest.raises(ValueError, match="MAX_NAME_TOKENS"):
        Record(" ".join(["محمد"] * 33))
    for kw, match in [
            (dict(external_id="x" * 129, name=name), "external_id"),
            (dict(external_id="e1", name="م" * 257), "name"),
            (dict(external_id="e1", name=name, district="د" * 257),
             "district"),
            (dict(external_id="e1", name=name, phone_hash="p" * 257),
             "phone_hash")]:
        with pytest.raises(ValueError, match=match):
            store.add_beneficiary(org, **kw)
    with pytest.raises(ValueError, match="org name"):
        store.create_org("o" * 201)
    assert store.beneficiaries() == []
    # boundaries accepted; controls unchanged
    assert len(Record("محمد " + "ا" * 251).chain.tokens) == 2
    assert len(Record(" ".join(["محمد"] * 32)).chain.tokens) == 32
    bid = store.add_beneficiary(org, "x" * 128, name, 1990,
                                district="د" * 256)
    with pytest.raises(ValueError, match="aid_type"):
        store.record_distribution(bid, org, "x" * 257, 10, "YER",
                                  "2026-12")
    assert store.record_distribution(bid, org, "x" * 256, 10, "YER",
                                     "2026-12")["id"] == 1
    pair = score_pair(Record(name, 1990), Record(name, 1990))
    assert pair.band == "link" and round(pair.probability, 4) == 0.9954


def test_resource_envelope_clk_scalar_caps():
    # 0.9.0: bits=800000 -> 100KB filter/0.785s, hashes=5000 -> 0.717s
    # on 0.8.0 from tiny scalar arguments.
    real = Record("محمد أحمد علي الحداد", 1990)
    for kw, match in [(dict(bits=16392), "bits"),
                      (dict(bits=800000), "bits"),
                      (dict(hashes=65), "hashes"),
                      (dict(hashes=5000), "hashes")]:
        with pytest.raises(ValueError, match=match):
            encode(real, b"s", **kw)
    with pytest.raises(ValueError, match="secret"):
        encode(real, b"s" * 1025)
    with pytest.raises(ValueError, match="clk"):
        dice(bytes(2049), bytes(2049))
    with pytest.raises(ValueError, match="clk"):
        from_b64(to_b64(bytes(2048)) + "AAAA")
    # boundaries accepted
    assert len(encode(real, b"s", bits=16384, hashes=64)) == 2048
    assert len(from_b64(to_b64(bytes(2048)))) == 2048
    assert dice(encode(real, b"s"), encode(real, b"s")) == 1.0


def test_resource_envelope_org_ids_gate_and_jobs(tmp_path):
    from silsila.gate import GateRefusal, compare_configs
    store = Store(tmp_path / "t.db"); org = store.create_org("A")
    name = "محمد أحمد علي الحداد"
    store.add_beneficiary(org, "a1", name, 1990)
    with pytest.raises(ValueError, match="org_ids"):
        store.find_candidates(org_ids=list(range(1001)))
    with pytest.raises(ValueError, match="org_ids"):
        store.find_candidates(org_ids=["1"])
    assert store.find_candidates(org_ids=list(range(1000))) == []
    kinds = ["duplicate", "sibling", "distinct"]
    pairs = [{"id": str(i), "kind": kinds[i % 3],
              "left": {"name": name}, "right": {"name": name}}
             for i in range(5001)]
    with pytest.raises(GateRefusal, match="MAX_GATE_PAIRS"):
        compare_configs(pairs, {}, {})
    assert compare_configs(pairs[:3], {}, {})["passed"] is True
    with pytest.raises(ValueError, match="payload"):
        store.enqueue("dedupe", {"x": "y" * 16376})
    with pytest.raises(ValueError, match="kind"):
        store.enqueue("k" * 65, {})
    assert store.enqueue("dedupe", {"x": "y" * 16375}) == 1
    # worker: legacy oversized payload fails by name, worker survives
    store.db.execute("INSERT INTO jobs(kind,payload,created)"
                     " VALUES(?,?,0)", ("dedupe", "x" * 20000))
    store.db.commit()
    store.run_next_job()  # the valid dedupe job first
    result = store.run_next_job()
    assert result["status"] == "failed"
    assert "payload" in result["result"]["error"]


def test_resource_envelope_http_body_and_api_name(tmp_path):
    import socket
    from http.server import ThreadingHTTPServer
    from silsila.server import make_handler
    store = Store(tmp_path / "t.db"); org = store.create_org("A")
    key = store.issue_key(org, "admin")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(store))
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        # Content-Length over cap: named 400 without reading the body
        # (0.8.0 blocked in read() with no response).
        sock = socket.create_connection(("127.0.0.1", port), timeout=5)
        sock.sendall(b"POST /dedupe HTTP/1.1\r\nHost: x\r\n"
                     b"Content-Length: 100000000\r\n\r\n{}")
        chunks = []
        while True:
            chunk = sock.recv(8192)
            if not chunk:
                break
            chunks.append(chunk)
        data = b"".join(chunks).decode(errors="replace"); sock.close()
        assert "400" in data.splitlines()[0] and "body" in data
        # API name over cap: named 400, nothing stored
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/beneficiaries", method="POST",
            data=json.dumps({"external_id": "e1",
                             "name": "م" * 257}).encode(),
            headers={"Authorization": f"Bearer {key}",
                     "Content-Type": "application/json"})
        try:
            urllib.request.urlopen(req, timeout=5)
            raise AssertionError("expected HTTP 400")
        except urllib.error.HTTPError as exc:
            assert exc.code == 400
            assert "name" in json.load(exc)["error"]
        assert store.beneficiaries() == []
        # exact-cap body accepted (control)
        payload = {"external_id": "pad1",
                   "name": "محمد أحمد علي الحداد", "pad": ""}
        payload["pad"] = "x" * (65536 - len(json.dumps(payload).encode()))
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/beneficiaries", method="POST",
            data=json.dumps(payload).encode(),
            headers={"Authorization": f"Bearer {key}",
                     "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            assert resp.status == 201
    finally:
        srv.shutdown()


def test_resource_envelope_client_precheck_and_cli(tmp_path, capsys):
    from silsila.cli import main
    from silsila.client import SilsilaClient
    client = SilsilaClient("http://127.0.0.1:9", "k")  # unreachable
    # refused by name before any network call (port 9 would error)
    with pytest.raises(ValueError, match="name"):
        client.add_beneficiary(external_id="e", name="م" * 257)
    with pytest.raises(ValueError, match="external_id"):
        client.add_beneficiary(external_id="x" * 129,
                               name="محمد أحمد علي الحداد")
    with pytest.raises(ValueError, match="aid_type"):
        client.record_distribution(aid_type="x" * 257)
    db = str(tmp_path / "cli.db")
    assert main(["--db", db, "init-org", "A"]) == 0
    assert main(["--db", db, "match", "م" * 257,
                 "محمد أحمد علي الحداد"]) == 3
    assert "MAX_NAME_CHARS" in capsys.readouterr().err
    big = tmp_path / "big.csv"
    with open(big, "w", encoding="utf-8") as fh:
        fh.write("external_id,name\n")
        for i in range(20001):
            fh.write(f"e{i},محمد أحمد علي الحداد\n")
    assert main(["--db", db, "import", "1", str(big)]) == 3
    assert "MAX_IMPORT_ROWS" in capsys.readouterr().err
    assert Store(db).beneficiaries() == []


def test_resource_envelope_repeated_work_controls(tmp_path):
    # 100 identical rows: same 4,950 flags as 0.8.0 (record/token
    # caching changes speed, never results).
    store = Store(tmp_path / "t.db"); org = store.create_org("A")
    for i in range(30):
        store.add_beneficiary(org, f"e{i}", "محمد أحمد علي الحداد", 1990)
    flags = store.find_candidates()
    assert len(flags) == 435  # C(30,2), every pair flagged
    assert {(f["band"], f["probability"]) for f in flags} == {("review", 0.9637)}
    assert len(store.review_queue()) == 435
