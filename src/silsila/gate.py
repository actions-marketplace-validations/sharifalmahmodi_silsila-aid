"""CI sibling-safety gate (0.6.0): fail a pipeline when a matcher-config
change starts merging brothers.

Before 0.6.0 Silsila had no gate subcommand and no GitHub Action, so
disabling sibling inhibition — the protection SILSILA exists for — passed
any pipeline silently: `silsila match` exits 0 whatever band it prints, and
aggregate accuracy barely moves because siblings are a small share of
pairs. `silsila gate` scores the same labelled pairs (duplicate / sibling /
distinct) under a baseline and a candidate config and compares
caught-duplicate rate, sibling false-link rate, overall false-link rate
and review share.

This is a policy gate over a labelled fixture, not field accuracy:
thresholds are the operator's choice, and passing does not prove the
matcher is safe on a real registry. Configs and pairs are parsed strictly;
anything uninterpretable is refused by name (CLI exit 3).
"""
from __future__ import annotations

import math

from .linkage import LINK_THRESHOLD, REVIEW_THRESHOLD, Record, score_pair

KINDS = ("duplicate", "sibling", "distinct")
# Resource envelope (0.9.0): every pair is scored under two configs;
# an unbounded fixture turns a CI gate into an unbounded job. Refused
# by name before scoring.
MAX_GATE_PAIRS = 5000
_CONFIG_KEYS = {"sibling_inhibition", "link_threshold", "review_threshold"}
_PAIR_KEYS = {"id", "kind", "left", "right"}
_RECORD_KEYS = {"name", "birth_year", "sex", "district"}


class GateRefusal(ValueError):
    """Config/pairs refused by name (CLI exit 3)."""


def _threshold(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) \
            or not math.isfinite(value) or not 0.0 < value < 1.0:
        raise GateRefusal(f"{name} must be a number in (0, 1), got {value!r}")
    return float(value)


def parse_config(body, label="config"):
    if not isinstance(body, dict):
        raise GateRefusal(f"{label} must be a JSON object")
    unknown = set(body) - _CONFIG_KEYS
    if unknown:
        raise GateRefusal(f"{label}: unknown keys {sorted(unknown)}")
    inhibition = body.get("sibling_inhibition", True)
    if not isinstance(inhibition, bool):
        raise GateRefusal(
            f"{label}.sibling_inhibition must be true/false, got {inhibition!r}")
    link = _threshold(body.get("link_threshold", LINK_THRESHOLD),
                      f"{label}.link_threshold")
    review = _threshold(body.get("review_threshold", REVIEW_THRESHOLD),
                        f"{label}.review_threshold")
    if review >= link:
        raise GateRefusal(
            f"{label}: review_threshold {review} must be below "
            f"link_threshold {link}")
    return {"sibling_inhibition": inhibition, "link_threshold": link,
            "review_threshold": review}


def _record(body, label):
    if not isinstance(body, dict):
        raise GateRefusal(f"{label} must be a JSON object")
    unknown = set(body) - _RECORD_KEYS
    if unknown:
        raise GateRefusal(f"{label}: unknown keys {sorted(unknown)}")
    name = body.get("name")
    if not isinstance(name, str) or not name.strip():
        raise GateRefusal(f"{label}.name must be a non-empty string")
    year = body.get("birth_year")
    if year is not None and (isinstance(year, bool)
                             or not isinstance(year, int)):
        raise GateRefusal(f"{label}.birth_year must be an int or null")
    for key in ("sex", "district"):
        if body.get(key) is not None and not isinstance(body[key], str):
            raise GateRefusal(f"{label}.{key} must be a string or null")
    try:
        return Record(name, year, body.get("sex"), body.get("district"))
    except ValueError as exc:
        raise GateRefusal(f"{label}: {exc}") from exc


