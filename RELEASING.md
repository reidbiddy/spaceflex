# Releasing SpaceFlex

Already set up: the repo is `reidbiddy/spaceflex`, `UPDATE_CONFIG["github_repo"]`
points at it, and `.github/workflows/release.yml` publishes the exe.

## Every update (one double-click)

**Double-click `release.bat`.** It does everything:

1. Bumps the patch version (`2.9.0` -> `2.9.1`) in `spaceflex.py` and `installer.iss`.
   It only bumps when the current version is already tagged, so a version you
   edited by hand ships as-is.
2. Closes a running SpaceFlex copy (it would lock the build).
3. Rebuilds `dist\SpaceFlex.exe`.
4. Rebuilds `installer\SpaceFlex-Setup-<version>.exe`.
5. Commits, tags `v<version>`, and pushes to GitHub.

GitHub Actions then builds the release exe and attaches it (~2 minutes). Any older
installed copy shows `UPDATE <version> - CLICK TO INSTALL` in its status bar, and
one click replaces and restarts it.

The tag is what triggers the release. If `release.bat` says it pushed but no release
appears, check the **Actions** tab on GitHub for a failed run.

## Local builds

- `run.bat` — runs the current source. Code changes are live immediately, no build.
- `build.bat` — rebuilds `dist\SpaceFlex.exe` and launches it (no version bump, no push).
- `release.bat` — the full publish above.
- DEV TOOLS page: `run.bat --dev` or `build.bat --dev`.

## Manual equivalent

```bat
python bump_version.py
pyinstaller --noconfirm SpaceFlex.spec
"C:\Program Files\Inno Setup 7\ISCC.exe" installer.iss
git add -A
git commit -m "SpaceFlex 2.9.1"
git tag v2.9.1
git push origin main
git push origin v2.9.1
```

## Installer

Installs per-user to `%LOCALAPPDATA%\Programs\SpaceFlex`, so it needs no admin rights
and can update itself in place. Ship `installer\SpaceFlex-Setup-<version>.exe`.

## Notes

- The updater only trusts builds from the configured repo and verifies the SHA-256
  GitHub publishes for the asset.
- Keep `LICENSE_CONFIG["dev_tools"] = False` in anything you sell.
- Never delete an old release: older versions download that exact asset while updating.
- Code signing is separate. An unsigned exe works, but SmartScreen warns until signed.
