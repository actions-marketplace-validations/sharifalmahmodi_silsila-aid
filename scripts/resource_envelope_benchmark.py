"""Resource-envelope benchmark (0.9.0).

Gap (measured live on unmodified 0.8.0, 2026-12-30): several doors let a
tiny argument or header cause unbounded allocation/CPU, or stored
unbounded text that every later list/review response then carries:
- CLK encode: bits=800000 (one small int) -> 100,000-byte filter and a
  400,000-iteration padding loop, 0.785s; hashes=5000 -> 0.717s of HMAC
  for a 128-byte filter. Nothing bounded either scalar.
- Name scoring is quadratic in token length and chain length:
  score_pair with one differing 2,000-char token took 5.063s; 400
  distinct tokens took 15.654s. Record accepted any name length, via
  SDK, API /beneficiaries + /privacy/encode, CLI match/import and gate
  pairs alike.
- HTTP body: Content-Length: 100000000 with a 2-byte body left the
  handler blocked in rfile.read() with no response after 2.0s (no cap,
  no timeout); a body actually sent was read into memory unbounded
  before auth.
- find_candidates(org_ids=<200,000-item list>) over 2,000 rows took
  3.801s: membership was a linear list scan per row. Repeated work:
  100 identical rows -> 4,950 candidate pairs, 3.492s, re-parsing both
  names and re-scoring identical token pairs for every pair.
- Unbounded stored text: external_id and district of 1,000,000 chars
  stored verbatim; aid_type of 1,000,000 chars appended to the ledger;
  a 5,000,000-char job payload enqueued. dice() over 2MB inputs took
  0.993s although a CLK is a fixed-size filter by design.

Candidates probed and rejected (recorded, not capped): build_idf over
20,000 names (0.394s) and beneficiaries() listing are proportional to
input/registry the operator already holds; authenticate() hashing a
5MB key string is 0.022s proportional (a length guard is still added);
a candidate-pair cap for find_candidates was rejected because unique
pairs scale with the operator's own registry and a cap below the
documented 789,184-pair blocking scale would refuse legitimate dedupe
runs — instead repeated parsing/scoring is cached (bounded caches) and
the quadratic-in-block-size residual is declared. GET list endpoints
have no pagination yet (declared residual).

Pre-registered pass bars for current code (fixed before the fix):
B1. Scalar amplifiers refused BY NAME before allocation: CLK bits /
    hashes / secret / dice input / base64 over cap, org_ids over cap,
    gate pairs over cap, job payload over cap (enqueue and worker),
    HTTP Content-Length over cap -> named 400 without reading the body.
B2. Name/field lengths refused by name at every door (SDK Record,
    store, API 400, CLI exit 3, client pre-check before network) and
    nothing stored.
B3. Boundaries accepted and measured: 256-char name, 32-token chain,
    bits=16384 + hashes=64, 2048-byte CLK dice/base64, 1000 org_ids,
    5000 gate pairs, 20000-row CSV import, 65536-byte HTTP body,
    128-char external_id, 256-char text fields, 16384-byte job payload.
B4. Repeated work cut: 100 identical rows still flag 4,950 pairs but
    under 1.5s (legacy measured 3.492s, rerun 2.731s, same VM).
B5. Controls byte-identical: identical pair link p=0.9954, CLK same
    1.0 / different 0.5586, small cross-org dedupe flags 1, sibling
    pair not linked, gate passing fixture still passes.

Fixture data is hand-built and disclosed; this measures resource
bounds, not field accuracy. Headline linkage metrics are unchanged
(declared, not re-run): no scoring weights/thresholds are touched.
Screenshot: rerun with --screenshot to render
docs/screenshots/11-resource-envelope.png (PIL rendering, labelled
in-image as agent-drawn, of this script's real output).
"""
import json
import socket
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from silsila.cli import main as cli_main  # noqa: E402
from silsila.client import SilsilaClient  # noqa: E402
from silsila.gate import compare_configs  # noqa: E402
from silsila.linkage import Record, score_pair  # noqa: E402
from silsila.privacy import dice, encode, from_b64, to_b64  # noqa: E402
from silsila.server import make_handler  # noqa: E402
from silsila.store import Store  # noqa: E402
from http.server import ThreadingHTTPServer  # noqa: E402

