"""Small SDK client for charity MIS integrations (stdlib urllib).

Resource envelope (0.9.0): the client mirrors the server caps and
refuses by field name BEFORE any network call, so an oversized name,
external_id, text field or body fails locally with the same named
error the API would return as a 400.
"""
from __future__ import annotations
import json, urllib.request

from .linkage import MAX_TEXT_FIELD_CHARS
from .normalize import MAX_NAME_CHARS
from .server import MAX_BODY_BYTES
from .store import MAX_EXTERNAL_ID_CHARS


def _check(field, value, cap):
    if isinstance(value, str) and len(value.strip()) > cap:
        raise ValueError(f"{field} exceeds {cap} chars")


class SilsilaClient:
    def __init__(self, base_url: str, api_key: str):
        if not isinstance(base_url, str) or not base_url.strip():
            raise ValueError("base_url must be a non-empty string")
        if not isinstance(api_key, str) or not api_key.strip():
            raise ValueError("api_key must be a non-empty string")
        self.base = base_url.rstrip("/"); self.key = api_key
    def _call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        if data is not None and len(data) > MAX_BODY_BYTES:
            raise ValueError(
                f"body exceeds MAX_BODY_BYTES={MAX_BODY_BYTES} bytes")
        req = urllib.request.Request(self.base + path, method=method,
            data=data,
            headers={"Authorization": f"Bearer {self.key}",
                     "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    def add_beneficiary(self, **kw):
        _check("name", kw.get("name"), MAX_NAME_CHARS)
        _check("external_id", kw.get("external_id"),
               MAX_EXTERNAL_ID_CHARS)
        for field in ("sex", "district", "phone_hash", "household_id"):
            _check(field, kw.get(field), MAX_TEXT_FIELD_CHARS)
        return self._call("POST", "/beneficiaries", kw)
    def dedupe(self): return self._call("POST", "/dedupe", {})
    def review_queue(self): return self._call("GET", "/review")
    def decide(self, review_id, decision):
        return self._call("POST", f"/review/{review_id}", {"decision": decision})
    def record_distribution(self, **kw):
        for field in ("aid_type", "currency", "period"):
            _check(field, kw.get(field), MAX_TEXT_FIELD_CHARS)
        return self._call("POST", "/distributions", kw)
    def stats(self): return self._call("GET", "/stats")
