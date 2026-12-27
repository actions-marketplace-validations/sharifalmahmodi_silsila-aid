"""CI gate benchmark: passing/regressed fixtures + refusals by name.

Writes docs/ci-gate.json. Run: PYTHONPATH=src python scripts/ci_gate_benchmark.py
"""
import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIX = ROOT / "examples" / "ci-gate"


def run_gate(candidate, extra=()):
    cmd = [sys.executable, "-m", "silsila", "gate",
           "--pairs", str(FIX / "pairs.json"),
           "--baseline", str(FIX / "baseline.json"),
           "--candidate", str(candidate), *extra]
    proc = subprocess.run(cmd, capture_output=True, text=True,
                          env={"PYTHONPATH": str(ROOT / "src"),
                               "PATH": "/usr/bin:/bin"})
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def main():
    sys.path.insert(0, str(ROOT / "src"))
    from silsila.gate import GateRefusal, compare_configs

    pairs = json.loads((FIX / "pairs.json").read_text(encoding="utf-8"))
    baseline = json.loads((FIX / "baseline.json").read_text())
    results = {}
    for name in ("passing", "regressed"):
        candidate = json.loads((FIX / f"{name}.json").read_text())
        report = compare_configs(pairs, baseline, candidate)
        code, _ = run_gate(FIX / f"{name}.json")
        results[name] = {"cli_exit": code, "passed": report["passed"],
                         "violations": report["violations"],
                         "baseline": report["baseline"],
                         "candidate": report["candidate"]}
    refusals = {}
    cases = {
        "unknown_config_key": (pairs, baseline, {"sibling_inhibition": True,
                                                 "turbo": True}),
        "threshold_order": (pairs, baseline, {"link_threshold": 0.2,
                                              "review_threshold": 0.5}),
        "missing_sibling_class": (
            {"pairs": [p for p in pairs["pairs"] if p["kind"] != "sibling"]},
            baseline, baseline),
        "unknown_kind": (
            {"pairs": [{**pairs["pairs"][0], "kind": "cousin"}]
             + pairs["pairs"][1:]}, baseline, baseline),
    }
    for name, (p, b, c) in cases.items():
        try:
            compare_configs(p, b, c)
            refusals[name] = "NOT REFUSED"
        except GateRefusal as exc:
            refusals[name] = str(exc)
    code, out = run_gate(FIX / "does-not-exist.json")
    refusals["missing_file_cli"] = {"exit": code, "message": out}
    payload = {"fixture": "examples/ci-gate (36 hand-built labelled pairs, "
                          "disclosed; not field data)",
               "results": results, "refusals": refusals}
    (ROOT / "docs" / "ci-gate.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8")
    print(json.dumps({k: (v["cli_exit"], v["passed"], v["violations"])
                      for k, v in results.items()}, ensure_ascii=False))
    print("refusals:", json.dumps(refusals, ensure_ascii=False))


if __name__ == "__main__":
    main()
