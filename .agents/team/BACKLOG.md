# SpaceFlex team backlog

Findings from role passes. The role files hold the mandate; this file holds the work. The
coordinator promotes an item to a task, assigns one owner, and removes it when shipped.

## Security (first pass 2026-12-07)

1. **P1 - tamper-evident license record.** Sign key, email, valid, validated_at and a
   machine value in `save_license()`, verify in `load_license()`, and require a numeric
   `validated_at` that is not in the future. A non-numeric value currently raises inside the
   Tk callback and skips the recheck, so `load_license()` must type-check before use.
   **Migration matters:** `load_license()` accepts unsigned records today, so rejecting them
   outright would downgrade every existing buyer. Accept the old unsigned record for at most
   `recheck_days` from `validated_at`, require one successful online verify, then rewrite it
   in the signed form; a hardware change requires the same verify. An offline buyer past the
   bound keeps trial access until the next online launch. The owner sets that bound.
   Closes the seconds-long edit, the permanently disabled recheck and the crash skip. Does
   not stop bytecode patching, key sharing, trial reset or update substitution.
2. **P2 - seat binding.** `verify_license()` sends `increment_uses_count: "false"` and the
   record is bound to no machine, so one key licenses unlimited installs. Decide with the
   owner between a Gumroad uses limit and machine binding; both trade support and privacy,
   and neither is a code-only call.
3. **P3 - signed builds.** Authenticode, then verify the downloaded exe before
   `apply_update()`. Needs a certificate the owner buys; a hash published in the same release
   is not a trust boundary.

## Performance (first pass 2026-12-07)

Measured on this machine at 361 processes, 7 runs, read-only probes.

1. **P2 - `start_boost` runs two system queries on the Tk thread:** `active_power_plan()`
   (`powercfg`) and `game_mode_state()` (winreg), 17 ms median and 25 ms max per ACTIVATE,
   profile LAUNCH and auto-activation. The placement is deliberate: the journal must record
   the pre-state before the worker starts, so do not move the queries without keeping that
   ordering.
2. **P2 - `tick` walks every process for RAM every 2 s.** `background_scan("top",
   top_consumers, skip_if_busy=True)` costs about 704 ms per walk (about 35% duty cycle of
   that worker). It is the largest idle cost; the name-only watcher is about 1 ms. Decide
   whether the overview needs per-process RAM that often, or a slower cadence/cheaper read.
3. **P2 - `refresh_apps` and `refresh_background` can stack.** Each is about 1.4-1.5 s and
   the button stays enabled; the generation counter drops stale UI but the walk still runs.
   Add `skip_if_busy=True` for their kinds and move the SCANNING label after a successful
   dispatch, or a skipped scan leaves it stuck forever.
4. **P3 - smaller Tk-thread work.** `App.boost` walks processes (about 1 ms, a rule
   violation rather than a speed problem), `App.reveal` runs `explorer` with no timeout, and
   `refresh_startup` reads 33 winreg values before the window shows.
5. **P3 - no watchdog on some scans.** `scan_disk` and `scan` have no try/except around the
   worker; a raise leaves the button disabled on SCANNING.

## QA (first pass 2026-12-07)

1. **P1 - the license and updater path has no direct test.** No direct test for
   `compute_access`, `check_license`, `verify_license`, `fetch_update`, `download_file`,
   `apply_update` or `trial_anchor`. First test:
   `test_license_gate.py::test_a_forged_future_validation_does_not_unlock_premium`. A record
   with a key, `valid: true` and `validated_at = 9999999999` (plus a non-numeric variant)
   must not return `"licensed"` from `compute_access()`, and `check_license()` must not skip
   the recheck. It fails against current code, so it is the repro and the acceptance test for
   the security P1. Fakes: temp `CONFIG_DIR`/`LICENSE_FILE`, `LICENSE_CONFIG` with a product
   id, frozen `sf.time`, trial anchors, a plain app object with the real methods bound,
   `verify_license` returning `False`, `InlineThreading`. No registry, no network.
2. **P2 - nothing pins `download_file`'s SHA-256 mismatch path:** the file is deleted and a
   failure is returned.
3. **P2 - one test is narrower than its name.**
   `test_auto_profiles.test_an_expired_licence_does_not_fire` only sets `access="expired"` on
   a fake; it never calls `compute_access()`. It is a watcher-gate test, not license
   coverage. Rename it or pair it with the gate test.
