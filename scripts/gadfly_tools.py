"""Client-side helpers for Gadfly publishers and reporters.

Computing a commitment locally is the only safe way to do it: sending the quote, claim and salt of
a sealed report to any remote service (including an RPC node) before the reveal window would leak
the report to a competitor, who could then seal an earlier duplicate of it.

Command line::

    python scripts/gadfly_tools.py hash fixtures/live/brief.md
    python scripts/gadfly_tools.py check-quote fixtures/live/brief.md --quote "A DVD may be borrowed for 7 days."
    python scripts/gadfly_tools.py commit --publisher 0xPub --bounty-id B-1 --reporter 0xMe \\
        --ordinal 0 --quote "..." --claim "..."
"""

from __future__ import annotations

import argparse
import hashlib
import re
import secrets
import sys
from pathlib import Path

COMMITMENT_DOMAIN = "gadfly-report-v1"
FENCE_DOMAIN = "gadfly-fence-v1"
SALT_PATTERN = re.compile(r"[A-Za-z0-9_.~-]{16,64}")
MIN_QUOTE = 12
MAX_QUOTE = 280
MIN_CLAIM = 20
MAX_CLAIM = 700

# Mirrors contracts/gadfly.py exactly (the contract does not rely on optional runtime modules).
_INVISIBLE = re.compile(
    "[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180e\u200b-\u200f"
    "\u202a-\u202e\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff9-\ufffb]"
)
_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


def sha256_hex(raw: bytes) -> str:
    """0x-prefixed lowercase SHA-256, the format the contract expects."""
    return "0x" + hashlib.sha256(raw).hexdigest()


def new_salt() -> str:
    """A fresh 43-character URL-safe salt with 256 bits of entropy."""
    return secrets.token_urlsafe(32)


def squash(value: str) -> str:
    """The one normal form of every text the contract stores, hashes or compares.

    Invisible and control characters are removed and every run of whitespace becomes one space.
    """
    return " ".join(_CONTROL.sub(" ", _INVISIBLE.sub("", str(value))).split())


def bounty_key(publisher_address: str, bounty_id: str) -> str:
    return publisher_address.lower() + ":" + bounty_id


def quote_in_brief(quote: str, brief: str | bytes) -> bool:
    """True when the contract's anchoring rule will find ``quote`` in the brief."""
    text = brief.decode("utf-8") if isinstance(brief, (bytes, bytearray)) else brief
    return squash(quote) in squash(text)


def commitment(
    publisher_address: str,
    bounty_id: str,
    reporter_address: str,
    ordinal: int,
    quote: str,
    claim: str,
    salt: str,
) -> str:
    """Return the sealed-report commitment exactly as the contract recomputes it.

    ``ordinal`` is how many reports this reporter had already sealed in this bounty (0 for the
    first). The quote and claim are normalised with :func:`squash` first, as the contract does.
    """
    if not SALT_PATTERN.fullmatch(salt):
        raise ValueError("salt must be 16-64 characters from [A-Za-z0-9_.~-]")
    if ordinal < 0:
        raise ValueError("ordinal must not be negative")
    quote_text = squash(quote)
    claim_text = squash(claim)
    if not MIN_QUOTE <= len(quote_text) <= MAX_QUOTE:
        raise ValueError(f"quote must be {MIN_QUOTE}-{MAX_QUOTE} characters after normalisation")
    if not MIN_CLAIM <= len(claim_text) <= MAX_CLAIM:
        raise ValueError(f"claim must be {MIN_CLAIM}-{MAX_CLAIM} characters after normalisation")
    fields = [
        COMMITMENT_DOMAIN,
        bounty_key(publisher_address, bounty_id),
        reporter_address.lower(),
        str(int(ordinal)),
        quote_text,
        claim_text,
        salt,
    ]
    data = b""
    for field in fields:
        encoded = field.encode("utf-8")
        data += len(encoded).to_bytes(4, "big") + encoded
    return "0x" + hashlib.sha256(data).hexdigest()


def fence_tag(brief_hash: str, report_commitment: str) -> str:
    """The per-triage tag that fences quoted texts inside the validator prompt.

    Mirrors ``_fence_tag`` in contracts/gadfly.py. A report cannot print the commitment that
    contains its own text, so no quoted text can forge a delimiter that carries the real tag.
    """
    data = (FENCE_DOMAIN + "|" + brief_hash + "|" + report_commitment).encode("utf-8")
    return hashlib.sha256(data).hexdigest()[:16]


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    hash_cmd = sub.add_parser("hash", help="SHA-256 and byte size of a brief file")
    hash_cmd.add_argument("file", type=Path)
    check = sub.add_parser("check-quote", help="does the contract's anchoring rule find this quote?")
    check.add_argument("file", type=Path)
    check.add_argument("--quote", required=True)
    seal = sub.add_parser("commit", help="compute a sealed-report commitment (and a fresh salt)")
    seal.add_argument("--publisher", required=True)
    seal.add_argument("--bounty-id", required=True)
    seal.add_argument("--reporter", required=True)
    seal.add_argument("--ordinal", type=int, default=0)
    seal.add_argument("--quote", required=True)
    seal.add_argument("--claim", required=True)
    seal.add_argument("--salt", default="")
    args = parser.parse_args(argv)

    if args.command == "hash":
        raw = args.file.read_bytes()
        print(f"sha256={sha256_hex(raw)}")
        print(f"bytes={len(raw)}")
        return 0
    if args.command == "check-quote":
        found = quote_in_brief(args.quote, args.file.read_bytes())
        print("found" if found else "NOT FOUND: the contract would reject this report")
        return 0 if found else 1
    salt = args.salt or new_salt()
    value = commitment(args.publisher, args.bounty_id, args.reporter, args.ordinal, args.quote,
                       args.claim, salt)
    print(f"commitment={value}")
    print(f"salt={salt}   (keep it secret until the reveal window)")
    return 0


if __name__ == "__main__":
    sys.exit(_main())
