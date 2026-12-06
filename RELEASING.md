# Releasing SpaceFlex

## One-time setup

1. Create a GitHub repo and push this folder to it.
2. In `spaceflex.py`, set:
   ```python
   UPDATE_CONFIG = {"github_repo": "yourname/spaceflex", ...}
   ```
3. Install [Inno Setup 6](https://jrsoftware.org/isinfo.php) (free) to build the installer.

## Every update

1. Bump `APP_VERSION` at the top of `spaceflex.py`.
2. Bump `AppVersion` at the top of `installer.iss` to match.
3. Commit, then tag and push:
   ```bat
   git add -A
   git commit -m "2.9.1"
   git tag v2.9.1
   git push --tags
   ```
4. GitHub Actions builds `dist\SpaceFlex.exe` and attaches it to the release.

That's it. Anyone running an older build sees `UPDATE 2.9.1 - CLICK TO INSTALL` in
the status bar, clicks it once, and the app replaces and restarts itself.

## Local builds (no cmd needed)

- `run.bat` — runs the current source. Every code change is live immediately, no build.
- `build.bat` — rebuilds `dist\SpaceFlex.exe` and launches it.
- `release.bat` — rebuilds the exe **and** the installer in one click.
- To use the DEV TOOLS page: `run.bat --dev` or `build.bat --dev`.

## Installer

1. Run `build.bat` once so `dist\SpaceFlex.exe` is current.
2. Open `installer.iss` in Inno Setup and press Build (or run
   `"C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer.iss`).
3. Ship `installer\SpaceFlex-Setup-<version>.exe`.

It installs per-user to `%LOCALAPPDATA%\Programs\SpaceFlex`, so updates need no admin rights.

## Notes

- The updater only trusts builds from the configured repo/feed. Keep `dev_tools` off
  in shipped builds.
- Never delete an old release: older versions download that exact asset while updating.
- Code signing is still separate. An unsigned exe works fine, but SmartScreen will warn
  until you sign it.
