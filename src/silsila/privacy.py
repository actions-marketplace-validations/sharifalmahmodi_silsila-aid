"""Privacy-preserving cross-organisation matching (CLK Bloom filters).

Two charities can find overlapping beneficiaries without either seeing the
other's names: each encodes records locally into keyed Bloom filters
(Cryptographic Long-term Keys, Schnell et al. 2009) over Arabic-normalised
name bigrams + birth year, using a shared secret agreed out of band.
Only bit arrays cross the boundary. Adaptations for Arabic chains:
normalisation/skeleton bigrams (respellings collide), token-role prefixes
(ism bigrams never match nisba bigrams), and balanced padding bits to
blunt frequency attacks on common names. This is defence-in-depth, not
anonymity: see docs/operations-and-safety.md for the threat model.
"""
from __future__ import annotations

import base64
import hashlib
import hmac

from .linkage import Record
from .normalize import cross_skeleton, skeleton

BITS = 1024
HASHES = 12
# Resource envelope (0.9.0): bits/hashes are tiny scalars with
# unbounded cost on 0.8.0 (bits=800000 -> 100KB filter + 400k padding
# iterations, 0.785s; hashes=5000 -> 0.717s). A CLK is a fixed-size
# filter by design, so encode/dice/base64 inputs are capped by name
# before any allocation or hashing.
MAX_CLK_BITS = 16384
MAX_CLK_HASHES = 64
MAX_CLK_BYTES = MAX_CLK_BITS // 8
MAX_SECRET_BYTES = 1024


def _features(rec: Record) -> list[str]:
    feats: list[str] = []
    toks = rec.chain.tokens
    for pos, tok in enumerate(toks):
        role = "ism" if pos == 0 else "nisba" if pos == len(toks) - 1 and len(toks) > 1 else "nasab"
        padded = f"#{tok}#"
        feats += [f"{role}:{padded[i:i+2]}" for i in range(len(padded) - 1)]
        sk = skeleton(tok)
        feats.append(f"{role}-sk:{sk}")
        xsk = cross_skeleton(tok)
        feats.append(f"{role}-xsk:{xsk}")
        padded_x = f"#{xsk}#"
        feats += [f"{role}-xsk2:{padded_x[i:i+2]}"
                  for i in range(len(padded_x) - 1)]
    if rec.birth_year:
        feats.append(f"by:{rec.birth_year}")
    return feats


def encode(rec: Record, secret: bytes, bits: int = BITS,
           hashes: int = HASHES) -> bytes:
    """Encode one record as a CLK bit array (bytes, length bits/8).

    Parameter contract (0.8.0): before, hashes=0 (or a nameless record)
    produced the identical padding-only filter for everyone — dice 1.0
    between different people — an empty secret silently removed the
    keying, and bits not a multiple of 8 crashed unnamed. All refused
    by name now; Record itself refuses nameless records.
    """
    if not isinstance(secret, (bytes, bytearray)) or not secret:
        raise ValueError("secret must be non-empty bytes")
    if len(secret) > MAX_SECRET_BYTES:
        raise ValueError(
            f"secret exceeds MAX_SECRET_BYTES={MAX_SECRET_BYTES} bytes")
    if isinstance(bits, bool) or not isinstance(bits, int) \
            or bits < 64 or bits % 8 or bits > MAX_CLK_BITS:
        raise ValueError(
            f"bits must be an int multiple of 8, 64..MAX_CLK_BITS="
            f"{MAX_CLK_BITS}, got {bits!r}")
    if isinstance(hashes, bool) or not isinstance(hashes, int) \
            or hashes < 1 or hashes > MAX_CLK_HASHES:
        raise ValueError(
            f"hashes must be an int in 1..MAX_CLK_HASHES="
            f"{MAX_CLK_HASHES}, got {hashes!r}")
    arr = bytearray(bits // 8)
    for feat in _features(rec):
        for h in range(hashes):
            digest = hmac.new(secret, f"{h}:{feat}".encode(),
                              hashlib.sha256).digest()
            pos = int.from_bytes(digest[:4], "big") % bits
            arr[pos // 8] |= 1 << (pos % 8)
    # Balanced padding: deterministic dummy bits so popcount does not leak
    # name length / token count to a frequency attacker.
    target = bits // 2
    pop = sum(bin(b).count("1") for b in arr)
    seed = hmac.new(secret, b"pad:" + bytes(arr), hashlib.sha256).digest()
    i = 0
    while pop < target:
        pos = int.from_bytes(
            hashlib.sha256(seed + i.to_bytes(4, "big")).digest()[:4],
            "big") % bits
        if not arr[pos // 8] >> (pos % 8) & 1:
            arr[pos // 8] |= 1 << (pos % 8); pop += 1
        i += 1
    return bytes(arr)


def dice(a: bytes, b: bytes) -> float:
    if not isinstance(a, (bytes, bytearray)) \
            or not isinstance(b, (bytes, bytearray)) or not a or not b:
        raise ValueError("CLK inputs must be non-empty bytes")
    if len(a) > MAX_CLK_BYTES or len(b) > MAX_CLK_BYTES:
        raise ValueError(
            f"clk exceeds MAX_CLK_BYTES={MAX_CLK_BYTES} bytes")
    if len(a) != len(b):
        raise ValueError("CLK length mismatch: agree parameters first")
    inter = sum(bin(x & y).count("1") for x, y in zip(a, b))
    total = sum(bin(x).count("1") for x in a) + sum(bin(x).count("1") for x in b)
    return 2 * inter / total if total else 0.0


def to_b64(clk: bytes) -> str:
    if not isinstance(clk, (bytes, bytearray)) or not clk:
        raise ValueError("clk must be non-empty bytes")
    if len(clk) > MAX_CLK_BYTES:
        raise ValueError(
            f"clk exceeds MAX_CLK_BYTES={MAX_CLK_BYTES} bytes")
    return base64.b64encode(clk).decode()


def from_b64(text: str) -> bytes:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("clk base64 must be a non-empty string")
    if len(text.strip()) > 4 * ((MAX_CLK_BYTES + 2) // 3):
        raise ValueError(
            f"clk base64 exceeds MAX_CLK_BYTES={MAX_CLK_BYTES} bytes "
            f"decoded")
    try:
        decoded = base64.b64decode(text.strip().encode(), validate=True)
    except Exception as exc:
        raise ValueError(f"clk is not valid base64: {exc}") from exc
    if not decoded:
        raise ValueError("clk base64 must decode to non-empty bytes")
    return decoded
