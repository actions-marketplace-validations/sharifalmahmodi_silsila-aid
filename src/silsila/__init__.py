"""Silsila Aid: beneficiary deduplication without sharing names."""
from .gate import MAX_GATE_PAIRS
from .linkage import MAX_TEXT_FIELD_CHARS, Record, LinkScore, score_pair, build_idf
from .normalize import MAX_NAME_CHARS, MAX_NAME_TOKENS, parse_name, fold, skeleton
from .privacy import (MAX_CLK_BITS, MAX_CLK_BYTES, MAX_CLK_HASHES,
                      MAX_SECRET_BYTES)
from .privacy import encode as clk_encode, dice as clk_dice
from .server import MAX_BODY_BYTES
from .store import (MAX_EXTERNAL_ID_CHARS, MAX_JOB_PAYLOAD_BYTES,
                    MAX_ORG_IDS, MAX_ORG_NAME_CHARS)
__version__ = "0.9.0"
__all__ = ["Record", "LinkScore", "score_pair", "build_idf", "parse_name",
           "fold", "skeleton", "clk_encode", "clk_dice", "__version__",
           "MAX_NAME_CHARS", "MAX_NAME_TOKENS", "MAX_TEXT_FIELD_CHARS",
           "MAX_CLK_BITS", "MAX_CLK_HASHES", "MAX_CLK_BYTES",
           "MAX_SECRET_BYTES", "MAX_BODY_BYTES", "MAX_EXTERNAL_ID_CHARS",
           "MAX_ORG_NAME_CHARS", "MAX_ORG_IDS", "MAX_JOB_PAYLOAD_BYTES",
           "MAX_GATE_PAIRS"]
