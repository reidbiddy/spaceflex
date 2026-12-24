# Releasing Fettle (SpaceFlex repo)

`release.py` is the only release path and the only thing that writes `APP_VERSION`; the
numbered steps below are the whole release, in the order it runs them. **There is no CI
publisher and no installer build**: `.github/workflows/` does not exist, nothing builds on
a tag, and the only artifact is the portable onefile `dist/Fettle.exe`.

The product is **Fettle**; the repo, spec and internal state paths keep the legacy
`SpaceFlex` names so existing installs, licences and settings continue to update in place.
The build and release asset are `Fettle.exe`; older installs that still run
`SpaceFlex.exe` update in place and keep their filename. Release titles and notes are
branded Fettle.

## Every release (one double-click)

Double-click `release.bat`, or run it from a terminal:

```bat
release.bat            :: bump the patch version, build, commit, push, publish
release.bat 3.0.0      :: ship that exact version instead of bumping
```

`release.bat` is a wrapper: it puts `gh.exe` on PATH and calls `python release.py %*`.
What `release.py` does, in order:

1. Stops before writing anything unless this is a git checkout on the default branch
   (`main`). It asks origin which branch that is, so an unset or stale `origin/HEAD` is
   refused (`git remote set-head origin -a`) instead of tagged.
2. Rewrites `APP_VERSION` in `spaceflex.py` — the only SpaceFlex version string — so
   there is nothing else to bump.
3. Builds the exe with PyInstaller from `SpaceFlex.spec`. A missing `spaceflex.ico` or a
   failed build stops here with nothing published — the rewrite stays in the working tree,
   uncommitted, so fix the build and run again before committing anything by hand.
4. Commits the bump as `Release <version>` and pushes `main`, so the tag points at a commit
   that already carries it. A push git rejects stops the run before the tag is created.
5. Creates `v<version>` with the exe attached, or uploads over an existing tag. An upload
   replaces the asset and never moves the tag.

`gh` must be signed in (`gh auth status`). `release.py` finds it in
`C:\Program Files\GitHub CLI` even when it is not on `PATH`. Unknown arguments are refused
with the usage lines, so a typo cannot start a release.

## Checking a build without releasing

```bat
python release.py --dry-run
```

Builds `dist/Fettle.exe` at the current version and publishes nothing. Do not pass a
version with it: `python release.py 3.0.0 --dry-run` rewrites `APP_VERSION` to 3.0.0
before building and does not put it back.

Check the result in Git Bash (this is a POSIX heredoc; it does not run in cmd.exe). Both
lines must hold:

```bash
python - <<'PY'
import pefile
from PyInstaller.archive.readers import CArchiveReader
pe = pefile.PE("dist/Fettle.exe")
types = {getattr(e, "id", None): e for e in pe.DIRECTORY_ENTRY_RESOURCE.entries}
print("RT_ICON entries:", len(types[3].directory.entries) if 3 in types else 0)
print("spaceflex.ico bundled:", "spaceflex.ico" in CArchiveReader("dist/Fettle.exe").toc)
PY
```

Expected: `RT_ICON entries: 7` and `spaceflex.ico bundled: True`.

## What the updater expects

The bottom bar reads `https://api.github.com/repos/reidbiddy/spaceflex/releases/latest`,
takes the first `.exe` asset, verifies the SHA-256 GitHub publishes for it when the API
supplies one, downloads it to `%TEMP%`, and swaps the running exe through a batch file. So
the release must carry an exe (`release.py` uploads `dist/Fettle.exe`). Older installs
running `SpaceFlex.exe` still receive it because the updater replaces the running exe and
takes the first `.exe` asset. Marking a release as prerelease keeps it away from the
updater: `/releases/latest` skips prereleases and drafts.

## Local builds

- `run.bat` — runs the current source; changes are live, no build.
- `build.bat` — rebuilds `dist\Fettle.exe` and launches it (no bump, no publish).
- DEV TOOLS page: `run.bat --dev` or `build.bat --dev`.

## Notes

- Keep `LICENSE_CONFIG["dev_tools"] = False` in anything you sell.
- License records are HMAC-signed. Records written by older builds still work for 30 days
  after their last validation, and never after 2027-06-30, while the app tries one online
  check; keep that migration path tested before shipping a build that changes the record
  shape.
- Code signing is separate: an unsigned exe works, but SmartScreen warns until it is signed.
- The Inno Setup script is gone; recover it with `git show bb87b7f:installer.iss`.
