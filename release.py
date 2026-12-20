"""One-command Fettle release (the repo, exe and updater keep the SpaceFlex names).

Bumps APP_VERSION in spaceflex.py, builds dist/SpaceFlex.exe with PyInstaller, then
publishes it to the GitHub repo named in UPDATE_CONFIG["github_repo"] as a release.
Fettle's own updater reads that repo's newest release, so every run of this makes
the new build show up in the app's bottom bar.

Usage:
    python release.py              bump the patch version, build, publish
    python release.py 3.0.0        publish that exact version
    python release.py --dry-run    version stays as-is, build only, publish nothing

One-time setup: install the GitHub CLI and sign in once.

    winget install --id GitHub.cli -e
    gh auth login
"""
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(ROOT, "spaceflex.py")
EXE = os.path.join(ROOT, "dist", "SpaceFlex.exe")
ICON = os.path.join(ROOT, "spaceflex.ico")
SPEC = os.path.join(ROOT, "SpaceFlex.spec")
VER_RE = re.compile(r'^APP_VERSION = "([0-9]+(?:\.[0-9]+)*)"$', re.M)
NAME_RE = re.compile(r'^APP_NAME = "([^"]+)"$', re.M)
REPO_RE = re.compile(r'"github_repo":\s*"([^"]*)"')
NUMVER_RE = re.compile(r"^[0-9]+(?:\.[0-9]+)*$")
PREVIEW_CREDIT_NOTE = (
    "DISPLAY preview image: SuperTuxKart in-game screenshot by STK dev team, CC BY 3.0 "
    "(https://creativecommons.org/licenses/by/3.0/). "
    "Source: https://commons.wikimedia.org/wiki/File:Supertuxkart-0.9-screenshot-2.jpg. "
    "Center-cropped and resized in the app. Drop preview.jpg next to SpaceFlex.exe to use your own."
)


def read_source():
    with open(SRC, encoding="utf-8") as f:
        return f.read()


def get_version(src):
    m = VER_RE.search(src)
    if not m:
        sys.exit("Could not find APP_VERSION in spaceflex.py")
    return m.group(1)


def get_name(src):
    """The product name for release titles, read from APP_NAME in spaceflex.py."""
    m = NAME_RE.search(src)
    return m.group(1) if m else "Fettle"


def get_repo(src):
    m = REPO_RE.search(src)
    repo = (m.group(1) if m else "").strip()
    if not repo:
        sys.exit("Set UPDATE_CONFIG['github_repo'] in spaceflex.py before releasing")
    return repo


def bump(version):
    parts = [int(p) for p in version.split(".")]
    parts[-1] += 1
    return ".".join(str(p) for p in parts)


def find_gh():
    """gh from PATH, or straight from its install folder when PATH has not refreshed yet."""
    found = shutil.which("gh")
    if found:
        return found
    for base in (os.environ.get("ProgramW6432"), os.environ.get("ProgramFiles"),
                 os.environ.get("ProgramFiles(x86)")):
        if base:
            candidate = os.path.join(base, "GitHub CLI", "gh.exe")
            if os.path.isfile(candidate):
                return candidate
    return None


def run(cmd, quiet=False):
    print("+ " + " ".join(cmd))
    return subprocess.run(cmd, cwd=ROOT, capture_output=quiet, text=True)


def build():
    if not os.path.isfile(ICON):
        sys.exit(f"Missing {ICON} - the exe icon and the in-app window icon both come "
                 "from it, so refusing to build without it")
    if os.path.isfile(SPEC):
        # Build from the tracked spec. Handing PyInstaller the script instead makes it
        # rewrite SpaceFlex.spec with this machine's absolute paths, undoing the fix
        # that lets a fresh clone build.
        cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", SPEC]
    else:
        cmd = [sys.executable, "-m", "PyInstaller", "--onefile", "--windowed",
               "--collect-all", "customtkinter", "--collect-all", "psutil",
               "--noconfirm", "--name", "SpaceFlex",
               "--icon", ICON, "--add-data", f"{ICON}{os.pathsep}."]
        cmd.append(SRC)
    if run(cmd).returncode != 0 or not os.path.isfile(EXE):
        sys.exit("Build failed - nothing was published")


def default_branch():
    """The repo's default branch as GitHub sees it (origin/HEAD), or None if unknown."""
    done = subprocess.run(["git", "symbolic-ref", "--quiet", "--short",
                           "refs/remotes/origin/HEAD"], cwd=ROOT, capture_output=True, text=True)
    if done.returncode != 0:
        return None
    name = done.stdout.strip().split("/", 1)[-1]
    return name or None


def remote_default_branch():
    """The branch origin's own HEAD points at, or None when origin cannot be asked."""
    done = subprocess.run(["git", "ls-remote", "--symref", "origin", "HEAD"],
                          cwd=ROOT, capture_output=True, text=True)
    if done.returncode != 0:
        return None
    for line in done.stdout.splitlines():
        if line.startswith("ref:") and "refs/heads/" in line:
            return line.split("refs/heads/", 1)[1].split()[0] or None
    return None


