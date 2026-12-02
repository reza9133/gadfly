# Gadfly

**Sealed-report errata bounties, judged by GenLayer validators.**

Gadfly is a standalone GenLayer Intelligent Contract. A publisher escrows a reward pool and pins a
*brief* by SHA-256: one document that holds the bounty rules (scope and severity levels) and the
document under review. Reporters post a bond and **seal** a report, a verbatim *quote* from the
brief plus a *claim* about what is wrong with it. After sealing closes they **reveal**. Validators
then **triage the reports one at a time, in the order they were sealed**: is the quoted text really
in the brief, is the claim a real and in-scope flaw, how severe is it under the brief's own rubric,
and **is it the same flaw an earlier report already claimed?** Deterministic code, never model
prose, turns those bounded verdicts into payouts.

The name is the Socratic gadfly: the one who stings a city into examining itself.

| | |
| --- | --- |
| Network | GenLayer **Studionet** (Studio v0.123, Consensus v0.6, chain id `61999`) |
| GenVM | v0.4, runner `v0.6.0-rc16`, header `# v0.4.0` |
| Contract | [`contracts/gadfly.py`](contracts/gadfly.py), a single contract, version 1.0.0 |
| Tooling pins | `genlayer-py==0.19.0`, `genlayer-test==0.30.0`, `genvm-linter==0.11.0` |
| Status | Offline release gate passes. **Not deployed yet**: see [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md). The model prompt has been exercised only with mocked answers; the live run is its first real test |

## Why this needs GenLayer

A deterministic contract can hash, compare and count. It cannot tell whether two differently worded
reports describe the *same* flaw, whether a claim about a document is actually true, or whether a
report is quietly trying to instruct its judge. Those are the judgments a bounty program pays
people to make, and Gadfly hands exactly those, and only those, to the validators:

* **Semantic de-duplication.** Report 3 is judged against the reports already accepted ahead of it.
  "Fines start on day 15" and "the 21-day loan cannot be reconciled with the fine rule", quoting
  two different sentences, are one flaw; a report that merely touches the same passage is not.
* **Verification against pinned text.** The brief is fetched by every validator and checked
  against its committed hash. Before any model is asked, the quote must appear *verbatim* in it, so
  invented evidence never reaches a model.
* **Injection resistance.** A report that tries to address the judge is detected by the same call
  and forfeits its bond. Every quoted text sits between delimiters carrying a tag that no quoted
  text can predict.
* **The Equivalence Principle, done narrowly.** Validators re-run the whole observation and must
  reproduce the leader's *decisive fields* (outcome, severity, duplicate target); prose and exact
  confidence are metadata.

## Lifecycle

```
publisher                    reporters                         anyone
─────────                    ─────────                         ──────
deposit_credit
open_bounty ──────────────►  deposit_credit
  (pool escrowed,            commit_report   ─ seal: hash of (quote, claim, salt) + bond locked
   brief pinned by hash)     withdraw_report ─ optional, until the sealing deadline
        │  sealing deadline ─────────────────────────────────────────────────────────────
        │                    reveal_report   ─ text goes on chain, commitment recomputed
        │  reveal deadline ──────────────────────────────────────────────────────────────
        │                                                        triage_report (slot 0, 1, 2 ...)
        │                                                          quote anchored? → model asked →
        │                                                          valid | duplicate | invalid |
        │                                                          injection | inconclusive
        │                                                        mirror_brief (optional, any time)
        │                                                        finalize_bounty
        ▼                                                          (internal credits only)
withdraw_credit              withdraw_credit
```

1. **Open.** The publisher spends credit to lock a pool and declares `unit_wei` (the price of one
   *low* finding), the reporter `bond_wei`, a capacity (at most 16 reports), and the sealing and
   reveal deadlines.
2. **Seal.** A reporter locks the bond and stores only a commitment. A reporter may seal at most
   3 reports per bounty. The publisher cannot report on their own bounty.
