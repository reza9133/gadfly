"""Mutation check: deliberately break the contract in one place at a time; a test must notice.

Each entry below replaces one exact fragment of contracts/gadfly.py with a plausible bug (an
off-by-one window, a missing forfeit, a skipped hash check, an unchecked duplicate pointer ...) and
runs the fast part of the Direct Mode suite. A *SURVIVED* mutant means no test would have caught
that bug. The contract file is restored afterwards (a copy is kept in .gadfly.py.orig while it
runs, so an interrupted run can be repaired with: cp .gadfly.py.orig contracts/gadfly.py).

    GENVM_VERSION=v0.6.0-rc16 python scripts/mutation_check.py            # every mutant (~25 min)
    GENVM_VERSION=v0.6.0-rc16 python scripts/mutation_check.py quote_unanchored dup_never

A mutant whose fragment no longer occurs exactly once is reported as SKIP: update it when the
contract changes.
"""
import os, shutil, subprocess, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH = f"{ROOT}/contracts/gadfly.py"
ORIG = os.path.join(ROOT, ".gadfly.py.orig")
TESTS = ["tests/direct/test_lifecycle.py", "tests/direct/test_reports.py", "tests/direct/test_triage.py",
         "tests/direct/test_settlement.py", "tests/direct/test_validator.py", "tests/direct/test_prompt.py",
         "tests/direct/test_calldata.py"]