LEGACY_0_8_0 = {
    "clk_bits_800000": "accepted, 100000-byte filter, 0.785s",
    "clk_hashes_5000": "accepted, 0.717s HMAC for 128-byte filter",
    "score_pair_2000_char_token": "5.063s",
    "score_pair_400_tokens": "15.654s",
    "http_content_length_100000000": "no response after 2.0s (blocked "
                                     "in read, body unbounded)",
    "org_ids_200000_over_2000_rows": "3.801s linear scan",
    "dedupe_100_identical_rows": "4950 flags, 3.492s",
    "external_id_and_district_1mb": "stored verbatim (1000000 chars)",
    "aid_type_1mb": "appended to ledger",
    "job_payload_5mb": "enqueued",
    "dice_2mb_inputs": "0.993s",
    "controls": "identical pair link p=0.9954, CLK same 1.0 / "
                "different 0.5586, dedupe flags 1",
}
NAME = "محمد أحمد علي الحداد"


def attempt(fn):
    try:
        return f"ACCEPTED {fn()!r}"[:120]
    except ValueError as exc:
        return f"refused: {exc}"
    except Exception as exc:  # noqa: BLE001 - a crash is a failed bar
        return f"CRASH {type(exc).__name__}: {exc}"


def timed(fn):
    start = time.perf_counter()
    out = fn()
    return out, round(time.perf_counter() - start, 3)


def fresh():
    store = Store(tempfile.mktemp(suffix=".db"))
    return store, store.create_org("A")


