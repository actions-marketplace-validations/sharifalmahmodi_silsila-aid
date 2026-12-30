"""SQLite store: organisations, beneficiaries, review queue, aid ledger.

Design rules that come from the domain, not the framework:
- A match flag NEVER denies aid automatically. Overlaps and probable
  duplicates enter a human review queue with the evidence attached.
- The distribution ledger is append-only and hash-chained; corrections
  are new entries, so an auditor can replay who got what, when, and which
  review decision authorised it.
- API keys are stored hashed; roles separate registrar / reviewer / admin.
- One file, no server required: a charity office laptop is the target.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import secrets
import sqlite3
import threading
import time
from pathlib import Path

from .linkage import MAX_TEXT_FIELD_CHARS, Record, build_idf, score_pair
from .normalize import blocking_keys, canon_birth_year

# Resource envelope (0.9.0): stored text, job payloads and org-id lists
# were unbounded on 0.8.0 (1MB external_id/district/aid_type stored, 5MB
# job payload enqueued, 200k-item org_ids scanned linearly per row).
# Refused by field name before writing/scanning; see
# docs/resource-envelope.json.
MAX_EXTERNAL_ID_CHARS = 128
MAX_ORG_NAME_CHARS = 200
MAX_ORG_IDS = 1000
MAX_JOB_KIND_CHARS = 64
MAX_JOB_PAYLOAD_BYTES = 16384
MAX_API_KEY_CHARS = 256
MAX_AUDIT_DETAIL_CHARS = 1024

SCHEMA = """
CREATE TABLE IF NOT EXISTS orgs(id INTEGER PRIMARY KEY, name TEXT UNIQUE,
  created REAL);
CREATE TABLE IF NOT EXISTS api_keys(key_hash TEXT PRIMARY KEY, org_id INT,
  role TEXT, label TEXT, created REAL, revoked INT DEFAULT 0);
CREATE TABLE IF NOT EXISTS beneficiaries(id INTEGER PRIMARY KEY, org_id INT,
  external_id TEXT, name TEXT, birth_year INT, sex TEXT, district TEXT,
  phone_hash TEXT, household_id TEXT, cluster_id INT, created REAL,
  UNIQUE(org_id, external_id));
CREATE TABLE IF NOT EXISTS review_queue(id INTEGER PRIMARY KEY,
  left_id INT, right_id INT, probability REAL, band TEXT, evidence TEXT,
  sibling INT, status TEXT DEFAULT 'pending', decided_by TEXT,
  decided_at REAL, created REAL, UNIQUE(left_id, right_id));
CREATE TABLE IF NOT EXISTS distributions(id INTEGER PRIMARY KEY,
  beneficiary_id INT, org_id INT, aid_type TEXT, amount REAL, currency TEXT,
  period TEXT, review_id INT, prev_hash TEXT, entry_hash TEXT, created REAL);
CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY, kind TEXT,
  payload TEXT, status TEXT DEFAULT 'queued', result TEXT, created REAL,
  finished REAL);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, actor TEXT,
  action TEXT, detail TEXT, created REAL);