def parse_pairs(body, label="pairs"):
    if isinstance(body, dict):
        unknown = set(body) - {"pairs", "note"}
        if unknown:
            raise GateRefusal(f"{label}: unknown keys {sorted(unknown)}")
        body = body.get("pairs")
    if not isinstance(body, list) or not body:
        raise GateRefusal(f"{label} must be a non-empty list of pairs")
    if len(body) > MAX_GATE_PAIRS:
        raise GateRefusal(
            f"{label} exceeds MAX_GATE_PAIRS={MAX_GATE_PAIRS} pairs "
            f"({len(body)} given)")
    pairs, seen = [], set()
    for i, item in enumerate(body):
        where = f"{label}[{i}]"
        if not isinstance(item, dict):
            raise GateRefusal(f"{where} must be a JSON object")
        unknown = set(item) - _PAIR_KEYS
        if unknown:
            raise GateRefusal(f"{where}: unknown keys {sorted(unknown)}")
        pid, kind = item.get("id"), item.get("kind")
        if not isinstance(pid, str) or not pid:
            raise GateRefusal(f"{where}.id must be a non-empty string")
        if pid in seen:
            raise GateRefusal(f"{where}.id {pid!r} is duplicated")
        seen.add(pid)
        if kind not in KINDS:
            raise GateRefusal(f"{where}.kind {kind!r} not in {KINDS}")
        pairs.append({"id": pid, "kind": kind,
                      "left": _record(item.get("left"), f"{where}.left"),
                      "right": _record(item.get("right"), f"{where}.right")})
    for kind in KINDS:
        if not any(p["kind"] == kind for p in pairs):
            raise GateRefusal(
                f"{label} contains no {kind} pairs; a sibling-safety gate "
                f"cannot decide without every class")
    return pairs


def config_metrics(pairs, config):
    counts = {k: {"n": 0, "link": 0, "review": 0, "distinct": 0}
              for k in KINDS}
    for pair in pairs:
        score = score_pair(pair["left"], pair["right"],
                           sibling_inhibition=config["sibling_inhibition"],
                           link_threshold=config["link_threshold"],
                           review_threshold=config["review_threshold"])
        bucket = counts[pair["kind"]]
        bucket["n"] += 1
        bucket[score.band] += 1
    dup, sib, dist = counts["duplicate"], counts["sibling"], counts["distinct"]
    total = sum(c["n"] for c in counts.values())
    return {
        "pairs": total, "counts": counts,
        "caught_duplicate_rate": (dup["link"] + dup["review"]) / dup["n"],
        "sibling_false_link_rate": sib["link"] / sib["n"],
        "sibling_flag_rate": (sib["link"] + sib["review"]) / sib["n"],
        "false_link_rate": (sib["link"] + dist["link"]) / (sib["n"] + dist["n"]),
        "review_share": sum(c["review"] for c in counts.values()) / total,
    }


def compare_configs(pairs_body, baseline, candidate,
                    max_caught_drop_pp=2.0,
                    max_sibling_false_link_increase_pp=1.0,
                    max_sibling_flag_increase_pp=5.0,
                    max_false_link_increase_pp=1.0,
                    max_review_share_increase_pp=5.0):
    for name, value in (
            ("max_caught_drop_pp", max_caught_drop_pp),
            ("max_sibling_false_link_increase_pp",
             max_sibling_false_link_increase_pp),
            ("max_sibling_flag_increase_pp", max_sibling_flag_increase_pp),
            ("max_false_link_increase_pp", max_false_link_increase_pp),
            ("max_review_share_increase_pp", max_review_share_increase_pp)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) \
                or not math.isfinite(value) or value < 0:
            raise GateRefusal(f"{name} must be a finite number >= 0, "
                              f"got {value!r}")
    pairs = parse_pairs(pairs_body)
    base_cfg = parse_config(baseline, "baseline")
    cand_cfg = parse_config(candidate, "candidate")
    base = config_metrics(pairs, base_cfg)
    cand = config_metrics(pairs, cand_cfg)
    checks = (
        ("caught_duplicate_rate",
         100.0 * (base["caught_duplicate_rate"]
                  - cand["caught_duplicate_rate"]),
         max_caught_drop_pp, "dropped"),
        ("sibling_false_link_rate",
         100.0 * (cand["sibling_false_link_rate"]
                  - base["sibling_false_link_rate"]),
         max_sibling_false_link_increase_pp, "rose"),
        ("sibling_flag_rate",
         100.0 * (cand["sibling_flag_rate"] - base["sibling_flag_rate"]),
         max_sibling_flag_increase_pp, "rose"),
        ("false_link_rate",
         100.0 * (cand["false_link_rate"] - base["false_link_rate"]),
         max_false_link_increase_pp, "rose"),
        ("review_share",
         100.0 * (cand["review_share"] - base["review_share"]),
         max_review_share_increase_pp, "rose"),
    )
    violations = []
    for metric, delta_pp, limit, verb in checks:
        if delta_pp > limit:
            violations.append(
                f"{metric} {verb} {delta_pp:.2f}pp "
                f"({base[metric]:.3f} -> {cand[metric]:.3f}), "
                f"limit {limit}pp")
    return {"passed": not violations, "violations": violations,
            "baseline_config": base_cfg, "candidate_config": cand_cfg,
            "baseline": base, "candidate": cand}
