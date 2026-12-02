"""Randomised stateful testing: value is conserved and reverts change nothing, whatever happens."""

import random
from collections import Counter

import pytest

from tests.direct.support import (
    BRIEF, BRIEF_HASH, BRIEF_URL, MIN_BOND, NOW_TS, Q_DVD, Q_FINES, Q_LIMIT, Q_LOAN, Q_XREF, Spec,
    addr, at, bounty_of, check_books, credit, deploy, deposit, finding, open_bounty, report_of, serve,
    WEIGHTS,
)

SEEN = Counter()
QUOTES = [Q_FINES, Q_LOAN, Q_XREF, Q_DVD, Q_LIMIT, "This sentence is not in the brief at all."]
SEVERITIES = ["critical", "critical", "high", "medium", "low"]  # biased toward scarce pools


def _try(direct_vm, call):
    """Run a call that may legitimately revert; True when it succeeded.

    Reverts are absorbed by expect_revert. Any other exception is a genuine bug and re-raised.
    """
    succeeded = False

    def wrapped():
        nonlocal succeeded
        call()
        succeeded = True

    try:
        with direct_vm.expect_revert():
            wrapped()
    except Exception:
        if not succeeded:
            raise
    return succeeded


def _fingerprint(contract, actors, bounties):
    state = {
        "accounting": contract.get_accounting(),
        "credits": [credit(contract, who) for who in actors],
        "transfers": contract.get_transfer_count(),
    }
    for publisher, bounty_id in bounties:
        state[(addr(publisher), bounty_id)] = contract.get_bounty_bundle(addr(publisher), bounty_id)
    return state


