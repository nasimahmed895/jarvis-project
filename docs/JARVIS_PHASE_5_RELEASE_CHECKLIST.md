# JARVIS Release Checklist

Use this for every release. A box is ticked only with evidence: a command output, a test name, or an observed result. Merging, pushing and tagging need the owner's explicit permission.

## A. Freeze and integrate (owner-approved)
- [ ] Feature work frozen. The owner approved the merge order of `dev/phase-0` … `dev/phase-5`.
- [ ] Integration review across all branches done; conflicts resolved without dropping tests.
- [ ] `git status` clean on the release branch.

## B. Automated gates
- [ ] Full automated suite: `python3 -m pytest` with 0 failures (run only on the owner's command).
- [ ] Contract suite `tests/contract`: all pass; the tool registry doc is in sync (`scripts/tool_inventory.py`).
- [ ] Security-review regression files (`tests/unit/test_phase*_security_review.py`, `test_mobile_approval_blocked.py`, `test_connectors.py`) pass.
- [ ] Lint (CI rule set `E9,F63,F7,F82`) is clean.
- [ ] Companion app: `flutter analyze` clean, `flutter test` passes, `flutter build apk` succeeds.
- [ ] CRLF guard (`tests/unit/test_line_endings.py`) passes.
- [ ] macOS CI green on 3.12 / 3.13 (needs a push, owner permission).

## C. Security
- [ ] No critical or high finding open in any phase security audit.
- [ ] HUD-only approval invariant intact (`confirm.HUMAN_APPROVERS == {"hud"}`); phone approval still BLOCKED unless separately authorized and reviewed.
- [ ] No secret in the release archive: `python3 scripts/package_release.py --out <dir>` runs its own forbidden-file check and `shasum -c` passes.
- [ ] The Gemini key printed during Phase 3 has been **rotated** by the owner.
- [ ] `python3 scripts/validate_config.py` on the owner's install: no plaintext secrets, `api_keys.json` is 0600.
- [ ] Dependency review: version bounds in `requirements.txt` are unchanged or justified; no new unpinned dependency.

## D. Real-world validation (owner's Mac, phone, accounts)
- [ ] Every PENDING item in `JARVIS_VALIDATION_REGISTER.md` (V0 … V5) run, or explicitly deferred by the owner with a reason.
- [ ] Every failure logged as a bug, fixed, regression-tested, and re-verified live.
- [ ] Critical acceptance criteria are REAL-WORLD VERIFIED: voice session, HUD approvals, emergency stop, goal runs, scheduler, dashboard over TLS.

## E. Version, data and rollback
- [ ] Version bumped: `python3 scripts/bump_version.py release` (or `minor`/`patch`); `core/version.py` committed.
- [ ] Data migrations: every new `DATA_VERSION` has a migration in `core/migrations.py` with a test; `scripts/upgrade.py --check` reports READY on a copy of real data.
- [ ] Backup and restore drill on the owner's Mac:
  1. `scripts/backup.py create`, then `verify`;
  2. restore into a scratch copy;
  3. JARVIS starts on the restored data.
- [ ] Rollback plan written in the release notes: the previous tag, plus the `pre-upgrade` backup created by `upgrade.py --check`, plus `backup.py restore --force`.

## F. Documentation
- [ ] `docs/JARVIS_USER_GUIDE.md` matches the release (install, keys, modes, approvals, emergency stop, connections, backup, upgrade, uninstall, privacy).
- [ ] Release notes: user-facing changes, known limitations, and anything still PENDING or BLOCKED stated plainly.
- [ ] Phase completion reports and the validation register are up to date.

## G. Ship (owner permission)
- [ ] Tag created (`vX.Y.Z`) and pushed (owner permission).
- [ ] Source archive and `.sha256` attached.
- [ ] Clean-account install test passes (new macOS user, follow the user guide only).

### Known not-in-scope for the first release
- `.app` bundle (py2app): future work; the release is a source archive plus `setup.py`.
- Phone approval: BLOCKED by design.
- Social media connectors: deferred.
- Offline speech recognition: optional; needs an owner-installed model.
