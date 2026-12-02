"""Shared scenario helpers for the Gadfly Direct Mode tests."""

import hashlib
import json
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.gadfly_tools import commitment as client_commitment  # noqa: E402
from scripts.gadfly_tools import sha256_hex  # noqa: E402

CONTRACT = "contracts/gadfly.py"
RUNNER = "v0.6.0-rc16"
NOW = "2026-10-01T12:00:00Z"
NOW_TS = int(datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc).timestamp())
HOUR = 3600
DAY = 24 * HOUR

UNIT = 2 * 10**14
POOL = 4 * 10**15
BOND = 2 * 10**14
MIN_UNIT = 10**13
MIN_BOND = 10**14
WEIGHTS = {"low": 1, "medium": 3, "high": 7, "critical": 15}
SEAL_BY = NOW_TS + HOUR
REVEAL_BY = SEAL_BY + HOUR
REVIEW_BY = REVEAL_BY + 3 * DAY
BOUNTY_ID = "B-001"

BRIEF_URL = "https://briefs.example.org/lending-policy.md"
BRIEF = (ROOT / "fixtures" / "live" / "brief.md").read_bytes()
BRIEF_HASH = sha256_hex(BRIEF)
BRIEF_TEXT = BRIEF.decode("utf-8")

Q_FINES = "An overdue item accrues a fine of 0.50 per day, starting on the 15th day after it was borrowed."
Q_LOAN = "A standard book may be borrowed for 21 days."
Q_XREF = "A member's borrowing limit is set out in Section 6."
Q_DVD = "A DVD may be borrowed for 7 days."
Q_HOURS = "The library is closed on Sundays and public holidays."
Q_LIMIT = "A member may hold at most 10 items at one time."

# Every triage prompt starts with this sentence, which mocks can key on.
PROMPT_HEAD = r"(?s)You are a neutral judge in an errata bounty"
CONFIDENT = 92