3. **Reveal.** The quote (12–280 chars) and claim (20–700 chars) are stored on chain after the
   contract recomputes the commitment. A report that is not revealed forfeits its bond.
4. **Triage.** Anyone may call `triage_report` for the *next* revealed report. Reports are judged
   strictly in sealing order, and each is shown the reports already accepted ahead of it.
5. **Finalize.** Anyone may call `finalize_bounty` once every revealed report is settled (or three
   days after the reveal deadline). It credits an internal ledger, it never transfers.
6. **Withdraw.** Each party withdraws only their own credit, in one transfer.

## The brief

One file, at most **12,000 bytes**, hosted at a public HTTPS address and pinned by its SHA-256. It
holds two parts, in whatever words the publisher likes: the *bounty rules* (what is in scope, and
what *low*, *medium*, *high* and *critical* mean) and the *document under review*.
[`fixtures/live/brief.md`](fixtures/live/brief.md) is a complete example with two planted flaws.

Hosting can never be used to dodge payment. **Anyone who holds the brief may mirror it on chain**
(`mirror_brief`, checked byte-for-byte against the committed hash and declared size). Once mirrored
the validators read the on-chain copy and no longer need the web. While the hosted copy is missing
or altered, triage reports a *brief fault*, which is free for reporters and never spends their
budget.

## Money

| Event | Result |
| --- | --- |
| Valid, unique finding | Paid `unit × weight`: low 1, medium 3, high 7, critical 15. Bond refunded. |
| Duplicate of an earlier accepted report | **Paid nothing.** Bond refunded. |
| Invalid verdict | Bond **forfeited**. |
| Quote not in the brief, or the report instructs the judge | Bond **forfeited**. |
| Sealed but never revealed | Bond **forfeited**. |
| Inconclusive, or never triaged before the review deadline | Bond refunded, nothing paid. |
| Withdrawn before the sealing deadline | Bond refunded. |

Forfeited bonds join the pool (`payable = pool + forfeited`). If the nominal rewards exceed it,
every reward is scaled pro rata (integer division, rounding dust returns to the publisher).
Whatever is not paid goes back to the publisher. The pool must be at least `15 × unit`, so one
critical finding can always be paid in full.

Duplicates are deliberately paid nothing: a duplicate bonus would let one reporter multiply a
single finding through extra addresses. First sealed, first credited.

Every wei is accounted for. `get_accounting` exposes `deposited - withdrawn == credits + locked
pools + locked bonds` (`conserved`) and contract solvency, and a randomized test checks it after
every step of hundreds of random runs. Every outgoing transfer is also appended to an on-chain
log (`list_transfers`).

## What the validators decide

For each report the leader (and every validator, independently) does the following.

1. **Brief.** Use the on-chain mirror if there is one, else fetch the URL and check the SHA-256.
   Any problem is a *brief fault* (retryable, free for the reporter).
2. **Quote anchoring (deterministic).** The normalised quote must appear in the normalised brief,
   or the report is rejected without any model call.
3. **One model call** returns strict JSON:
   `verdict` (`valid`/`invalid`/`unclear`), `severity`, `duplicate_of` (an accepted report number
   or `-1`), `instruction_attempt` (`yes`/`no`/`unclear`), `confidence` (0–100), `rationale`.
4. **Deterministic decision** from those fields:

| Condition (checked in this order) | Outcome |
| --- | --- |
| `confidence < 80` | inconclusive |
| `instruction_attempt == yes` | rejected (injection) |
| `verdict == invalid` | invalid |
| `verdict == valid`, `instruction_attempt == no`, `duplicate_of != -1` | duplicate of that report |
| `verdict == valid`, `instruction_attempt == no` | valid, with the stated severity |
| anything else | inconclusive |

A malformed answer is not a verdict; it is a charged failure. A duplicate must point at an
*accepted, unique* earlier report, never at another duplicate or a rejected report.