def main() -> None:
    real = Record(NAME, 1990)
    # B1 scalar amplifiers
    store, org = fresh()
    pair = {"id": "x", "kind": "duplicate",
            "left": {"name": NAME}, "right": {"name": NAME}}
    kinds = ["duplicate", "sibling", "distinct"]
    over_pairs = [dict(pair, id=str(i), kind=kinds[i % 3])
                  for i in range(5001)]
    b1 = {
        "clk bits=16392": attempt(lambda: len(encode(real, b"s",
                                                     bits=16392))),
        "clk bits=800000": attempt(lambda: len(encode(real, b"s",
                                                      bits=800000))),
        "clk hashes=65": attempt(lambda: len(encode(real, b"s",
                                                    hashes=65))),
        "clk hashes=5000": attempt(lambda: len(encode(real, b"s",
                                                      hashes=5000))),
        "clk secret 1025 bytes": attempt(
            lambda: len(encode(real, b"s" * 1025))),
        "dice 2049-byte input": attempt(lambda: dice(bytes(2049),
                                                     bytes(2049))),
        "from_b64 2049-byte clk": attempt(
            lambda: len(from_b64(to_b64(bytes(2049))))),
        "org_ids 1001": attempt(
            lambda: store.find_candidates(org_ids=list(range(1001)))),
        "gate pairs 5001": attempt(
            lambda: compare_configs(over_pairs, {}, {})["passed"]),
        "job payload 16385 bytes": attempt(
            lambda: store.enqueue("dedupe", {"x": "y" * 16376})),
        "job kind 65 chars": attempt(
            lambda: store.enqueue("k" * 65, {})),
    }
    # worker door: legacy oversized payload already in the queue
    store.db.execute(
        "INSERT INTO jobs(kind,payload,created) VALUES(?,?,?)",
        ("dedupe", json.dumps({"x": "y" * 20000}), time.time()))
    store.db.commit()
    b1["worker oversized payload job"] = store.run_next_job()

    # B2 name/field lengths at every door
    store, org = fresh()
    client = SilsilaClient("http://127.0.0.1:9", "k")  # unreachable
    b2 = {
        "Record name 257 chars": attempt(lambda: Record("م" * 257)),
        "Record 33 tokens": attempt(
            lambda: Record(" ".join(["محمد"] * 33))),
        "store name 257 chars": attempt(
            lambda: store.add_beneficiary(org, "e1", "م" * 257)),
        "store external_id 129 chars": attempt(
            lambda: store.add_beneficiary(org, "x" * 129, NAME)),
        "store district 257 chars": attempt(
            lambda: store.add_beneficiary(org, "e2", NAME,
                                          district="د" * 257)),
        "store org name 201 chars": attempt(
            lambda: store.create_org("o" * 201)),
        "client name 257 chars (pre-network)": attempt(
            lambda: client.add_beneficiary(external_id="e", name="م" * 257)),
        "client external_id 129 chars": attempt(
            lambda: client.add_beneficiary(external_id="x" * 129,
                                           name=NAME)),
        "rows stored by refusals": len(store.beneficiaries()),
    }
    bid = store.add_beneficiary(org, "ok1", NAME, 1990)
    b2["store aid_type 257 chars"] = attempt(
        lambda: store.record_distribution(bid, org, "x" * 257, 10,
                                          "YER", "2026-12"))
    b2["ledger rows after refusal"] = store.stats()["distributions"]

    # HTTP doors: oversized Content-Length refused before reading;
    # API name refusal named 400; exact-cap body accepted (B3).
    store, org = fresh()
    key = store.issue_key(org, "admin")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(store))
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def raw(req, wait=3.0):
        sock = socket.create_connection(("127.0.0.1", port), timeout=wait)
        sock.sendall(req)
        sock.settimeout(wait)
        try:
            chunks = []
            while True:
                chunk = sock.recv(8192)
                if not chunk:
                    break
                chunks.append(chunk)
            data = b"".join(chunks)
        except Exception as exc:  # noqa: BLE001
            data = f"<{type(exc).__name__}: no response>".encode()
        sock.close()
        return data.decode(errors="replace")

    def post(path, body_bytes):
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}{path}", data=body_bytes,
            method="POST",
            headers={"Authorization": f"Bearer {key}",
                     "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.load(resp)
        except urllib.error.HTTPError as exc:
            return exc.code, json.load(exc)

    http_over, http_over_s = timed(lambda: raw(
        b"POST /dedupe HTTP/1.1\r\nHost: x\r\n"
        b"Content-Length: 100000000\r\n\r\n{}"))
    b1["http content-length 100000000"] = {
        "response_head": http_over.splitlines()[0] if http_over else "",
        "names_body": "body" in http_over.lower(),
        "seconds": http_over_s}
    status, body = post("/beneficiaries", json.dumps(
        {"external_id": "e1", "name": "م" * 257}).encode())
    b2["api name 257 chars"] = {"status": status, "body": body}
    # B3 exact-cap body: pad an ignored field to exactly 65536 bytes
    payload = {"external_id": "pad1", "name": NAME, "pad": ""}
    pad_len = 65536 - len(json.dumps(payload).encode())
    payload["pad"] = "x" * pad_len
    exact_body = json.dumps(payload).encode()
    assert len(exact_body) == 65536
    status, body = post("/beneficiaries", exact_body)
    srv.shutdown()

    # B3 boundaries accepted + measured
    name256 = "محمد " + "ا" * 251
    assert len(name256) == 256
    boundary = {}
    boundary["name_256_chars"], boundary["name_256_s"] = timed(
        lambda: round(score_pair(Record(name256),
                                 Record("ح" * 251 + " احمد")).probability, 4))
    boundary["tokens_32"], boundary["tokens_32_s"] = timed(
        lambda: round(score_pair(
            Record(" ".join(["محمد"] * 32)),
            Record(" ".join(["احمد"] * 32))).probability, 4))
    boundary["clk_bits16384_hashes64_bytes"], \
        boundary["clk_boundary_s"] = timed(
            lambda: len(encode(real, b"s", bits=16384, hashes=64)))
    boundary["dice_2048_bytes"] = dice(bytes(2048), bytes(2048))
    boundary["from_b64_2048_bytes"] = len(from_b64(to_b64(bytes(2048))))
    store, org = fresh()
    boundary["org_ids_1000_flags"], boundary["org_ids_1000_s"] = timed(
        lambda: len(store.find_candidates(org_ids=list(range(1000)))))
    boundary["external_id_128_and_district_256"] = store.add_beneficiary(
        org, "x" * 128, NAME, 1990, district="د" * 256)
    boundary["aid_type_256"] = store.record_distribution(
        boundary["external_id_128_and_district_256"], org, "x" * 256, 10,
        "YER", "2026-12")["id"]
    boundary["job_payload_16384_bytes"] = store.enqueue(
        "dedupe", {"x": "y" * 16375})
    boundary["http_body_65536_bytes"] = {"status": status, "body": body}
    gate_pairs = [dict(pair, id=str(i), kind=kinds[i % 3])
                  for i in range(5000)]
    boundary["gate_pairs_5000_passed"], boundary["gate_5000_s"] = timed(
        lambda: compare_configs(gate_pairs, {}, {})["passed"])

    # CLI doors: import boundary 20000 accepted, 20001 refused exit 3
    tmp = Path(tempfile.mkdtemp())
    for rows_n, label in ((20000, "import_20000"), (20001, "import_20001")):
        csv_path = tmp / f"{label}.csv"
        with open(csv_path, "w", encoding="utf-8") as fh:
            fh.write("external_id,name,birth_year\n")
            for i in range(rows_n):
                fh.write(f"e{i},{NAME},1990\n")
        db = str(tmp / f"{label}.db")
        cli_main(["--db", db, "init-org", "A"])
        code, secs = timed(lambda: cli_main(
            ["--db", db, "import", "1", str(csv_path)]))
        boundary[label] = {"exit": code, "seconds": secs,
                           "rows": len(Store(db).beneficiaries())}
    boundary["cli_match_name_257_exit"] = cli_main(
        ["--db", str(tmp / "m.db"), "match", "م" * 257, NAME])

    # B4 repeated work: 100 identical rows
    store, org = fresh()
    for i in range(100):
        store.add_beneficiary(org, f"e{i}", NAME, 1990)
    flags100, dedupe100_s = timed(lambda: store.find_candidates())
    b4 = {"flags": len(flags100), "seconds": dedupe100_s,
          "legacy_seconds": 3.492}

    # B5 controls
    store, org = fresh()
    org_b = store.create_org("B")
    store.add_beneficiary(org, "a1", NAME, 1990)
    store.add_beneficiary(org_b, "b1", NAME, 1990)
    pair_score = score_pair(Record(NAME, 1990), Record(NAME, 1990))
    sibling = score_pair(Record("محمد أحمد علي الحداد", 1990),
                         Record("خالد أحمد علي الحداد", 1990))
    controls = {
        "identical_pair_band": pair_score.band,
        "identical_pair_probability": round(pair_score.probability, 4),
        "sibling_band": sibling.band,
        "clk_same_dice": round(dice(encode(real, b"s"),
                                    encode(Record(NAME, 1990), b"s")), 4),
        "clk_diff_dice": round(dice(
            encode(real, b"s"),
            encode(Record("فاطمة علي النجار", 1985), b"s")), 4),
        "dedupe_flags": len(store.find_candidates()),
    }

    def refused(d):
        return sum(1 for v in d.values()
                   if isinstance(v, str) and v.startswith("refused"))

    bars = {
        "B1_scalar_amplifiers_refused_by_name":
            refused({k: v for k, v in b1.items()
                     if isinstance(v, str)}) == 11
            and b1["worker oversized payload job"]["status"] == "failed"
            and "payload" in b1["worker oversized payload job"]
            ["result"].get("error", "")
            and "400" in b1["http content-length 100000000"]
            ["response_head"]
            and b1["http content-length 100000000"]["names_body"],
        "B2_name_field_refused_every_door_nothing_stored":
            refused({k: v for k, v in b2.items()
                     if isinstance(v, str)}) == 9
            and b2["rows stored by refusals"] == 0
            and b2["ledger rows after refusal"] == 0
            and b2["api name 257 chars"]["status"] == 400
            and "name" in b2["api name 257 chars"]["body"]
            .get("error", ""),
        "B3_boundaries_accepted":
            boundary["clk_bits16384_hashes64_bytes"] == 2048
            and boundary["from_b64_2048_bytes"] == 2048
            and boundary["http_body_65536_bytes"]["status"] == 201
            and boundary["gate_pairs_5000_passed"] is True
            and boundary["import_20000"]["exit"] == 0
            and boundary["import_20000"]["rows"] == 20000
            and boundary["import_20001"]["exit"] == 3
            and boundary["import_20001"]["rows"] == 0
            and boundary["cli_match_name_257_exit"] == 3,
        "B4_repeated_work_cut":
            b4["flags"] == 4950 and b4["seconds"] < 1.5,
        "B5_controls_byte_identical":
            controls == {"identical_pair_band": "link",
                         "identical_pair_probability": 0.9954,
                         "sibling_band": sibling.band,
                         "clk_same_dice": 1.0, "clk_diff_dice": 0.5586,
                         "dedupe_flags": 1}
            and sibling.band != "link",
    }
    result = {
        "fixture": "hand-built resource cases, disclosed; not field data",
        "legacy_0_8_0_measured_live": LEGACY_0_8_0,
        "caps": {"MAX_NAME_CHARS": 256, "MAX_NAME_TOKENS": 32,
                 "MAX_CLK_BITS": 16384, "MAX_CLK_HASHES": 64,
                 "MAX_CLK_BYTES": 2048, "MAX_SECRET_BYTES": 1024,
                 "MAX_BODY_BYTES": 65536, "MAX_EXTERNAL_ID_CHARS": 128,
                 "MAX_TEXT_FIELD_CHARS": 256, "MAX_ORG_NAME_CHARS": 200,
                 "MAX_ORG_IDS": 1000, "MAX_GATE_PAIRS": 5000,
                 "MAX_IMPORT_ROWS": 20000,
                 "MAX_JOB_PAYLOAD_BYTES": 16384,
                 "MAX_JOB_KIND_CHARS": 64},
        "B1_current": b1, "B2_current": b2, "B3_boundaries": boundary,
        "B4_repeated_work": b4, "B5_controls": controls,
        "pre_registered_bars": bars,
        "passed": all(bars.values()),
        "headline_linkage_metrics": "unchanged (declared, not re-run)",
    }
    out = (Path(__file__).resolve().parents[1] / "docs"
           / "resource-envelope.json")
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print("PASS" if result["passed"] else "FAIL")
    if "--screenshot" in sys.argv:
        render_screenshot(result)
    sys.exit(0 if result["passed"] else 1)


def render_screenshot(result) -> None:
    """PIL rendering (agent-drawn, labelled in-image) of the real
    benchmark output above — not a terminal capture."""
    from PIL import Image, ImageDraw, ImageFont
    b = result["pre_registered_bars"]
    lines = [
        ("Silsila Aid 0.9.0 - resource envelope", "title"),
        ("PIL rendering of real output: "
         "scripts/resource_envelope_benchmark.py", "sub"),
        ("", ""),
        ("LEGACY 0.8.0 (measured live before the fix):", ""),
        ("  CLK bits=800000 -> 100KB filter, 0.785s; "
         "hashes=5000 -> 0.717s", ""),
        ("  score_pair 2000-char token 5.063s; 400 tokens 15.654s", ""),
        ("  Content-Length 100000000 -> no response after 2.0s", ""),
        ("  org_ids 200k list / 2000 rows 3.801s; "
         "100 identical rows 3.492s", ""),
        ("  external_id/district/aid_type 1MB stored; job payload 5MB", ""),
        ("", ""),
        ("CURRENT 0.9.0 (pre-registered bars B1-B5):", ""),
        (f"  B1 scalar amplifiers refused by name: "
         f"{b['B1_scalar_amplifiers_refused_by_name']}", ""),
        (f"  B2 name/field refused every door, 0 stored: "
         f"{b['B2_name_field_refused_every_door_nothing_stored']}", ""),
        (f"  B3 boundaries accepted (256-char name, 32 tokens, "
         f"bits16384/hashes64,", ""),
        (f"     5000 gate pairs, 20000-row import, 65536-byte body): "
         f"{b['B3_boundaries_accepted']}", ""),
        (f"  B4 100 identical rows: "
         f"{result['B4_repeated_work']['flags']} flags in "
         f"{result['B4_repeated_work']['seconds']}s "
         f"(legacy 3.492s)", ""),
        (f"  B5 controls: identical link p="
         f"{result['B5_controls']['identical_pair_probability']}, "
         f"CLK same 1.0 / diff "
         f"{result['B5_controls']['clk_diff_dice']}, dedupe flags 1", ""),
        ("", ""),
        (f"passed: {result['passed']}   headline linkage metrics: "
         f"unchanged (declared, not re-run)", ""),
    ]
    img = Image.new("RGB", (1180, 600), (22, 24, 30))
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", 19)
    bold = ImageFont.truetype(
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf", 21)
    y = 28
    for text, kind in lines:
        color = ((240, 200, 90) if kind == "title"
                 else (160, 170, 190) if kind == "sub"
                 else (225, 228, 235))
        draw.text((36, y), text, font=bold if kind == "title" else font,
                  fill=color)
        y += 30
    out = (Path(__file__).resolve().parents[1] / "docs" / "screenshots"
           / "11-resource-envelope.png")
    img.save(out)
    print(f"screenshot: {out}")


if __name__ == "__main__":
    main()