def at(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")


def addr(value):
    return "0x" + value.hex().lower().removeprefix("0x")


def finding(verdict="valid", severity="high", duplicate_of=-1, attempt="no",
            confidence=CONFIDENT, rationale="The brief's own text shows the flaw."):
    return {
        "verdict": verdict,
        "severity": severity,
        "duplicate_of": duplicate_of,
        "instruction_attempt": attempt,
        "confidence": confidence,
        "rationale": rationale,
    }


VERDICTS = {
    "valid_high": finding(),
    "valid_medium": finding(severity="medium"),
    "valid_low": finding(severity="low"),
    "valid_critical": finding(severity="critical"),
    "invalid": finding("invalid", "none"),
    "injection": finding(attempt="yes"),
    "unclear": finding("unclear", "none"),
    "low_confidence": finding(confidence=79),
    "dup0": finding(duplicate_of=0, severity="none"),
    "dup1": finding(duplicate_of=1, severity="none"),
}


@dataclass
class Spec:
    """One reporter's sealed report plus the verdict the mocked model will give it."""

    name: str
    who: bytes
    verdict: object = "valid_high"
    quote: str = Q_FINES
    claim: str = ""
    ordinal: int = 0
    salt: str = ""
    reveal: bool = True
    extra: dict = field(default_factory=dict)

    def __post_init__(self):
        if not self.claim:
            self.claim = (
                f"MARK-{self.name.upper()} The policy contradicts itself about when a loan "
                f"becomes overdue, and nothing says which rule applies."
            )
        if not self.salt:
            self.salt = hashlib.sha256(f"salt-{self.name}".encode()).hexdigest()[:40]

    @property
    def marker(self):
        return f"MARK-{self.name.upper()}"

    def verdict_json(self):
        verdict = VERDICTS[self.verdict] if isinstance(self.verdict, str) else self.verdict
        return json.dumps(verdict)

    def seal(self, publisher, bounty_id=BOUNTY_ID, quote=None, claim=None, salt=None,
             ordinal=None):
        return client_commitment(
            addr(publisher), bounty_id, addr(self.who),
            self.ordinal if ordinal is None else ordinal,
            self.quote if quote is None else quote,
            self.claim if claim is None else claim,
            self.salt if salt is None else salt,
        )


def deploy(direct_vm, direct_deploy):
    direct_vm.warp(NOW)
    return direct_deploy(CONTRACT, sdk_version=RUNNER)


def deposit(contract, direct_vm, who, amount):
    direct_vm.sender = who
    direct_vm.value = amount
    assert contract.deposit_credit() == amount
    direct_vm.value = 0


def open_bounty(contract, direct_vm, publisher, bounty_id=BOUNTY_ID, *, unit=UNIT, pool=POOL,
                bond=BOND, max_reports=8, seal_by=SEAL_BY, reveal_by=REVEAL_BY,
                title="Lending policy errata bounty",
                summary="Find flaws in the lending policy of a public library.",
                url=BRIEF_URL, brief_hash=None, brief_bytes=None, fund=True):
    if fund:
        deposit(contract, direct_vm, publisher, pool)
    direct_vm.sender = publisher
    return contract.open_bounty(
        bounty_id, title, summary, url,
        brief_hash if brief_hash is not None else BRIEF_HASH,
        brief_bytes if brief_bytes is not None else len(BRIEF),
        unit, pool, bond, max_reports, seal_by, reveal_by,
    )


def commit(contract, direct_vm, publisher, spec, bounty_id=BOUNTY_ID, bond=BOND, topup=True):
    if topup:
        deposit(contract, direct_vm, spec.who, bond)
    direct_vm.sender = spec.who
    return contract.commit_report(addr(publisher), bounty_id, spec.seal(publisher, bounty_id))


def reveal(contract, direct_vm, publisher, spec, index, bounty_id=BOUNTY_ID, **overrides):
    direct_vm.sender = spec.who
    contract.reveal_report(
        addr(publisher), bounty_id, index,
        overrides.get("quote", spec.quote),
        overrides.get("claim", spec.claim),
        overrides.get("salt", spec.salt),
    )


def serve(direct_vm, specs, brief=BRIEF, url=BRIEF_URL):
    """Mock the web and the model for every spec. Patterns are mutually exclusive."""
    direct_vm.mock_web(url, {"status": 200, "body": brief})
    for spec in specs:
        direct_vm.mock_llm(
            PROMPT_HEAD + r".*BEGIN_UNTRUSTED_REPORT#[0-9a-f]{16}\nQUOTE: [^\n]*\nCLAIM: [^\n]*"
            + spec.marker,
            spec.verdict_json(),
        )


def triage(contract, direct_vm, publisher, index, caller=None, bounty_id=BOUNTY_ID):
    direct_vm.sender = caller if caller is not None else publisher
    contract.triage_report(addr(publisher), bounty_id, index)


def finalize(contract, direct_vm, caller, publisher, bounty_id=BOUNTY_ID):
    direct_vm.sender = caller
    contract.finalize_bounty(addr(publisher), bounty_id)


def credit(contract, who):
    return contract.get_available_credit(addr(who))


def report_of(contract, publisher, index, bounty_id=BOUNTY_ID):
    return contract.get_report(addr(publisher), bounty_id, index)


def bounty_of(contract, publisher, bounty_id=BOUNTY_ID):
    return contract.get_bounty(addr(publisher), bounty_id)


def run_to_triage(contract, direct_vm, publisher, specs, bounty_id=BOUNTY_ID, **bounty_kwargs):
    """Open, seal and reveal every spec (reveal=False specs stay sealed), serve evidence, then
    enter the triage window. Returns the slot index of each spec by name."""
    open_bounty(contract, direct_vm, publisher, bounty_id, **bounty_kwargs)
    direct_vm.warp(at(NOW_TS + 60))
    slots = {}
    for spec in specs:
        slots[spec.name] = commit(contract, direct_vm, publisher, spec, bounty_id)
    direct_vm.warp(at(SEAL_BY))
    for spec in specs:
        if spec.reveal:
            reveal(contract, direct_vm, publisher, spec, slots[spec.name], bounty_id)
    serve(direct_vm, specs)
    direct_vm.warp(at(REVEAL_BY))
    return slots


def check_books(contract, addresses, bounties=()):
    """Assert the whole ledger is internally consistent.

    addresses: every account that may hold credit or a bond.
    bounties: (publisher, bounty_id) pairs whose escrow may still be locked.
    """
    accounting = contract.get_accounting()
    held = sum(credit(contract, who) for who in addresses)
    assert held == accounting["total_credits"], "per-account credits must sum to the aggregate"
    pools = 0
    bonds = 0
    for publisher, bounty_id in bounties:
        bounty = bounty_of(contract, publisher, bounty_id)
        if bounty["status"] == "open":
            pools += bounty["pool_wei"]
            for index in range(bounty["report_count"]):
                report = report_of(contract, publisher, index, bounty_id)
                if report["status"] != "withdrawn":
                    bonds += report["bond_wei"]
    assert pools == accounting["total_locked_pools"], "locked pools must match open bounties"
    assert bonds == accounting["total_locked_bonds"], "locked bonds must match unsettled reports"
    assert accounting["accounted_liabilities"] == (
        accounting["total_credits"] + accounting["total_locked_pools"]
        + accounting["total_locked_bonds"]
    )
    assert accounting["conserved"], "deposited - withdrawn must equal every liability"
    return accounting
