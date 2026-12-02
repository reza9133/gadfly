# Gadfly design notes

This document records why Gadfly works the way it does, what it defends against, and what it does
not. The README says *what* the contract does; this says *why*.

## 1. What the contract is responsible for

| Concern | Who decides | Mechanism |
| --- | --- | --- |
| Who sealed what, and when | the contract | hash commitment, slot index, ledger |
| Is the quote in the pinned brief | the contract (inside each validator) | deterministic substring check |
| Is the claim a real, in-scope flaw; how severe | validators | one bounded model call |
| Is it the same flaw as an earlier report | validators | the same call, against accepted reports |
| Did the report try to instruct the judge | validators | the same call |
| How much is paid, refunded, forfeited | the contract | pure function of stored statuses |

Everything that needs language understanding goes to the validators, and everything that touches
money is arithmetic on the validators' bounded answers. No model text is ever parsed for amounts,
addresses or instructions.

## 2. Decisions

### Sealed reports (commit, then reveal)
A public report would let a competitor copy it into an earlier slot. Sealing hides the content
until sealing is over. The commitment is a length-prefixed SHA-256 over: domain tag, bounty key,
reporter address, the reporter's own ordinal, quote, claim and salt.

* The **reporter address** stops a copied hash from being revealed by someone else.
* The **bounty key** stops a hash from being replayed in another bounty.
* The **ordinal** (how many reports this reporter had already sealed here) stops one sealed hash
  from being used for two slots.
* Text is normalised before hashing (invisible and control characters removed, whitespace
  collapsed) so that what is hashed is exactly what is stored and what the model reads.

### Triage in sealing order
Each report is judged against the reports *accepted ahead of it*. That gives de-duplication a
deterministic definition ("not the same as anything accepted before me") and makes each model call
a small, bounded decision. It also makes the prompt fence sound: a report is committed before any
later report exists, so no earlier text can contain a tag derived from a later commitment.

The cost is head-of-line blocking: one report that keeps failing delays those behind it. That is
bounded by the per-report budget (8 calls, 3 inconclusive assessments, cooldown up to 1 h) and by
the three-day review window, after which everything unfinished is refunded as *unscreened*.

### Quote anchoring before any model call
A report must quote text that exists in the pinned brief. This is checked deterministically in
every validator before the model is asked. It removes invented evidence, gives the model a precise
location, and makes a whole class of rejections free of model variance. The check is
case-sensitive and ignores only whitespace and invisible characters. A quote that spans a line
break matches.

### Duplicates earn nothing
Partial credit for duplicates sounds fair but is a sybil subsidy: one finder could multiply one
finding by filing it from several addresses. With zero duplicate pay, splitting a finding gains
nothing. Honest duplicates get their bond back, which is the fair minimum.

### Forfeited bonds enlarge the payable pool
Forfeits join `pool` rather than going to the publisher outright. The publisher then gains from
invalid reports only through the unspent remainder they would have received anyway, and honest
finders gain when the pool is short. Nothing is ever paid to an address that did not earn it.

### One decisive verdict, no appeals
A verdict that could be re-opened would change which later reports count as duplicates. The first
decisive consensus verdict for a report is final. Inconclusive answers can be retried within a
small budget, so a single unlucky roll is not final either.

### Brief faults are the publisher's, not the reporter's
If the hosted brief is missing, altered or oversized, the reporter is not at fault, so the call
spends none of their budget (only a fixed 60 s cooldown applies). Because a publisher could
otherwise take the brief down to stall or dodge a bounty, **anyone** may mirror the brief on chain
at any time. The mirror is verified against the committed hash *and* the declared size, and the
size is capped at 12,000 bytes at opening time, so every bounty is mirrorable. After mirroring, no
validator touches the web for that bounty.

### Failure classes in the equivalence rule
A brief fault is free for the reporter and any other failure spends budget. If validators treated
all failures as equal, a dishonest leader could mislabel one as the other to waste a reporter's
budget. So two failures are equivalent only if they are in the same class.

