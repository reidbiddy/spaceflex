"""Headless tests for release.py's bump commit: a rejected push stops the release.

The release tag is created on the remote default branch's head, so publishing after a push
git refused would offer a build whose APP_VERSION is still the old one. The unit cases fake
git, the build and the gh publish; the integration cases run the same bump against a
throwaway repo with a local bare remote, so no real checkout, exe or network is touched.
"""
import io
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

import release

FAKE_SOURCE = '''"""Stand-in for spaceflex.py: just the two values release.py reads."""
APP_VERSION = "2.9.5"
UPDATE_CONFIG = {"github_repo": "someone/spaceflex"}
'''


def write_source(path, version="2.9.5"):
    """Write the stand-in source with APP_VERSION set to version."""
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(FAKE_SOURCE.replace('"2.9.5"', f'"{version}"'))


def read_version(path):
    with open(path, encoding="utf-8") as f:
        return release.get_version(f.read())


def remove_tree(path):
    """shutil.rmtree that clears the read-only bit Windows puts on git objects."""
    for root, dirs, files in os.walk(path):
        for name in dirs + files:
            try:
                os.chmod(os.path.join(root, name), stat.S_IWRITE)
            except OSError:
                pass
    shutil.rmtree(path, ignore_errors=True)


class FakeGit:
    """Answers each git command release.py issues, and records them in order."""

    def __init__(self, commit=0, push=0, dirty=True, branch="main"):
        self.commit = commit
        self.push = push
        self.dirty = dirty
        self.branch = branch
        self.calls = []

    def __call__(self, cmd, quiet=False):
        self.calls.append(list(cmd))
        out, err, rc = "", "", 0
        if cmd[:2] == ["git", "commit"]:
            rc = self.commit
            err = "nothing to commit, working tree clean" if rc else ""
        elif cmd[:2] == ["git", "push"]:
            rc = self.push
            err = "! [rejected]        HEAD -> main (non-fast-forward)" if rc else ""
        elif cmd[:3] == ["git", "diff", "--quiet"]:
            rc = 1 if self.dirty else 0
        elif cmd[:3] == ["git", "rev-parse", "--abbrev-ref"]:
            out = f"{self.branch}\n" if self.branch else ""
        return subprocess.CompletedProcess(cmd, rc, out, err)

    def commands(self, *prefix):
        return [c for c in self.calls if c[:len(prefix)] == list(prefix)]