CREATE INDEX IF NOT EXISTS idx_ben_org ON beneficiaries(org_id);
CREATE INDEX IF NOT EXISTS idx_dist_ben ON distributions(beneficiary_id);
"""


class Store:
    def __init__(self, path: str | Path = "silsila.db"):
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        # One shared connection behind a threaded server: serialise writers
        # so read-then-append sequences (ledger hash chain) cannot interleave.
        self._lock = threading.RLock()
        self.db.executescript(SCHEMA)
        self.db.commit()

    # -- orgs & keys -----------------------------------------------------
    # Identity contract (0.8.0): orgs, keys and beneficiary rows are the
    # identity everything else keys on, but before 0.8.0 they were the
    # only unvalidated writes — blank external_id silently merged two
    # different people into one row, None external_id manufactured a
    # duplicate on every re-import, orphan-org keys authenticated, and
    # duplicate org names crashed unnamed. Refuse by field name, store
    # nothing (docs/beneficiary-identity.json).
    def _require_org(self, org_id) -> int:
        if isinstance(org_id, bool) or not isinstance(org_id, int):
            raise ValueError(f"org_id must be an int, got {org_id!r}")
        if not self.db.execute("SELECT 1 FROM orgs WHERE id=?",
                               (org_id,)).fetchone():
            raise ValueError(f"org_id {org_id} does not exist")
        return org_id

    def create_org(self, name: str) -> int:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("org name must be a non-empty string")
        if len(name.strip()) > MAX_ORG_NAME_CHARS:
            raise ValueError(
                f"org name exceeds MAX_ORG_NAME_CHARS="
                f"{MAX_ORG_NAME_CHARS} chars")
        name = name.strip()
        if self.db.execute("SELECT 1 FROM orgs WHERE name=?",
                           (name,)).fetchone():
            raise ValueError(f"org name {name!r} already exists")
        cur = self.db.execute("INSERT INTO orgs(name,created) VALUES(?,?)",
                              (name, time.time()))
        self.db.commit(); return int(cur.lastrowid)

    def issue_key(self, org_id: int, role: str, label: str = "") -> str:
        self._require_org(org_id)
        if not isinstance(label, str):
            raise ValueError("label must be a string")
        if len(label) > MAX_TEXT_FIELD_CHARS:
            raise ValueError(
                f"label exceeds MAX_TEXT_FIELD_CHARS="
                f"{MAX_TEXT_FIELD_CHARS} chars")
        if role not in ("admin", "registrar", "reviewer", "readonly"):
            raise ValueError(f"unknown role {role}")
        raw = "silsila_" + secrets.token_urlsafe(32)
        self.db.execute("INSERT INTO api_keys VALUES(?,?,?,?,?,0)",
                        (hashlib.sha256(raw.encode()).hexdigest(), org_id,
                         role, label, time.time()))
        self.db.commit(); return raw

    def authenticate(self, raw: str | None) -> dict | None:
        if not raw or not isinstance(raw, str) \
                or len(raw) > MAX_API_KEY_CHARS:
            return None
        row = self.db.execute(
            "SELECT * FROM api_keys WHERE key_hash=? AND revoked=0",
            (hashlib.sha256(raw.encode()).hexdigest(),)).fetchone()
        return dict(row) if row else None

    def audit(self, actor: str, action: str, detail: str = "") -> None:
        for field, value, cap in (
                ("actor", actor, MAX_TEXT_FIELD_CHARS),
                ("action", action, MAX_TEXT_FIELD_CHARS),
                ("detail", detail, MAX_AUDIT_DETAIL_CHARS)):
            if not isinstance(value, str) or len(value) > cap:
                raise ValueError(f"{field} exceeds {cap} chars")
        self.db.execute("INSERT INTO audit(actor,action,detail,created)"
                        " VALUES(?,?,?,?)", (actor, action, detail, time.time()))
        self.db.commit()

    # -- beneficiaries ---------------------------------------------------
    def validate_beneficiary(self, org_id, external_id, name,
                             birth_year=None, sex=None, district=None,
                             phone_hash=None, household_id=None) -> dict:
        """Validate + normalise one beneficiary identity row (0.8.0).

        Returns the exact values add_beneficiary stores; raises a named
        ValueError and stores nothing on any violation. Empty-string
        optional fields normalise to None so re-import preserves stored
        values instead of wiping them (COALESCE only preserves NULL).
        """
        org_id = self._require_org(org_id)
        if not isinstance(external_id, str) or not external_id.strip():
            raise ValueError(
                "external_id must be a non-empty string (a blank id "
                "would merge different people into one row)")
        if len(external_id.strip()) > MAX_EXTERNAL_ID_CHARS:
            raise ValueError(
                f"external_id exceeds MAX_EXTERNAL_ID_CHARS="
                f"{MAX_EXTERNAL_ID_CHARS} chars")
        Record(name)  # name identity contract: named refusal, see linkage
        if birth_year is not None:
            if isinstance(birth_year, str) \
                    and not birth_year.strip().lstrip("-").isdigit():
                raise ValueError(
                    f"birth_year must be a whole year, got {birth_year!r}")
            if isinstance(birth_year, float) \
                    and not birth_year.is_integer():
                raise ValueError(
                    f"birth_year must be a whole year, got {birth_year!r}")
            year = canon_birth_year(birth_year)
            if year is None:
                raise ValueError(
                    f"birth_year {birth_year!r} is not a plausible year")
            birth_year = year
        optional = {}
        for field, value in (("sex", sex), ("district", district),
                             ("phone_hash", phone_hash),
                             ("household_id", household_id)):
            if value is not None and not isinstance(value, str):
                raise ValueError(f"{field} must be a string or None")
            if isinstance(value, str) \
                    and len(value.strip()) > MAX_TEXT_FIELD_CHARS:
                raise ValueError(
                    f"{field} exceeds MAX_TEXT_FIELD_CHARS="
                    f"{MAX_TEXT_FIELD_CHARS} chars")
            optional[field] = value.strip() if value and value.strip() \
                else None
        return {"org_id": org_id, "external_id": external_id.strip(),
                "name": name.strip(), "birth_year": birth_year, **optional}

    def add_beneficiary(self, org_id: int, external_id: str, name: str,
                        birth_year: int | None = None, sex: str | None = None,
                        district: str | None = None,
                        phone_hash: str | None = None,
                        household_id: str | None = None) -> int:
        v = self.validate_beneficiary(org_id, external_id, name, birth_year,
                                      sex, district, phone_hash,
                                      household_id)
        org_id, external_id, name = v["org_id"], v["external_id"], v["name"]
        birth_year, sex, district = v["birth_year"], v["sex"], v["district"]
        phone_hash, household_id = v["phone_hash"], v["household_id"]
        cur = self.db.execute(
            "INSERT INTO beneficiaries(org_id,external_id,name,birth_year,sex,"
            "district,phone_hash,household_id,cluster_id,created)"
            " VALUES(?,?,?,?,?,?,?,?,NULL,?)"
            " ON CONFLICT(org_id,external_id) DO UPDATE SET name=excluded.name,"
            "birth_year=COALESCE(excluded.birth_year,birth_year),"
            "sex=COALESCE(excluded.sex,sex),"
            "district=COALESCE(excluded.district,district),"
            "phone_hash=COALESCE(excluded.phone_hash,phone_hash),"
            "household_id=COALESCE(excluded.household_id,household_id)"
            " RETURNING id",
            (org_id, external_id, name, birth_year, sex, district,
             phone_hash, household_id, time.time()))
        bid = int(cur.fetchone()[0]); self.db.commit(); return bid

    def beneficiaries(self, org_id: int | None = None) -> list[dict]:
        q = "SELECT * FROM beneficiaries"
        rows = (self.db.execute(q + " WHERE org_id=?", (org_id,))
                if org_id else self.db.execute(q)).fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _record(row: dict) -> Record:
        return Record(row["name"], row["birth_year"], row["sex"],
                      row["district"], row["phone_hash"], row["household_id"])

    def find_candidates(self, org_ids: list[int] | None = None) -> list[dict]:
        """Blocking + SILSILA scoring; writes review queue, returns flags.

        Cross-organisation by default: duplication that matters is the
        same person on several lists. Same-org pairs are included too.
        """
        if org_ids is not None:
            if not isinstance(org_ids, (list, tuple)) \
                    or len(org_ids) > MAX_ORG_IDS:
                raise ValueError(
                    f"org_ids exceeds MAX_ORG_IDS={MAX_ORG_IDS} entries")
            if any(isinstance(o, bool) or not isinstance(o, int)
                   for o in org_ids):
                raise ValueError("org_ids must contain only ints")
        rows = self.beneficiaries()
        if org_ids:
            wanted = set(org_ids)  # was a linear scan per row (0.8.0)
            rows = [r for r in rows if r["org_id"] in wanted]
        idf = build_idf([r["name"] for r in rows])
        # Parse each record once (0.9.0): 0.8.0 re-parsed both names
        # for every candidate pair.
        records = [self._record(r) for r in rows]
        blocks: dict[str, list[int]] = {}
        for idx, rec in enumerate(records):
            for key in blocking_keys(rec.chain, rec.birth_year):
                blocks.setdefault(key, []).append(idx)
        seen: set[tuple[int, int]] = set()
        flagged: set[tuple[int, int]] = set()
        flags: list[dict] = []
        for members in blocks.values():
            if len(members) > 400:      # degenerate block (e.g. birth year)
                continue
            for x in range(len(members)):
                for y in range(x + 1, len(members)):
                    i, j = sorted((members[x], members[y]))
                    if (i, j) in seen:
                        continue
                    seen.add((i, j))
                    s = score_pair(records[i], records[j], idf)
                    if s.band == "distinct":
                        continue
                    left, right = sorted((rows[i]["id"], rows[j]["id"]))
                    flagged.add((left, right))
                    existing = self.db.execute(
                        "SELECT status FROM review_queue"
                        " WHERE left_id=? AND right_id=?",
                        (left, right)).fetchone()
                    if existing and existing[0] not in ("pending",
                                                        "withdrawn"):
                        continue  # human decision stands; not a new flag
                    # Refresh evidence: a corrected record must not leave a
                    # reviewer deciding on stale probability/band.
                    self.db.execute(
                        "INSERT INTO review_queue(left_id,right_id,"
                        "probability,band,evidence,sibling,created)"
                        " VALUES(?,?,?,?,?,?,?)"
                        " ON CONFLICT(left_id,right_id) DO UPDATE SET"
                        " probability=excluded.probability,"
                        " band=excluded.band,evidence=excluded.evidence,"
                        " sibling=excluded.sibling,status='pending',"
                        " created=excluded.created",
                        (left, right, s.probability, s.band,
                         json.dumps(s.evidence, ensure_ascii=False),
                         int(s.sibling_pattern), time.time()))
                    flags.append({"left_id": left, "right_id": right,
                                  "probability": round(s.probability, 4),
                                  "band": s.band,
                                  "sibling_pattern": s.sibling_pattern,
                                  "evidence": s.evidence})
        # Withdraw pending pairs this run no longer flags (e.g. a name was
        # corrected): rescore directly, since a corrected pair may share
        # no blocking key any more. Decided rows are never withdrawn.
        in_scope = {r["id"] for r in rows}
        by_id = {r["id"]: records[i] for i, r in enumerate(rows)}
        for q in self.db.execute(
                "SELECT id,left_id,right_id FROM review_queue"
                " WHERE status='pending'").fetchall():
            pair = (q["left_id"], q["right_id"])
            if pair in flagged or not set(pair) <= in_scope:
                continue
            s = score_pair(by_id[pair[0]], by_id[pair[1]], idf)
            if s.band == "distinct":
                self.db.execute(
                    "UPDATE review_queue SET status='withdrawn' WHERE id=?",
                    (q["id"],))
            else:  # blocking missed it this run; refresh, keep pending
                self.db.execute(
                    "UPDATE review_queue SET probability=?,band=?,"
                    "evidence=?,sibling=? WHERE id=?",
                    (s.probability, s.band,
                     json.dumps(s.evidence, ensure_ascii=False),
                     int(s.sibling_pattern), q["id"]))
        self.db.commit()
        return sorted(flags, key=lambda f: -f["probability"])

    def review_queue(self, status: str = "pending") -> list[dict]:
        rows = self.db.execute(
            "SELECT q.*, bl.name AS left_name, br.name AS right_name,"
            " bl.org_id AS left_org, br.org_id AS right_org"
            " FROM review_queue q"
            " JOIN beneficiaries bl ON bl.id=q.left_id"
            " JOIN beneficiaries br ON br.id=q.right_id"
            " WHERE q.status=? ORDER BY q.probability DESC",
            (status,)).fetchall()
        return [dict(r) for r in rows]

    # Review-decision state machine (0.7.0). Before 0.7.0 decide_review
    # updated any row unconditionally: a human's confirmed_distinct could
    # be flipped to confirmed_duplicate afterwards (merging two people a
    # reviewer had separated), confirmed_duplicate flipped to
    # confirmed_distinct left the cluster merged under a status claiming
    # otherwise (overlap warnings kept firing), a withdrawn pair could be
    # decided on stale evidence, a nonexistent id silently "succeeded"
    # (or crashed with TypeError for confirmed_duplicate), and an empty
    # actor was audit-logged. Final decisions are now final: correcting a
    # mistaken final decision needs a deliberate reopen/unmerge path,
    # which 0.7.0 deliberately does not fake (declared loss).
    _FINAL_DECISIONS = ("confirmed_duplicate", "confirmed_distinct")
    _DECIDABLE = ("pending", "needs_visit")

    def decide_review(self, review_id: int, decision: str, actor: str) -> None:
        if decision not in (*self._FINAL_DECISIONS, "needs_visit"):
            raise ValueError(
                f"decision {decision!r} not in "
                f"{(*self._FINAL_DECISIONS, 'needs_visit')}")
        if not isinstance(actor, str) or not actor.strip():
            raise ValueError("actor must be a non-empty string")
        if len(actor.strip()) > MAX_TEXT_FIELD_CHARS:
            raise ValueError(
                f"actor exceeds MAX_TEXT_FIELD_CHARS="
                f"{MAX_TEXT_FIELD_CHARS} chars")
        # Serialise check + update: two reviewers deciding the same pair
        # concurrently must not both pass the state check.
        with self._lock:
            self._decide_review_locked(review_id, decision, actor.strip())

    def _decide_review_locked(self, review_id, decision, actor) -> None:
        row = self.db.execute(
            "SELECT left_id,right_id,status,decided_by FROM review_queue"
            " WHERE id=?", (review_id,)).fetchone()
        if row is None:
            raise ValueError(f"review_id {review_id} does not exist")
        if row["status"] in self._FINAL_DECISIONS:
            raise ValueError(
                f"review_id {review_id} already decided "
                f"({row['status']} by {row['decided_by']}); final "
                f"decisions cannot be flipped to {decision}")
        if row["status"] not in self._DECIDABLE:
            raise ValueError(
                f"review_id {review_id} is {row['status']}, not decidable; "
                f"re-run dedupe so it is re-flagged on current evidence "
                f"before deciding")
        self.db.execute("UPDATE review_queue SET status=?,decided_by=?,"
                        "decided_at=? WHERE id=?",
                        (decision, actor, time.time(), review_id))
        if decision == "confirmed_duplicate":
            # Transitive merge: a person confirmed across 3+ lists must end
            # in ONE cluster whichever pair is decided first; updating only
            # the pair splits the cluster and the overlap ledger misses it.
            ids = [row["left_id"], row["right_id"]]
            olds = [r[0] for r in self.db.execute(
                "SELECT cluster_id FROM beneficiaries WHERE id IN (?,?)",
                ids).fetchall() if r[0]]
            cluster = min(ids + olds)
            marks = ",".join("?" * len(olds)) or "NULL"
            self.db.execute(
                f"UPDATE beneficiaries SET cluster_id=? WHERE id IN (?,?)"
                f" OR cluster_id IN ({marks})",
                [cluster, *ids, *olds])
        self.db.commit()
        self.audit(actor, "review_decision", f"{review_id}:{decision}")

    # -- aid ledger ------------------------------------------------------
    def record_distribution(self, beneficiary_id: int, org_id: int,
                            aid_type: str, amount: float, currency: str,
                            period: str, review_id: int | None = None) -> dict:
        """Append a hash-chained ledger entry; warn on same-period overlap
        for the same cluster+aid type (warning only — a human decides).

        The append is serialised: prev_hash read + insert must be atomic or
        concurrent registrars fork the chain and verify_ledger() fails on
        untampered data. Invalid entries are refused by field name before
        anything is written — the ledger is append-only, so garbage
        appended is garbage kept."""
        with self._lock:
            return self._record_distribution_locked(
                beneficiary_id, org_id, aid_type, amount, currency, period,
                review_id)

    def _record_distribution_locked(self, beneficiary_id, org_id, aid_type,
                                    amount, currency, period,
                                    review_id=None) -> dict:
        if isinstance(amount, bool) or not isinstance(amount, (int, float)) \
                or not math.isfinite(amount) or amount <= 0:
            raise ValueError("amount must be a positive finite number")
        for field, value in (("aid_type", aid_type), ("currency", currency),
                             ("period", period)):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field} must be a non-empty string")
            if len(value.strip()) > MAX_TEXT_FIELD_CHARS:
                raise ValueError(
                    f"{field} exceeds MAX_TEXT_FIELD_CHARS="
                    f"{MAX_TEXT_FIELD_CHARS} chars")
        if not self.db.execute("SELECT 1 FROM orgs WHERE id=?",
                               (org_id,)).fetchone():
            raise ValueError(f"org_id {org_id} does not exist")
        ben = self.db.execute("SELECT cluster_id FROM beneficiaries WHERE id=?",
                              (beneficiary_id,)).fetchone()
        if ben is None:
            raise ValueError(
                f"beneficiary_id {beneficiary_id} does not exist")
        if review_id is not None and not self.db.execute(
                "SELECT 1 FROM review_queue WHERE id=?",
                (review_id,)).fetchone():
            raise ValueError(f"review_id {review_id} does not exist")
        cluster = (ben["cluster_id"] if ben["cluster_id"]
                   else beneficiary_id)
        overlap = self.db.execute(
            "SELECT d.id, d.org_id FROM distributions d"
            " JOIN beneficiaries b ON b.id=d.beneficiary_id"
            " WHERE COALESCE(b.cluster_id,b.id)=? AND d.aid_type=?"
            " AND d.period=?", (cluster, aid_type, period)).fetchall()
        prev = self.db.execute("SELECT entry_hash FROM distributions"
                               " ORDER BY id DESC LIMIT 1").fetchone()
        prev_hash = prev["entry_hash"] if prev else "GENESIS"
        payload = json.dumps([beneficiary_id, org_id, aid_type, float(amount),
                              currency, period, prev_hash], ensure_ascii=False)
        entry_hash = hashlib.sha256(payload.encode()).hexdigest()
        cur = self.db.execute(
            "INSERT INTO distributions(beneficiary_id,org_id,aid_type,amount,"
            "currency,period,review_id,prev_hash,entry_hash,created)"
            " VALUES(?,?,?,?,?,?,?,?,?,?)",
            (beneficiary_id, org_id, aid_type, amount, currency, period,
             review_id, prev_hash, entry_hash, time.time()))
        self.db.commit()
        return {"id": int(cur.lastrowid), "entry_hash": entry_hash,
                "overlap_warning": [dict(r) for r in overlap]}

    def verify_ledger(self) -> bool:
        with self._lock:
            return self._verify_ledger_locked()

    def _verify_ledger_locked(self) -> bool:
        prev = "GENESIS"
        for r in self.db.execute("SELECT * FROM distributions ORDER BY id"):
            payload = json.dumps([r["beneficiary_id"], r["org_id"],
                                  r["aid_type"], float(r["amount"]), r["currency"],
                                  r["period"], prev], ensure_ascii=False)
            if hashlib.sha256(payload.encode()).hexdigest() != r["entry_hash"]:
                return False
            if r["prev_hash"] != prev:
                return False
            prev = r["entry_hash"]
        return True

    # -- jobs (worker queue) ---------------------------------------------
    def enqueue(self, kind: str, payload: dict) -> int:
        if not isinstance(kind, str) or not kind.strip() \
                or len(kind) > MAX_JOB_KIND_CHARS:
            raise ValueError(
                f"kind must be a string of at most "
                f"MAX_JOB_KIND_CHARS={MAX_JOB_KIND_CHARS} chars")
        if not isinstance(payload, dict):
            raise ValueError("payload must be a JSON object (dict)")
        body = json.dumps(payload)
        if len(body.encode()) > MAX_JOB_PAYLOAD_BYTES:
            raise ValueError(
                f"payload exceeds MAX_JOB_PAYLOAD_BYTES="
                f"{MAX_JOB_PAYLOAD_BYTES} bytes")
        cur = self.db.execute("INSERT INTO jobs(kind,payload,created)"
                              " VALUES(?,?,?)",
                              (kind, body, time.time()))
        self.db.commit(); return int(cur.lastrowid)

    def run_next_job(self) -> dict | None:
        row = self.db.execute("SELECT * FROM jobs WHERE status='queued'"
                              " ORDER BY id LIMIT 1").fetchone()
        if not row:
            return None
        self.db.execute("UPDATE jobs SET status='running' WHERE id=?",
                        (row["id"],)); self.db.commit()
        try:
            if len(row["payload"] or "") > MAX_JOB_PAYLOAD_BYTES:
                raise ValueError(
                    f"payload exceeds MAX_JOB_PAYLOAD_BYTES="
                    f"{MAX_JOB_PAYLOAD_BYTES} bytes")
            if row["kind"] == "dedupe":
                result = {"flags": len(self.find_candidates())}
            else:
                raise ValueError(f"unknown job {row['kind']}")
            status = "done"
        except Exception as exc:  # worker must not die on one bad job
            result, status = {"error": str(exc)}, "failed"
        self.db.execute("UPDATE jobs SET status=?,result=?,finished=?"
                        " WHERE id=?", (status, json.dumps(result),
                                        time.time(), row["id"]))
        self.db.commit()
        return {"id": row["id"], "kind": row["kind"], "status": status,
                "result": result}

    def stats(self) -> dict:
        def count(q: str) -> int:
            return int(self.db.execute(q).fetchone()[0])
        return {
            "orgs": count("SELECT COUNT(*) FROM orgs"),
            "beneficiaries": count("SELECT COUNT(*) FROM beneficiaries"),
            "pending_reviews": count("SELECT COUNT(*) FROM review_queue"
                                     " WHERE status='pending'"),
            "distributions": count("SELECT COUNT(*) FROM distributions"),
            "ledger_valid": self.verify_ledger(),
        }