**Equivalence.** Validators agree only on the decisive fields: the same outcome; for *valid*, the
same severity; for *duplicate*, the same target; for a quote rejection, the same reason; for
failures, the same class (a brief fault costs the reporter nothing, any other failure spends
budget, so the two are never confused). A leader's result that is not internally consistent, for
example an outcome that does not follow from its own analysis, is never confirmed.

**Budget.** Each report gets at most 8 triage calls and 3 inconclusive assessments, with a
cooldown that doubles from 60 s to 1 h. The first decisive verdict is final.

## Public interface

Writes: `deposit_credit` (payable), `withdraw_credit`, `open_bounty`, `cancel_bounty`,
`mirror_brief`, `commit_report`, `withdraw_report`, `reveal_report`, `triage_report`,
`finalize_bounty`.

Reads: `get_info`, `get_accounting`, `get_available_credit`, `get_bounty`, `get_report`,
`get_triage_queue`, `get_payout_plan` (a projection while open, the final record afterwards),
`get_bounty_bundle` (a whole bounty page in one call), `get_brief_mirror`, `get_bounty_count`,
`list_bounties`, `get_transfer_count`, `list_transfers`, `get_standing`.

All arguments are plain strings and integers. The ABI is generated into
[`artifacts/gadfly.abi.json`](artifacts/gadfly.abi.json).

## Sealing a report from the command line

The commitment must be computed locally; never send a sealed quote and claim to a remote service
before the reveal window.

```bash
python scripts/gadfly_tools.py hash fixtures/live/brief.md          # sha256 + byte size for open_bounty
python scripts/gadfly_tools.py check-quote fixtures/live/brief.md --quote "A DVD may be borrowed for 7 days."
python scripts/gadfly_tools.py commit --publisher 0xPublisher --bounty-id BOUNTY-1 \
    --reporter 0xYou --ordinal 0 --quote "..." --claim "..."          # prints the commitment and a fresh salt
```

`--ordinal` is the number of reports you have already sealed in that bounty (0 for the first). Keep
the salt secret until the reveal window.

## Known limits

Read these before relying on Gadfly.

* **Model judgment is bounded, not infallible.** A wrong *invalid* verdict forfeits a bond and is
  final. The brief's rubric is the main lever: the sharper its definitions, the fewer borderline
  calls.
* **Addresses are not identities.** A determined attacker can use many addresses. The costs are a
  refundable bond, gas, and one of at most 16 slots. Duplicates earning nothing removes the
  profit from splitting a finding, not the ability to fill slots.
* **Reveals are public.** After the reveal window every report is readable on chain. Do not run a
  bounty on text whose flaws must stay secret.
* **A hostile brief is visible before anyone seals.** The publisher controls the rules, and
  reporters can read them first. Reporters should not seal against a brief they do not trust.
* **Accepted reports are shown to the judge of later reports.** They passed the same screening, but
  they remain untrusted quoted data, fenced and neutralised like everything else.
* **Vague umbrella reports** ("this document has contradictions") are judged *invalid*, and an
  accepted report that is only vague is not a duplicate target for a specific later one. Both are
  prompt rules enforced by validators, not by code.
* **Withdrawals cannot be confirmed on chain.** `withdraw_credit` clears the credit and emits one
  native transfer; the contract cannot observe delivery. Frontends should wait for the
  transaction to be *finalized* and show the transfer log.
* **No appeals.** Re-judging a verdict after the fact would change which later reports are
  duplicates. It is left out on purpose.