class World:
    def __init__(self, direct_vm, direct_deploy, actors, rng):
        self.vm = direct_vm
        self.rng = rng
        self.actors = actors[:12]
        self.contract = deploy(direct_vm, direct_deploy)
        self.now = NOW_TS
        self.bounties = []   # (publisher, bounty_id)
        self.specs = {}      # (publisher, bounty_id) -> list of Spec by slot
        self.counter = 0
        self.opened = 0
        self.seed_bounty()

    def seed_bounty(self):
        """Every walk starts with one roomy bounty that already holds three sealed reports, so that
        reveals, ordered triage and duplicates are always reachable inside the walk."""
        publisher = self.actors[0]
        key = (publisher, "F-seed")
        unit = 2 * 10**14
        open_bounty(self.contract, self.vm, publisher, "F-seed", unit=unit, pool=15 * unit,
                    bond=MIN_BOND, max_reports=8, seal_by=NOW_TS + 300, reveal_by=NOW_TS + 900)
        self.bounties.append(key)
        self.specs[key] = []
        for position, who in enumerate(self.actors[1:4]):
            self.counter += 1
            spec = Spec(f"s{self.counter:04d}", who, "valid_high", quote=QUOTES[position])
            deposit(self.contract, self.vm, who, MIN_BOND)
            self.vm.sender = who
            self.contract.commit_report(addr(publisher), "F-seed", spec.seal(publisher, "F-seed"))
            self.specs[key].append(spec)

    # ------------------------------------------------------------------ helpers
    def warp(self, ts):
        self.now = max(self.now, ts)
        self.vm.warp(at(self.now))

    def snapshot(self, touched=None):
        keys = self.bounties if touched is None else [touched] if touched in self.bounties else []
        return _fingerprint(self.contract, self.actors, keys)

    def attempt(self, call, touched=None):
        """Run a call that may revert. A reverted call must leave every observable value alone."""
        before = self.snapshot(touched)
        ok = _try(self.vm, call)
        if not ok:
            assert self.snapshot(touched) == before, "a reverted call changed state"
        return ok

    def phase(self, key):
        info = bounty_of(self.contract, key[0], key[1])
        if info["status"] != "open":
            return "done"
        if self.now < info["seal_by"]:
            return "seal"
        if self.now < info["reveal_by"]:
            return "reveal"
        if self.now < info["review_by"]:
            return "triage"
        return "late"

    def pick_bounty(self, phases=None):
        """Mostly a bounty in one of ``phases``; sometimes any bounty, to exercise the reverts."""
        if not self.bounties:
            return None
        if phases is not None and self.rng.random() < 0.85:
            fitting = [key for key in self.bounties if self.phase(key) in phases]
            if fitting:
                return self.rng.choice(fitting)
        return self.rng.choice(self.bounties)

    # --------------------------------------------------------------- operations
    def op_deposit(self):
        who = self.rng.choice(self.actors)
        amount = self.rng.choice([10**14, 2 * 10**14, 10**15, 5 * 10**15, 3 * 10**16])
        deposit(self.contract, self.vm, who, amount)

    def op_withdraw_credit(self):
        who = self.rng.choice(self.actors)
        self.vm.sender = who
        self.attempt(lambda: self.contract.withdraw_credit())

    def op_open(self):
        if self.opened >= 4:
            return
        publisher = self.rng.choice(self.actors[:3])
        unit = self.rng.choice([2 * 10**14, 2 * 10**14, 10**14 + 7, 10**13])
        pool = 15 * unit * self.rng.choice([1, 1, 1, 2]) + self.rng.choice([0, 0, 11])
        bond = min(self.rng.choice([MIN_BOND, MIN_BOND, 2 * 10**14]), pool)
        bounty_id = f"F-{self.opened}"
        seal_by = self.now + self.rng.choice([600, 3600])
        reveal_by = seal_by + self.rng.choice([600, 3600])
        if self.rng.random() < 0.7:
            deposit(self.contract, self.vm, publisher, pool)
        self.vm.sender = publisher
        key = (publisher, bounty_id)

        def call():
            self.contract.open_bounty(bounty_id, "Fuzz bounty", "Find flaws.", BRIEF_URL, BRIEF_HASH,
                                      len(BRIEF), unit, pool, bond, self.rng.choice([2, 4, 8, 16]),
                                      seal_by, reveal_by)

        if self.attempt(call):
            self.bounties.append(key)
            self.specs[key] = []
            self.opened += 1

    def op_commit(self):
        key = self.pick_bounty({"seal"})
        if key is None:
            return
        publisher, bounty_id = key
        who = self.rng.choice(self.actors)
        info = bounty_of(self.contract, publisher, bounty_id)
        if self.rng.random() < 0.8:
            deposit(self.contract, self.vm, who, info["bond_wei"])
        prior = sum(1 for s in self.specs[key] if s.who == who)
        ordinal = prior if self.rng.random() < 0.9 else prior + 1
        self.counter += 1
        spec = Spec(f"s{self.counter:04d}", who, "valid_high", quote=self.rng.choice(QUOTES),
                    ordinal=ordinal)
        self.vm.sender = who
        if self.attempt(lambda: self.contract.commit_report(addr(publisher), bounty_id,
                                                           spec.seal(publisher, bounty_id)), key):
            spec.reveal = self.rng.random() < 0.8
            self.specs[key].append(spec)

    def op_withdraw_report(self):
        key = self.pick_bounty({"seal"})
        if key is None or not self.specs[key]:
            return
        publisher, bounty_id = key
        index = self.rng.randrange(len(self.specs[key]))
        spec = self.specs[key][index]
        self.vm.sender = spec.who if self.rng.random() < 0.9 else self.rng.choice(self.actors)
        if self.attempt(lambda: self.contract.withdraw_report(addr(publisher), bounty_id, index), key):
            spec.reveal = False

    def op_reveal(self):
        key = self.pick_bounty({"reveal"})
        if key is None or not self.specs[key]:
            return
        publisher, bounty_id = key
        wanted = [i for i, spec in enumerate(self.specs[key]) if spec.reveal]
        index = self.rng.choice(wanted) if wanted and self.rng.random() < 0.9 \
            else self.rng.randrange(len(self.specs[key]))
        spec = self.specs[key][index]
        salt = spec.salt if self.rng.random() < 0.95 else "w" * 30
        self.vm.sender = spec.who
        self.attempt(lambda: self.contract.reveal_report(addr(publisher), bounty_id, index,
                                                         spec.quote, spec.claim, salt), key)

    def op_mirror(self):
        key = self.pick_bounty()
        if key is None:
            return
        publisher, bounty_id = key
        text = BRIEF.decode() if self.rng.random() < 0.7 else BRIEF.decode() + "x"
        self.vm.sender = self.rng.choice(self.actors)
        self.attempt(lambda: self.contract.mirror_brief(addr(publisher), bounty_id, text), key)

    def _random_verdict(self, key, index):
        roll = self.rng.random()
        roots = [i for i in range(index)
                 if report_of(self.contract, key[0], i, key[1])["status"] == "valid"]
        if not roots and roll < 0.68 and self.rng.random() < 0.85:
            roll = 0.0  # build a root first so that later reports have something to duplicate
        elif roots and self.rng.random() < 0.45:
            roll = 0.55  # with a root available, duplicates are the interesting case
        if roll < 0.5:
            return finding(severity=self.rng.choice(SEVERITIES))
        if roll < 0.68:
            target = self.rng.choice(roots) if roots and self.rng.random() < 0.8 else self.rng.randrange(0, 20)
            return finding(duplicate_of=target, severity="none")
        if roll < 0.78:
            return finding("invalid", "none")
        if roll < 0.83:
            return finding(attempt="yes")
        if roll < 0.90:
            return finding("unclear", "none")
        if roll < 0.95:
            return finding(confidence=self.rng.choice([0, 50, 79]))
        return {"verdict": "valid"}  # malformed

    def op_triage(self):
        key = self.pick_bounty({"triage"})
        if key is None:
            return
        publisher, bounty_id = key
        queue = self.contract.get_triage_queue(addr(publisher), bounty_id)
        index = queue["next_index"] if queue["next_index"] >= 0 and self.rng.random() < 0.97 \
            else self.rng.randrange(0, max(1, queue["report_count"]))
        self.vm.clear_mocks()
        revealed = [s for s in self.specs[key]]
        for position, spec in enumerate(revealed):
            spec.verdict = self._random_verdict(key, position) if position == index else spec.verdict
        serve(self.vm, revealed)
        if self.rng.random() < 0.07:
            self.vm.mock_web(BRIEF_URL, {"status": 503, "body": b""})
        self.vm.sender = self.rng.choice(self.actors)
        self.attempt(lambda: self.contract.triage_report(addr(publisher), bounty_id, index), key)

    def op_finalize(self):
        key = self.pick_bounty({"triage", "late"})
        if key is None:
            return
        publisher, bounty_id = key
        self.vm.sender = self.rng.choice(self.actors)
        self.attempt(lambda: self.contract.finalize_bounty(addr(publisher), bounty_id), key)

    def op_cancel(self):
        key = self.pick_bounty()
        if key is None:
            return
        publisher, bounty_id = key
        self.vm.sender = publisher if self.rng.random() < 0.9 else self.rng.choice(self.actors)
        self.attempt(lambda: self.contract.cancel_bounty(bounty_id), key)

    def op_warp(self):
        deadlines = []
        for publisher, bounty_id in self.bounties:
            info = bounty_of(self.contract, publisher, bounty_id)
            deadlines += [info["seal_by"], info["reveal_by"], info["review_by"]]
        later = sorted(d for d in deadlines if d > self.now)
        roll = self.rng.random()
        if later and roll < 0.10:
            self.warp(later[0] + self.rng.choice([-1, 0, 0, 1]))
        elif later and roll < 0.16:
            self.warp(self.rng.choice(later) + self.rng.choice([-1, 0, 1]))
        else:
            self.warp(self.now + self.rng.choice([5, 30, 61, 130, 300, 600]))

    OPS = [
        (3, "op_deposit"), (1, "op_withdraw_credit"), (2, "op_open"), (11, "op_commit"),
        (1, "op_withdraw_report"), (10, "op_reveal"), (1, "op_mirror"), (10, "op_triage"),
        (2, "op_finalize"), (1, "op_cancel"), (8, "op_warp"),
    ]

    def step(self):
        if not self.bounties and self.rng.random() < 0.6:
            self.op_open()
            return
        names = [name for weight, name in self.OPS for _ in range(weight)]
        getattr(self, self.rng.choice(names))()

    def invariants(self):
        check_books(self.contract, self.actors, self.bounties)
        for publisher, bounty_id in self.bounties:
            bundle = self.contract.get_bounty_bundle(addr(publisher), bounty_id)
            bounty, reports, plan = bundle["bounty"], bundle["reports"], bundle["plan"]
            assert plan["paid_wei"] + plan["leftover_wei"] == plan["payable_wei"]
            assert plan["paid_wei"] <= plan["payable_wei"]
            assert plan["payable_wei"] == bounty["pool_wei"] + plan["forfeited_wei"]
            if not plan["scaled"]:
                assert plan["paid_wei"] == plan["nominal_total_wei"]
            valid = [r for r in reports if r["status"] == "valid"]
            assert all(r["severity"] in WEIGHTS for r in valid)
            for report in reports:
                if report["status"] == "duplicate":
                    root = reports[report["duplicate_of"]]
                    assert report["duplicate_of"] < report["index"] and root["status"] == "valid"
                    assert report["severity"] == root["severity"]
                if report["status"] in ("valid", "duplicate", "invalid", "rejected"):
                    assert report["attempts"] >= 0 and report["review_calls"] >= 1
            for report in reports:
                SEEN["report:" + report["status"]] += 1
            SEEN["bounty:" + bounty["status"] + ":" + bounty["settlement"]] += 1
            SEEN["scaled"] += int(plan["scaled"] and bounty["status"] == "finalized")
            SEEN["mirrored"] += int(bounty["brief_mirrored"])
            if bounty["status"] == "finalized":
                assert bounty["paid_wei"] == sum(r["payout_wei"] for r in reports)
                assert bounty["paid_wei"] + bounty["returned_wei"] == plan["payable_wei"]
                assert all(r["status"] != "revealed" for r in reports)


