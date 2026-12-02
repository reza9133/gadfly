# Deployment

## Status

| Item | Value |
| --- | --- |
| Network | GenLayer Studionet (`https://studio.genlayer.com/api`, chain id `61999`) |
| Contract | `contracts/gadfly.py`, version 1.0.0 |
| GenVM runner | `v0.6.0-rc16` (header `# v0.4.0`) |
| Deployed address | [`0x593dfe073Db1cB89503ee8Ab734B82E652Dc599A`](https://explorer-studio.genlayer.com/address/0x593dfe073Db1cB89503ee8Ab734B82E652Dc599A) |
| Live end-to-end report | [`reports/live-e2e-20261202T161248Z.md`](../reports/live-e2e-20261202T161248Z.md) (146/146 checks passed) |

## Before you deploy

```bash
pip install -r requirements.txt
export GENVM_VERSION=v0.6.0-rc16
python scripts/preflight.py --write-schema
```

The gate checks the source rules, lint, the generated ABI and every Direct Mode test, and prints
the SHA-256 of the exact source that would be deployed.

## Deploy and verify in one command (recommended)

From a GitHub Codespace on a pushed commit (the live fixture is served from GitHub):

```bash
scripts/run_live_e2e.sh --deploy
```

This runs the gate, deploys with Consensus v0.6 fees, checks the deployment's leader receipt (a
deploy that finished with an error is fatal), runs both live bounties, and commits the report. The
deployed address is printed and written to the report.

To deploy without running the scenario, deploy through the genlayer-py client in
`scripts/live_e2e.py` (`GenLayerChain.deploy`) or the `genlayer` CLI (>= 0.40.0, which supports
`--fee-profile` on `deploy` and `write`). Studio v0.123 rejects any deploy or write without `fees`.

## After deploying

1. Put the address in the table above and in your frontend configuration.
2. Run a read-only check: `python scripts/live_e2e.py --address 0x... --check-only`.
3. Run the full scenario against it: `scripts/run_live_e2e.sh --address 0x...`.

## Operating notes

* A bounty's brief must stay reachable over HTTPS until it is mirrored. Mirror it on chain as soon
  as the bounty is open if you do not control the hosting: `mirror_brief(publisher, bounty_id, text)`.
* Windows: at least 2 minutes each; sealing may end up to 30 days out; reveal lasts up to 7 days;
  triage and finalization follow for 3 days.
* Studionet allows about 60 requests per minute per IP and enforces strict nonce order. The live
  runner paces itself; do not run several runners from one IP at once.
* Frontends should wait for a transaction to be **finalized** before showing its effect, and show
  `list_transfers` next to a withdrawal.