## Develop and test

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
export GENVM_VERSION=v0.6.0-rc16
python scripts/preflight.py            # lint, GenVM v0.4 source rules, ABI schema, every test
python -m pytest tests/direct -q       # the tests alone
python scripts/mutation_check.py       # optional: break the contract 55 ways, every one must be caught
```

The Direct Mode suite runs the unmodified contract against the pinned `v0.6.0-rc16` runner with
mocked web and model. It covers input validation, the full lifecycle, the equivalence rules,
payout arithmetic, prompt fencing, calldata encodability of everything that crosses the contract
boundary, the live-runner rehearsal, and a stateful random walk that asserts value conservation
and that every reverted call changes nothing.

`genvm-linter==0.11.0` can run `lint` on v0.4 contracts but cannot unpack the `.zip` runners, so
`validate` and `schema` are replaced by [`scripts/abi_schema.py`](scripts/abi_schema.py), which
loads the exact runner's SDK and generates the ABI.

## Live end-to-end run on Studionet

[`scripts/live_e2e.py`](scripts/live_e2e.py) drives two complete bounties through real validators
and a real model, then writes a Markdown and JSON report with a transfer manifest.

* **Main bounty, seven reporters.** A real high flaw (valid), the same flaw quoted from another
  section and worded differently (duplicate), a different real low flaw (valid), a confident wrong
  claim (invalid), a report that tries to instruct the judge (rejected), a reporter who never
  reveals (forfeited), and a quote that is nowhere in the brief (rejected without a model call).
* **Mirror bounty, one reporter.** The brief is committed by hash but hosted nowhere (HTTP 404).
  Triage reports a brief fault without charging the reporter, a stranger mirrors the brief on
  chain, and triage then succeeds with no web access.
* **Checks.** Payouts, refunds, forfeits and leftovers are compared with an independent
  re-computation from the observed report states, so they must hold whatever the model decided;
  the model's own judgment is reported separately as *model judgment* checks. Withdrawals are
  verified net of the Consensus v0.6 transaction fee, and each appears in the on-chain transfer log.

In a GitHub Codespace (the devcontainer installs the pinned tooling):

```bash
git add -A && git commit -m "Gadfly" && git push      # the fixture must be served from GitHub
scripts/run_live_e2e.sh --deploy                      # gate, deploy, run (~70 minutes), commit the report
# or, against a contract you already deployed:
scripts/run_live_e2e.sh --address 0xYourGadfly
```

The runner derives a commit-pinned `raw.githubusercontent.com` URL, refuses to start unless it
serves exactly the local bytes (and the offline address is genuinely missing), funds throwaway
accounts, and waits out the real windows. Test keys live in `.live/` and are git-ignored.

## Studio v0.123 notes

* Every `deploy` and `write` needs estimated `fees`. The runner uses
  `client.estimate_transaction_fees_for_write(...)` for writes (falling back to
  `estimate_transaction_fees()`), and `estimate_transaction_fees()` for deploys, and gives every
  account a 1 GEN fee buffer. A caller withdrawing credit pays that fee from its native balance,
  so the check is `gained == credit - net_fee`.
* The source header is `# v0.4.0` with the `py-genlayer:kzybg95...` runner. The legacy v0.2 hash
  is rejected with `invalid_contract malformed_runner`, and the release gate fails if it appears.
* GenVM v0.4 changes honoured: `gl.vm.run_nondet(leader, validator)`, no `@gl.public` on dunder
  methods, no `__receive__` (a named payable method instead).
* The runner paces RPC calls (at least 1.5 s apart), retries transient `429/502/503/504` with
  back-off, and never sends a second transaction from an account before the first is submitted.

## Repository layout

```
contracts/gadfly.py            the Intelligent Contract
scripts/preflight.py           release gate
scripts/abi_schema.py          ABI generation against the pinned runner
scripts/gadfly_tools.py        client helpers: hash, quote check, commitment
scripts/mutation_check.py      deliberately broken contract variants; every one must fail a test
scripts/live_e2e.py            live end-to-end runner and report writer
scripts/run_live_e2e.sh        one command for a Codespace
fixtures/live/brief.md         the brief used by the live run
tests/direct/                  Direct Mode tests
artifacts/gadfly.abi.json      generated ABI
docs/DESIGN.md                 design decisions and threat model
docs/DEPLOYMENT.md             deployment record and steps
```