@pytest.mark.parametrize("seed", range(14))
def test_random_walks_conserve_value_and_reverts_change_nothing(
    direct_vm, direct_deploy, actors, seed
):
    world = World(direct_vm, direct_deploy, actors, random.Random(seed))
    for step in range(160):
        world.step()
        if step % 3 == 0:
            world.invariants()
    # Drain: finalize everything that can be finalized, then withdraw every credit.
    world.warp(NOW_TS + 40 * 24 * 3600)
    for publisher, bounty_id in list(world.bounties):
        if bounty_of(world.contract, publisher, bounty_id)["status"] == "open":
            direct_vm.sender = world.actors[11]
            assert _try(direct_vm, lambda: world.contract.finalize_bounty(addr(publisher), bounty_id))
            assert bounty_of(world.contract, publisher, bounty_id)["status"] == "finalized"
    world.invariants()
    for who in world.actors:
        direct_vm.sender = who
        if credit(world.contract, who):
            world.contract.withdraw_credit()
    accounting = world.contract.get_accounting()
    assert accounting["total_credits"] == 0
    assert accounting["total_locked_pools"] == 0 and accounting["total_locked_bonds"] == 0
    assert accounting["total_deposited"] == accounting["total_withdrawn"]
    assert accounting["conserved"]


def test_the_random_walks_reached_every_interesting_state():
    """Guards the fuzzer itself: a walk that never reaches a state proves nothing about it."""
    if not SEEN:
        pytest.skip("run together with the random walks")
    for label in ("report:valid", "report:duplicate", "report:invalid", "report:rejected",
                  "report:unscreened", "report:committed", "report:withdrawn", "report:revealed",
                  "bounty:finalized:paid_unique_findings",
                  "bounty:finalized:no_valid_finding_pool_returned",
                  "bounty:cancelled:cancelled_before_any_report", "scaled", "mirrored"):
        assert SEEN[label] > 0, f"the random walks never reached {label}: {dict(SEEN)}"
