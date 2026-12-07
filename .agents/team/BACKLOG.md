# SpaceFlex team backlog

Findings from role passes. The role files hold the mandate; this file holds the work. The
coordinator promotes an item to a task, assigns one owner, and removes it when shipped.

## Shipped

- **Security P1 - signed license record (2026-12-07).** `load_license()` / `save_license()`
  HMAC-sign key, email, valid, `validated_at` and a schema version. Only an absent `sig` is
  legacy; a present non-string or non-matching signature is dropped, and a non-numeric,
  ancient or future timestamp is zeroed with `valid` forced False. Unsigned records from
  older builds keep working for 30 days after their last validation and never after
  `LEGACY_LICENSE_UNTIL` (2027-06-30), while `check_license()` tries one online verify, then
  rewrites the record signed. `clear_license()` removes the live file and its
  `.bak`/`.tmp`/`.bad` siblings so a removed key cannot resurrect. `test_license_gate.py`
  (21 tests) pins the forged record, signature tampering, migration cutoff, removal,
  offline and clock-skew cases. Residual: during the migration window an unsigned record
  with a fresh timestamp is still trusted; the HMAC key ships in the exe, so a source-aware
  attacker can forge; the record is still not machine-bound, so key sharing is unchanged.

## Security

- **P2 - seat binding.** `verify_license()` sends `increment_uses_count: "false"` and the
  record is bound to no machine, so one key licenses unlimited installs. Decide with the
  owner between a Gumroad uses limit and machine binding; both trade support and privacy,
  and neither is a code-only call.
- **P3 - signed builds.** Authenticode, then verify the downloaded exe before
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

- **P2 - nothing pins `download_file`'s SHA-256 mismatch path:** the file is deleted and a
  failure is returned.
- **P2 - one test is narrower than its name.**
  `test_auto_profiles.test_an_expired_licence_does_not_fire` only sets `access="expired"` on
  a fake; it never calls `compute_access()`. It is a watcher-gate test, not license
  coverage. Rename it or pair it with the gate test.