### Settlement credits a ledger; it never transfers
`finalize_bounty` only credits internal balances, so no recipient can block or partially fail it.
Each party withdraws their own credit in one transfer. Every withdrawal is appended to an on-chain
transfer log with a sequence number so a UI can show a manifest, and the ledger exposes
`deposited - withdrawn == credits + locked pools + locked bonds`. The contract cannot observe
delivery of a transfer, so frontends should wait for the withdrawal transaction to be finalized.

## 3. Prompt-injection posture

* Every untrusted text (title, summary, brief, accepted reports, the report) is quoted between
  `BEGIN_UNTRUSTED_*#tag` and `END_UNTRUSTED_*#tag` lines. The tag is derived from the brief hash
  and the commitment of the report under triage. The report cannot print it (it contains the
  report), and neither can the brief or any earlier report (both were fixed before this
  commitment existed).
* Any text that looks like a delimiter is rewritten before it reaches the model.
* Invisible and bidirectional-control characters are stripped.
* The model is told that instructions inside quoted text are data, and is asked to report
  attempts to instruct it. A confident attempt forfeits the reporter's bond.
* Model output is never trusted structurally: it must be a JSON object with the exact decisive
  fields, a duplicate pointer must name an accepted earlier report, and the outcome is recomputed
  by code. A forged leader result whose outcome disagrees with its own analysis is rejected.

Prompt rules are not code. A model can be wrong, and the first decisive verdict is final. The
brief's rubric is the best defence against borderline calls.

## 4. Threat model

| Threat | Response |
| --- | --- |
| Copying a sealed report | Reporter address is inside the commitment. |
| Re-using one hash for two slots | Ordinal is inside the commitment. |
| Inventing evidence | Quote must appear verbatim in the pinned brief. |
| Instructing the judge | Detection plus forfeiture; fenced, neutralised, tagged prompt. |
| Vague umbrella report that blocks specific later ones | Invalid unless specific; a vague accepted report is not a duplicate target. |
| Under-describing a severe flaw to block a later one | Severity is the rubric's severity of the *flaw*, not of the claim's wording. |
| Splitting one flaw across reports or addresses | Duplicates earn nothing. |
| Publisher takes the brief down | Permissionless on-chain mirror. |
| Publisher swaps the brief | Every fetch is checked against the committed hash. |
| Leader lies about a verdict | Validators recompute everything and compare decisive fields. |
| Leader mislabels a failure to burn budget | Failure classes must match. |
| A recipient blocks settlement | Settlement only credits a ledger. |
| Drained or double-spent funds | One ledger; conservation checked after every step of randomized runs. |
| Slot exhaustion by one address | At most 3 reports per address; at most 16 slots. Sybils can still fill slots. |

Not defended: a determined sybil attacker filling all slots; a publisher who writes a brief that is
hostile to reporters (reporters can read it before sealing); model error; secrecy after reveal.

## 5. Testing strategy

* **Mocked-world tests** pin every rule above to an exact assertion.
* **Mutation checks** (`scripts/mutation_check.py`): deliberately broken copies of the contract
  (off-by-one windows, a missing forfeit, a skipped hash check, an unchecked duplicate pointer,
  and so on) must each be caught by at least one test. The first full campaign of 56 mutants found
  two that no test noticed: a boundary case of the pro-rata rule (rewards exactly equal to the
  payable pool), which now has its own test, and a stored triage cursor that was a pure
  optimisation with no observable effect, which was removed.
* **Randomized stateful runs** apply random sequences of every public operation, keep the
  ledger invariant true after each step, and verify that a reverted call changes no observable
  value. A coverage guard fails the suite if the random runs never reach duplicates, scaled
  payouts, mirrors, rejections and so on, so a weak fuzzer cannot pass silently.
* **Calldata tests** encode every view result and every leader result with the real calldata
  encoder, because Direct Mode does not and a tuple or non-string key would otherwise fail only on a
  live network.
* **Live-runner rehearsal** drives the unmodified live script against the real contract in Direct
  Mode, with simulated 40-second transactions, so the deadline margins and every check are
  exercised before an hour-long live run.