def require_default_branch():
    """Fail when the bump cannot land on the branch the release tag will point at.

    main() calls this before the version bump and the build, so a refusal there leaves
    spaceflex.py untouched instead of bumped-but-unreleased; commit_bump() calls it again
    in case the checkout changed during the build. The tag is created on the remote default
    branch's head, so an unknown branch is refused rather than guessed: pushing
    HEAD:some-feature would leave the tag on the old code.
    """
    branch = run(["git", "rev-parse", "--abbrev-ref", "HEAD"], quiet=True).stdout.strip()
    if not branch:
        sys.exit("Not inside a git checkout - a release needs the bump committed and pushed "
                 "to the default branch. Clone the repo and run this from there; nothing was "
                 "tagged or published.")
    target = default_branch()
    if not target:
        sys.exit("Cannot tell which branch this repo releases from (origin/HEAD is unset), "
                 "so the tag could point at code without the bump. Run "
                 "`git remote set-head origin -a` once, then run this again; nothing was "
                 "tagged or published.")
    if branch != target:
        # The tag is created on the default branch, so the bump has to land there too.
        sys.exit(f"On branch '{branch}' but this repo's default branch is '{target}'. "
                 f"Switch to {target} and run again; nothing was tagged or published.")
    # origin/HEAD is a cache. After a rename on GitHub it can still name the old branch,
    # and gh tags whatever GitHub calls default now - so ask origin before anything runs.
    remote = remote_default_branch()
    if remote is None:
        sys.exit("Could not confirm origin's default branch - check the network and the "
                 "`origin` remote, then run this again; nothing was tagged or published.")
    if remote != target:
        sys.exit(f"origin/HEAD says '{target}' but origin's default branch is '{remote}'. "
                 f"Run `git remote set-head origin -a`, switch to {remote} and run this "
                 f"again; nothing was tagged or published.")
    return target


def commit_bump(version):
    """Commit the bump and push it, or stop before anything is tagged or uploaded.

    The release tag is created on the remote default branch's head, so publishing after a
    push git refused would offer a build whose APP_VERSION is still the old one. Abort
    here instead; the commit stays local, so once the push is fixed a re-run only pushes.
    """
    target = require_default_branch()
    run(["git", "add", SRC], quiet=True)
    changed = run(["git", "diff", "--quiet", "HEAD", "--", SRC], quiet=True).returncode != 0
    if changed:
        # The pathspec keeps a file another agent staged out of the release commit.
        done = run(["git", "commit", "-m", f"Release {version}", "--", SRC], quiet=True)
        if done.returncode != 0:
            detail = (done.stderr or done.stdout).strip()
            if detail:
                print(detail)
            sys.exit(f"Could not commit the {version} bump - nothing was tagged or published")
    # Push the branch explicitly: a bare `git push` follows this checkout's upstream,
    # which is not necessarily the branch the release tag will point at.
    done = run(["git", "push", "origin", f"HEAD:{target}"], quiet=True)
    if done.returncode != 0:
        detail = (done.stderr or done.stdout).strip()
        if detail:
            print(detail)
        kept = f"The {version} bump is committed locally; " if changed else ""
        sys.exit(f"Push to origin/{target} was rejected - nothing was tagged or published.\n"
                 f"{kept}reconcile this checkout with origin/{target} (git pull --rebase if "
                 f"origin has moved ahead), then run `python release.py {version}` again.")


def publish(repo, version):
    name = get_name(read_source())
    gh = find_gh()
    if gh is None:
        print("\nGitHub CLI not found. One-time setup:\n"
              "  winget install --id GitHub.cli -e --source winget\n  gh auth login")
        return 1
    if run([gh, "auth", "status"], quiet=True).returncode != 0:
        print("\nGitHub CLI is not signed in. Run this once, then try again:\n  gh auth login")
        return 1
    tag = f"v{version}"
    exists = run([gh, "release", "view", tag, "--repo", repo], quiet=True).returncode == 0
    if exists:
        # Re-uploading the asset for an already-created tag: the tag is not moved, so this
        # assumes it already points at the code that carries this version.
        rc = run([gh, "release", "upload", tag, EXE, "--repo", repo, "--clobber"]).returncode
    else:
        rc = run([gh, "release", "create", tag, EXE, "--repo", repo,
                  "--title", f"{name} {version}",
                  "--notes", f"{name} {version}\n\n{PREVIEW_CREDIT_NOTE}"]).returncode
    if rc != 0:
        sys.exit("Publishing failed - check the output above")
    print(f"\nPublished {tag} to {repo}. {name} offers this build on its next launch.")


def main(argv):
    args = argv[1:]
    unknown = [a for a in args if a != "--dry-run" and not NUMVER_RE.match(a)]
    if unknown:
        # Without this, a typo (or --help) falls through to a real release: the version is
        # bumped and the exe built before anything asks what the argument meant.
        sys.exit("Unknown argument(s): " + " ".join(unknown) + "\n"
                 "Usage: python release.py              bump the patch version, build, publish\n"
                 "       python release.py 3.0.0        publish that exact version\n"
                 "       python release.py --dry-run    build only, publish nothing")
    dry = "--dry-run" in args
    explicit = next((a for a in args if NUMVER_RE.match(a)), None)

    src = read_source()
    repo = get_repo(src)
    old = get_version(src)
    version = explicit or (old if dry else bump(old))

    if not dry:
        # Check the branch before the bump is written: failing during the commit would
        # leave a bumped spaceflex.py behind while claiming nothing had changed.
        require_default_branch()

    if version != old:
        with open(SRC, "w", encoding="utf-8", newline="") as f:
            f.write(VER_RE.sub(f'APP_VERSION = "{version}"', src, count=1))
        print(f"Version {old} -> {version}")
    else:
        print(f"Version {version} (unchanged)")

    build()
    print(f"Built {EXE}")
    if dry:
        print("Dry run - nothing published.")
        return 0

    commit_bump(version)
    return publish(repo, version)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