M = [
 ("conf_inclusive", 'if analysis["confidence"] < MIN_CONFIDENCE:', 'if analysis["confidence"] <= MIN_CONFIDENCE:'),
 ("injection_ignored", 'if analysis["instruction_attempt"] == "yes":\n        return INJECTION', 'if analysis["instruction_attempt"] == "never":\n        return INJECTION'),
 ("dup_never", 'return DUPLICATE if analysis["duplicate_of"] != -1 else VALID', 'return VALID'),
 ("valid_needs_no_attempt", 'if analysis["verdict"] == "valid" and analysis["instruction_attempt"] == "no":', 'if analysis["verdict"] == "valid":'),
 ("invalid_not_forfeited", 'elif status in (COMMITTED, INVALID, REJECTED):\n            forfeit = bond', 'elif status in (COMMITTED, REJECTED):\n            forfeit = bond'),
 ("rejected_not_forfeited", 'elif status in (COMMITTED, INVALID, REJECTED):\n            forfeit = bond', 'elif status in (COMMITTED, INVALID):\n            forfeit = bond'),
 ("unrevealed_not_forfeited", 'elif status in (COMMITTED, INVALID, REJECTED):\n            forfeit = bond', 'elif status in (INVALID, REJECTED):\n            forfeit = bond'),
 ("scaled_ge", 'scaled = nominal_total > payable', 'scaled = nominal_total >= payable'),
 ("payable_no_forfeits", 'payable = pool + forfeited', 'payable = pool'),
 ("weight_off", 'nominal = unit * SEVERITY_WEIGHTS[str(report.severity)]', 'nominal = unit * (SEVERITY_WEIGHTS[str(report.severity)] + 1)'),
 ("no_refund", 'else:\n            refund = bond\n        if status == VALID:', 'else:\n            refund = 0\n        if status == VALID:'),
 ("finalize_ignores_pending", 'if now < int(bounty.review_by):\n            for report in reports:', 'if False:\n            for report in reports:'),
 ("finalize_early", 'if now < int(bounty.reveal_by):\n            raise gl.vm.UserError("[EXPECTED] Reveal window has not closed")', 'if now < int(bounty.reveal_by) - 1:\n            raise gl.vm.UserError("[EXPECTED] Reveal window has not closed")'),
 ("order_unchecked", 'if int(index) != pointer:', 'if False:'),
 ("triage_window_late", 'not int(bounty.reveal_by) <= now < int(bounty.review_by):\n            raise gl.vm.UserError("[EXPECTED] Triage window is not open")', 'not int(bounty.reveal_by) <= now <= int(bounty.review_by):\n            raise gl.vm.UserError("[EXPECTED] Triage window is not open")'),
 ("pointer_skips_nothing", 'while position < count and self._report_at(bounty, position).status != REVEALED:', 'while position < count and self._report_at(bounty, position).status == COMMITTED:'),
 ("reveal_window_late", 'not int(bounty.seal_by) <= now < int(bounty.reveal_by):', 'not int(bounty.seal_by) <= now <= int(bounty.reveal_by):'),
 ("reveal_any_sender", 'if report.reporter != reporter or report.status != COMMITTED:\n            raise gl.vm.UserError("[EXPECTED] No sealed report to reveal")', 'if report.status != COMMITTED:\n            raise gl.vm.UserError("[EXPECTED] No sealed report to reveal")'),
 ("commit_window_late", 'if bounty.status != OPEN or now >= int(bounty.seal_by):\n            raise gl.vm.UserError("[EXPECTED] Sealing is closed")\n        if reporter == bounty.publisher', 'if bounty.status != OPEN or now > int(bounty.seal_by):\n            raise gl.vm.UserError("[EXPECTED] Sealing is closed")\n        if reporter == bounty.publisher'),
 ("publisher_may_report", 'if reporter == bounty.publisher:', 'if False:'),
 ("reporter_limit_off", 'if ordinal >= MAX_PER_REPORTER:', 'if ordinal > MAX_PER_REPORTER:'),
 ("capacity_off", 'if int(bounty.report_count) >= int(bounty.max_reports):', 'if int(bounty.report_count) > int(bounty.max_reports):'),
 ("withdraw_no_refund", 'self.total_locked_bonds = u256(int(self.total_locked_bonds) - bond)\n        self._add_credit(reporter.as_hex.lower(), bond)', 'self.total_locked_bonds = u256(int(self.total_locked_bonds) - bond)'),
 ("no_ordinal", 'str(int(ordinal)), quote, claim,\n              salt]', '"0", quote, claim,\n              salt]'),
 ("quote_unanchored", 'if _squash(snapshot["quote"]) not in _squash(brief_text):', 'if False:'),
 ("failure_class_ignored", 'return _is_brief_fault(left["reason"]) == _is_brief_fault(right["reason"])', 'return True'),
 ("severity_unchecked", 'return left["analysis"]["severity"] == right["analysis"]["severity"]', 'return True'),
 ("dup_target_unchecked", 'return left["analysis"]["duplicate_of"] == right["analysis"]["duplicate_of"]', 'return True'),
 ("outcome_unchecked", 'return value.get("outcome") == _decision(analysis)', 'return True'),
 ("dup_pointer_unchecked", 'if pointer not in accepted:', 'if False:'),
 ("cooldown_uncapped", 'return min(RETRY_COOLDOWN * (2 ** exponent), MAX_RETRY_COOLDOWN)', 'return RETRY_COOLDOWN * (2 ** exponent)'),
 ("no_semantic_budget", 'or int(report.attempts) >= MAX_SEMANTIC_ASSESSMENTS)', 'or False)'),
 ("brief_fault_charged", 'if _is_brief_fault(reason):', 'if False:'),
 ("mirror_hash_unchecked", 'or "0x" + hashlib.sha256(raw).hexdigest() != bounty.brief_hash\n                or not _squash(text)):', 'or not _squash(text)):'),
 ("mirror_size_unchecked", 'if (len(raw) != int(bounty.brief_bytes)\n                or', 'if (False\n                or'),
 ("pool_floor", 'if pool < MAX_WEIGHT * unit:', 'if pool < unit:'),
 ("bond_above_pool", 'if bond < MIN_BOND_WEI or bond > pool:', 'if bond < MIN_BOND_WEI:'),
 ("leftover_lost", 'self._add_credit(publisher_hex, leftover)\n        bounty.paid_wei', 'bounty.paid_wei'),
 ("pool_stays_locked", 'self.total_locked_pools = u256(int(self.total_locked_pools) - pool)\n        bounty.returned_wei = u256(pool)', 'bounty.returned_wei = u256(pool)'),
 ("payout_not_credited", 'self._add_credit(reporter_hex, int(entry["refund"]) + payout)', 'self._add_credit(reporter_hex, int(entry["refund"]))'),
 ("cancel_with_reports", 'if bounty.status != OPEN or int(bounty.report_count) != 0:', 'if bounty.status != OPEN:'),
 ("fence_ignores_report", 'data = (FENCE_DOMAIN + "|" + brief_hash + "|" + commitment).encode("utf-8")', 'data = (FENCE_DOMAIN + "|" + brief_hash).encode("utf-8")'),
 ("quote_unneutralised", 'return re.sub(r"(?i)(begin|end)_untrusted_", r"\\1-untrusted-", _sanitize(text))', 'return _sanitize(text)'),
 ("dups_accepted", 'if earlier.status == VALID:\n                accepted.append', 'if earlier.status in (VALID, DUPLICATE):\n                accepted.append'),
 ("evidence_status", 'report.status = REJECTED\n            report.reason = "evidence:"', 'report.status = INVALID\n            report.reason = "evidence:"'),
 ("dup_severity_lost", 'report.severity = root.severity', 'report.severity = "none"'),
 ("bond_off_by_one", 'bond = int(bounty.bond_wei)\n        if self._credit_of(reporter_hex) < bond:', 'bond = int(bounty.bond_wei) - 1\n        if self._credit_of(reporter_hex) < bond:'),
 ("text_min_ignored", 'if len(result) < minimum or len(result) > maximum or not result:', 'if len(result) > maximum or not result:'),
 ("http_allowed", 'if (parsed.scheme.lower() != "https" or not hostname', 'if (False or not hostname'),
 ("valid_counter_missing", 'report.outcome = "valid_paid"\n                valid_count += 1\n                self._count(reporter_hex, "reports_valid")', 'report.outcome = "valid_paid"\n                valid_count += 1'),
 ("withdrawn_not_counted", 'self.total_withdrawn = u256(int(self.total_withdrawn) + amount)\n        sequence', 'sequence'),
 ("transfer_not_logged", 'self.transfer_total = u256(sequence + 1)\n        _send_gen', '_send_gen'),
 ("attempts_not_counted", 'report.attempts = u16(int(report.attempts) + 1)', 'pass'),
 ("charge_not_counted", 'report.review_calls = u16(int(report.review_calls) + 1)', 'pass'),
 ("hidden_text_leaks", 'report.quote = quote\n        report.claim = claim\n        report.revealed_at', 'report.quote = quote\n        report.claim = claim + "!"\n        report.revealed_at'),
]
only = sys.argv[1:] 
shutil.copy(PATH, ORIG)
src = open(ORIG).read()
results = []
try:
    for name, old, new in M:
        if only and name not in only:
            continue
        n = src.count(old)
        if n != 1:
            results.append((name, f"SKIP (pattern occurs {n}x)", 0)); print(name, "SKIP", n, flush=True); continue
        open(PATH, "w").write(src.replace(old, new))
        t = time.time()
        env = dict(os.environ, GENVM_VERSION="v0.6.0-rc16")
        p = subprocess.run([sys.executable, "-m", "pytest", *TESTS, "-x", "-q", "-p", "no:cacheprovider"],
                           cwd=ROOT, capture_output=True, text=True, env=env)
        status = "SURVIVED" if p.returncode == 0 else "killed"
        killer = ""
        if p.returncode != 0:
            for line in p.stdout.splitlines():
                if line.startswith("FAILED") or line.startswith("ERROR"):
                    killer = line[:120]; break
        results.append((name, status, round(time.time() - t, 1), killer))
        print(name, status, round(time.time() - t, 1), killer, flush=True)
finally:
    shutil.copy(ORIG, PATH)
print("\nSUMMARY")
for r in results: print(r)
print("survivors:", [r[0] for r in results if r[1] == "SURVIVED"])
