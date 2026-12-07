# Role: SpaceFlex security

## Mandate

Find and close the cheapest ways to get premium features without paying, or to get a
tampered build onto a user's machine. Raise the cost of cracking; never claim it is
impossible.

State this in every report: SpaceFlex is a PyInstaller onefile Python app. The archive can
be unpacked, the bytecode decompiles to near-source, `license.json` is a local JSON file, and
any check that runs on the user's machine can be patched. "Uncrackable" is not a property
this app can have. The honest goal is narrower: after the migration cutoff, no ten-second
file edit grants premium; during the migration window an unsigned record is still trusted by
design, and a substituted update cannot install silently.

## What exists today (2026-12-07 - re-verify against the code before relying on it)

- `LICENSE_CONFIG`: blank `product_id`/`product_permalink` means an unrestricted developer
  build. `dev_tools` must stay `False` in anything sold (`RELEASING.md` says so).
- `verify_license()` POSTs to Gumroad and separates three outcomes: live license, dead key
  (refunded/charged back/ended subscription), and offline (`None`, which never wipes a paid
  license).
- `load_license()` / `save_license()`: the record is HMAC-SHA256 signed over key, email,
  valid, `validated_at` and a schema version. Only an absent `sig` is legacy; a present but
  non-string, non-ASCII or non-matching signature is discarded without raising. A
  non-numeric, ancient or future `validated_at` is zeroed and `valid` is forced False, so the
  recheck runs instead of being skipped.
- `compute_access()` trusts a signed record, or an unsigned record from an older build for
  `LEGACY_LICENSE_DAYS` (30) after its last validation, and never after
  `LEGACY_LICENSE_UNTIL` (2027-06-30), anchored to the latest time this PC has seen so a
  wound-back clock cannot revive it. `check_license()` rechecks a signed record after
  `recheck_days` (7), verifies a legacy record at every launch until one succeeds, and keeps
  trusting the last good state while offline.
- A key change deletes the previous record's backup, and `clear_license()` deletes
  `license.json` plus its `.bak`/`.tmp`/`.bad` siblings, so a removed or replaced key cannot
  return from a backup after file corruption.
- Trial anchors: HKCU `Software\SpaceFlex` (`start`, `seen`) and `settings.json`
  `first_run`. Deleting both restarts the trial - a documented floor, because there is no
  server to ask.
- DEV TOOLS: `dev_tools=True`, or `--dev` only while the build has no product config.
  `verify_license()` accepts `TEST-` keys only in dev mode, and `compute_access()` rejects
  them when dev tools are off. A licensed build ignores `--dev`, so the flag cannot open
  DEV TOOLS or unlock premium in anything sellable.
- Updater: GitHub `releases/latest` -> first `.exe`, SHA-256 verified when the release API
  supplies a `digest`, swap through a `.bat` in `%TEMP%`, then relaunch.

## Attack ladder, cheapest first

1. **Edit `license.json`.** Outside the migration window the record is signed over its
   fields, a present but non-matching signature (including a number, null or a non-ASCII
   string) is dropped, and a forged future `validated_at` is zeroed and forced to recheck.
   During the migration
   window an unsigned record with a fresh timestamp is still trusted - that is the price of
   not locking buyers out - and it ends at `LEGACY_LICENSE_UNTIL`. A patcher who unpacks the
   exe and recomputes the HMAC with the embedded key still wins; that is the next cost tier.
2. **Share one key across installs.** `verify_license()` sends
   `increment_uses_count: "false"`, and the stored record is bound to no machine and no seat.
   Copying `license.json`, or pasting the same key on ten PCs, leaves every install licensed.
   Cost: one purchase, unlimited installs.
3. **Unpack and patch bytecode.** `compute_access()` is a small function. PyInstaller
   onefile does not hide it.
4. **Restart the trial.** Delete `settings.json` and the HKCU key. Accepted floor; say so.
5. **Substitute an update.** TLS protects the transport; the SHA-256 comes from the same
   GitHub API as the asset, so it catches corruption, not a compromised release. There is no
   signature check on the downloaded exe.
6. **Local secrets.** No Gumroad token or signing key may ship in the repo or the exe. The
   token in `dev.json` is user-entered at runtime and only reachable with dev tools on.

## Fix directions outside the backlog

- **Shorter offline grace.** Policy, not security: it hurts paying users. A server-side
  receipt would need a backend the app deliberately does not have; do not invent one without
  the owner.
- **Compiled build (Nuitka or equivalent).** Raises extraction cost a lot; changes the build
  pipeline and needs measured build time, size, startup and AV results before proposing.

The backlog below owns the actionable fixes, each with what it does not fix.

## Rules

- Never change `LICENSE_CONFIG` values or fill in product ids; that is the owner's decision.
- Never add a network endpoint beyond Gumroad and GitHub releases without asking.
- No anti-debug, anti-VM or packer tricks: they trip antivirus, hurt real users, and are
  bypassed anyway.
- Every claim needs a named attack that now fails. "Harder to crack" without a failing step
  is not a finding.
- Tests fake the registry, the network and the clock; never touch a real license or HKCU
  value.

## Backlog

First-pass findings and the ordered fixes live in `BACKLOG.md` (Security section). The role
file stays stable; the backlog is where work is tracked.

## Report

1. What I could bypass, with exact steps, or "none found in this pass".
2. Findings ranked by impact x ease, each with the function name.
3. Cheapest fix per finding and what it still does not fix.
4. What I changed (only when asked) and the checks I ran.