class ReleaseBumpTest(unittest.TestCase):
    """Runs the real main()/commit_bump() against a temp checkout and a fake git."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sf_release_")
        self.addCleanup(remove_tree, self.dir)
        self.src = os.path.join(self.dir, "spaceflex.py")
        write_source(self.src)
        self.published = []
        self.builds = []
        patches = [
            mock.patch.object(release, "ROOT", self.dir),
            mock.patch.object(release, "SRC", self.src),
            mock.patch.object(release, "build", lambda: self.builds.append(1)),
            mock.patch.object(release, "publish",
                              lambda repo, version: self.published.append((repo, version)) or 0),
            mock.patch.object(release, "default_branch", lambda: "main"),
            mock.patch.object(release, "remote_default_branch", lambda: "main"),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def run_release(self, *args, **fake_git):
        self.git = FakeGit(**fake_git)
        patch = mock.patch.object(release, "run", self.git)
        patch.start()
        self.addCleanup(patch.stop)
        self.out = io.StringIO()
        self.exit_message = ""
        with redirect_stdout(self.out):
            try:
                return release.main(["release.py"] + list(args))
            except SystemExit as exc:
                # sys.exit("text") carries the reason as the exception; the interpreter
                # would print it to stderr, which is caught here instead.
                if isinstance(exc.code, int):
                    return exc.code
                self.exit_message = str(exc.code)
                return 1

    def test_rejected_push_stops_before_publishing(self):
        code = self.run_release("3.0.0", push=1)
        self.assertNotEqual(code, 0, "a rejected push must not look like a successful release")
        self.assertEqual(self.published, [], "nothing may be tagged or uploaded")
        commit = self.git.commands("git", "commit")
        self.assertEqual(len(commit), 1)
        self.assertIn("--", commit[0], "the pathspec keeps another agent's staged files out")
        self.assertEqual(commit[0][-1], self.src)
        self.assertEqual(self.git.commands("git", "push"),
                         [["git", "push", "origin", "HEAD:main"]])
        self.assertEqual(read_version(self.src), "3.0.0", "the bump is written before the push")
        self.assertIn("non-fast-forward", self.out.getvalue(), "git's own reason must be shown")
        self.assertIn("nothing was tagged or published", self.exit_message)
        self.assertIn("python release.py 3.0.0", self.exit_message, "name the re-run command")

    def test_push_that_lands_publishes_the_version(self):
        code = self.run_release("3.0.0", push=0)
        self.assertEqual(code, 0)
        self.assertEqual(self.published, [("someone/spaceflex", "3.0.0")])
        self.assertEqual(self.builds, [1], "one build, and it happens before publishing")

    def test_failed_commit_stops_before_the_push(self):
        code = self.run_release("3.0.0", commit=1)
        self.assertNotEqual(code, 0)
        self.assertEqual(self.git.commands("git", "push"), [], "nothing to push without a commit")
        self.assertEqual(self.published, [])
        self.assertIn("Could not commit", self.exit_message)

    def test_rerun_with_the_same_version_only_pushes(self):
        # What a rejected push leaves behind: the bump commit exists, so the version is
        # already 3.0.0 and the retry must not add an empty second release commit.
        write_source(self.src, "3.0.0")
        code = self.run_release("3.0.0", push=0, dirty=False)
        self.assertEqual(code, 0)
        self.assertEqual(self.git.commands("git", "commit"), [], "no empty second commit")
        self.assertEqual(self.git.commands("git", "push"),
                         [["git", "push", "origin", "HEAD:main"]])
        self.assertEqual(self.published, [("someone/spaceflex", "3.0.0")])

    def test_unknown_default_branch_stops_before_the_bump(self):
        # origin/HEAD unset: pushing HEAD:some-feature would leave the tag on the old code,
        # so the release is refused instead of guessing which branch GitHub will tag.
        with mock.patch.object(release, "default_branch", lambda: None):
            code = self.run_release("3.0.0")
        self.assertNotEqual(code, 0)
        self.assertEqual(self.builds, [], "refuse before building")
        self.assertEqual(self.published, [])
        self.assertEqual(read_version(self.src), "2.9.5", "no bump is written")
        self.assertIn("origin/HEAD", self.exit_message)

    def test_a_renamed_remote_default_stops_before_the_bump(self):
        # GitHub renamed its default to trunk; origin/HEAD still says main, so pushing the
        # bump to main would leave the tag on trunk's old code.
        with mock.patch.object(release, "remote_default_branch", lambda: "trunk"):
            code = self.run_release("3.0.0")
        self.assertNotEqual(code, 0)
        self.assertEqual(self.builds, [], "refuse before building")
        self.assertEqual(self.published, [])
        self.assertEqual(read_version(self.src), "2.9.5", "no bump is written")
        self.assertIn("trunk", self.exit_message)
        self.assertIn("set-head", self.exit_message)

    def test_an_unreachable_remote_stops_before_the_bump(self):
        with mock.patch.object(release, "remote_default_branch", lambda: None):
            code = self.run_release("3.0.0")
        self.assertNotEqual(code, 0)
        self.assertEqual(self.builds, [])
        self.assertEqual(self.published, [])
        self.assertIn("Could not confirm", self.exit_message)

    def test_a_non_git_checkout_stops_before_the_bump(self):
        code = self.run_release("3.0.0", branch="")
        self.assertNotEqual(code, 0)
        self.assertEqual(self.builds, [])
        self.assertEqual(self.published, [])
        self.assertEqual(read_version(self.src), "2.9.5")
        self.assertIn("git checkout", self.exit_message)


GIT = shutil.which("git")


@unittest.skipUnless(GIT, "git is not installed")
class RealGitBumpTest(unittest.TestCase):
    """The same bump against real git, so the refspec and pathspec mean what is claimed."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sf_release_git_")
        self.addCleanup(remove_tree, self.dir)
        self.repo = os.path.join(self.dir, "repo")
        self.remote = os.path.join(self.dir, "remote.git")
        os.mkdir(self.repo)
        self.src = os.path.join(self.repo, "spaceflex.py")
        write_source(self.src)
        self.git("init", "-q", "-b", "main", self.repo)
        self.git("init", "-q", "--bare", self.remote)
        self.git("--git-dir", self.remote, "symbolic-ref", "HEAD", "refs/heads/main")
        self.git("-C", self.repo, "config", "user.email", "release@test.invalid")
        self.git("-C", self.repo, "config", "user.name", "Release Test")
        self.git("-C", self.repo, "config", "commit.gpgsign", "false")
        self.git("-C", self.repo, "add", "spaceflex.py")
        self.git("-C", self.repo, "commit", "-qm", "Initial")
        self.git("-C", self.repo, "remote", "add", "origin", self.remote)
        # A normal remote has its default branch already; an unborn HEAD would not answer
        # `ls-remote --symref origin HEAD`, which release.py asks before publishing.
        self.git("-C", self.repo, "push", "-q", "origin", "HEAD:main")
        self.git("-C", self.repo, "symbolic-ref", "refs/remotes/origin/HEAD",
                 "refs/remotes/origin/main")
        for patch in (mock.patch.object(release, "ROOT", self.repo),
                      mock.patch.object(release, "SRC", self.src)):
            patch.start()
            self.addCleanup(patch.stop)

    @staticmethod
    def git(*args):
        return subprocess.run(["git"] + list(args), check=True, capture_output=True,
                              text=True).stdout

    def subject(self, *rev):
        return self.git("-C", self.repo, "log", "-1", "--format=%s", *rev).strip()

    def remote_subject(self, ref="main"):
        return self.git("--git-dir", self.remote, "log", "-1", "--format=%s", ref).strip()

    def remote_version(self):
        return release.get_version(self.git("--git-dir", self.remote, "show",
                                            "main:spaceflex.py"))

    def test_the_bump_commit_reaches_the_remote(self):
        write_source(self.src, "3.0.0")
        with redirect_stdout(io.StringIO()):
            release.commit_bump("3.0.0")
        self.assertEqual(self.subject(), "Release 3.0.0")
        self.assertEqual(self.subject("origin/main"), "Release 3.0.0")
        self.assertEqual(self.remote_version(), "3.0.0", "the tag's target must carry the bump")

    def test_the_release_commit_leaves_a_foreign_staged_file_staged(self):
        foreign = os.path.join(self.repo, "review-notes.md")
        with open(foreign, "w", encoding="utf-8") as f:
            f.write("another agent's work\n")
        self.git("-C", self.repo, "add", "review-notes.md")
        write_source(self.src, "3.0.0")
        with redirect_stdout(io.StringIO()):
            release.commit_bump("3.0.0")
        committed = self.git("-C", self.repo, "show", "--name-only", "--format=",
                             "HEAD").split()
        self.assertEqual(committed, ["spaceflex.py"], "only the bump is committed")
        staged = self.git("-C", self.repo, "diff", "--cached", "--name-only").split()
        self.assertEqual(staged, ["review-notes.md"], "their staged file is untouched")

    def test_a_renamed_remote_default_is_refused(self):
        write_source(self.src, "3.0.0")
        # origin/HEAD still says main, but the bare's HEAD now points at trunk.
        self.git("-C", self.repo, "checkout", "-qb", "trunk")
        self.git("-C", self.repo, "push", "-q", "origin", "trunk")
        self.git("--git-dir", self.remote, "symbolic-ref", "HEAD", "refs/heads/trunk")
        self.git("-C", self.repo, "checkout", "-q", "main")
        with redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as caught:
            release.commit_bump("3.0.0")
        self.assertIn("origin's default branch is 'trunk'", str(caught.exception))
        self.assertEqual(self.subject(), "Initial", "nothing committed locally")
        self.assertEqual(self.remote_subject("trunk"), "Initial")

    def test_a_rejected_push_leaves_the_remote_untouched(self):
        write_source(self.src, "3.0.0")
        with redirect_stdout(io.StringIO()):
            release.commit_bump("3.0.0")
        other = os.path.join(self.dir, "other")
        self.git("clone", "-q", self.remote, other)
        self.git("-C", other, "config", "user.email", "someone@test.invalid")
        self.git("-C", other, "config", "user.name", "Someone Else")
        with open(os.path.join(other, "notes.txt"), "w", encoding="utf-8") as f:
            f.write("moved ahead\n")
        self.git("-C", other, "add", "notes.txt")
        self.git("-C", other, "commit", "-qm", "Move main ahead")
        self.git("-C", other, "push", "-q", "origin", "main")

        write_source(self.src, "3.0.1")
        with redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as caught:
            release.commit_bump("3.0.1")
        self.assertIn("rejected", str(caught.exception))
        self.assertIn("nothing was tagged or published", str(caught.exception))
        self.assertEqual(self.subject(), "Release 3.0.1", "the commit stays local")
        self.assertEqual(self.remote_subject(), "Move main ahead", "the remote must not move")
        self.assertEqual(self.remote_version(), "3.0.0")


if __name__ == "__main__":
    unittest.main()
