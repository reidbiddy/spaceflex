"""Headless tests for the concurrent-chat claim ledger, board and prompt hand-off.

No git, network or real checkout state: every test uses a temporary board and ledger.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import agent_coord as ac


def make_task(task_id, files, symbols=(), status="open", title=None):
    return {
        "id": task_id,
        "title": title or task_id.replace("-", " ").title(),
        "goal": f"Improve {task_id}.",
        "files": list(files),
        "symbols": list(symbols),
        "verify": ["python test_agent_coord.py"],
        "status": status,
    }


class CoordCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="sf_coord_")
        self.dir = Path(self.tmp.name)
        self.board = self.dir / "agent_tasks.json"
        self.ledger = self.dir / "claims.json"
        self.env = mock.patch.dict(os.environ, {
            "SPACEFLEX_AGENT_TASKS": str(self.board),
            "SPACEFLEX_AGENT_CLAIMS": str(self.ledger),
            "SPACEFLEX_CLAIM_TTL_MIN": "90",
        })
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def write_board(self, *tasks):
        self.board.write_text(json.dumps({"version": 1, "tasks": list(tasks)}),
                              encoding="utf-8")

    def stored_claims(self):
        return json.loads(self.ledger.read_text(encoding="utf-8"))["claims"]


class ClaimTest(CoordCase):
    def test_claim_records_the_scope_for_the_chat(self):
        self.write_board(make_task("a", ["release.py"]))
        found, task, claims = ac.claim("a", "chat-1", now=1000)
        self.assertEqual((found["task"], found["agent"]), ("a", "chat-1"))
        self.assertEqual(found["files"], ["release.py"])
        self.assertEqual(found["heartbeat"], 1000)
        self.assertEqual(task["id"], "a")
        self.assertEqual(len(claims), 1)
        self.assertEqual(self.stored_claims(), claims)

    def test_a_second_chat_cannot_take_the_same_workstream(self):
        self.write_board(make_task("a", ["release.py"]))
        ac.claim("a", "chat-1", now=1000)
        with self.assertRaisesRegex(ac.CoordError, "claimed by chat-1"):
            ac.claim("a", "chat-2", now=1005)

    def test_the_same_chat_renews_its_claim_in_place(self):
        self.write_board(make_task("a", ["release.py"]))
        first, _, _ = ac.claim("a", "chat-1", now=1000)
        again, _, claims = ac.claim("a", "chat-1", now=1100)
        self.assertEqual(first["claim"], again["claim"])
        self.assertEqual(again["heartbeat"], 1100)
        self.assertEqual(len(claims), 1)
        self.assertEqual(self.stored_claims()[0]["heartbeat"], 1100)

    def test_two_chats_cannot_take_the_same_exclusive_file(self):
        self.write_board(make_task("a", ["release.py"]),
                         make_task("b", ["release.py", "test_release.py"]))
        ac.claim("a", "chat-1", now=1000)
        with self.assertRaisesRegex(ac.CoordError, "shares release.py"):
            ac.claim("b", "chat-2", now=1000)

    def test_spaceflex_can_be_shared_by_function_scope(self):
        self.write_board(make_task("a", ["spaceflex.py"], ["redact"]),
                         make_task("b", ["spaceflex.py"], ["build_sidebar"]))
        ac.claim("a", "chat-1", now=1000)
        found, _, claims = ac.claim("b", "chat-2", now=1000)
        self.assertEqual(found["task"], "b")
        self.assertEqual(len(claims), 2)

    def test_the_same_function_cannot_be_claimed_twice(self):
        self.write_board(make_task("a", ["spaceflex.py"], ["redact"]),
                         make_task("b", ["spaceflex.py"], ["log_event", "redact"]))
        ac.claim("a", "chat-1", now=1000)
        with self.assertRaisesRegex(ac.CoordError, "redact"):
            ac.claim("b", "chat-2", now=1000)

    def test_sharing_spaceflex_without_function_scopes_is_refused(self):
        self.write_board(make_task("a", ["spaceflex.py"]),
                         make_task("b", ["spaceflex.py"], ["log_event"]))
        ac.claim("a", "chat-1", now=1000)
        with self.assertRaisesRegex(ac.CoordError, "names no functions"):
            ac.claim("b", "chat-2", now=1000)

    def test_an_expired_claim_is_ignored_and_pruned(self):
        self.write_board(make_task("a", ["release.py"]))
        ac.claim("a", "chat-1", now=1000)
        found, _, claims = ac.claim("a", "chat-2", now=1000 + 91 * 60)
        self.assertEqual(found["agent"], "chat-2")
        self.assertEqual(len(claims), 1)
        self.assertEqual(len(self.stored_claims()), 1)

    def test_claiming_a_done_or_blocked_task_is_refused(self):
        self.write_board(make_task("a", ["release.py"], status="done"),
                         make_task("b", ["test_release.py"], status="blocked"))
        for task_id in ("a", "b"):
            with self.assertRaisesRegex(ac.CoordError, "choose an open workstream"):
                ac.claim(task_id, "chat-1", now=1000)

    def test_a_corrupt_ledger_is_an_error_not_a_silent_reset(self):
        self.write_board(make_task("a", ["release.py"]))
        broken = "{not json"
        self.ledger.write_text(broken, encoding="utf-8")
        with self.assertRaisesRegex(ac.CoordError, "not valid JSON"):
            ac.claim("a", "chat-1", now=1000)
        self.assertEqual(self.ledger.read_text(encoding="utf-8"), broken)

    def test_an_abandoned_lock_is_replaced(self):
        self.write_board(make_task("a", ["release.py"]))
        lock = Path(str(self.ledger) + ".lock")
        lock.write_text("1234", encoding="utf-8")
        old = time.time() - 3600
        os.utime(lock, (old, old))
        found, _, _ = ac.claim("a", "chat-1", now=1000)
        self.assertEqual(found["agent"], "chat-1")
        self.assertFalse(lock.exists())

    def test_agent_labels_must_be_shell_safe(self):
        self.write_board(make_task("a", ["release.py"]))
        for bad in ("chat one", "chat;rm", "", "x" * 81):
            with self.assertRaisesRegex(ac.CoordError, "shell-safe"):
                ac.claim("a", bad, now=1000)

    def test_a_missing_board_is_a_clear_error(self):
        with self.assertRaisesRegex(ac.CoordError, "no workstream board"):
            ac.next_assignment("chat-1", now=1000)

    def test_absolute_and_parent_paths_are_refused(self):
        for bad in ("C:\\Windows\\x.py", "/etc/passwd", "../outside.py"):
            self.write_board(make_task("a", [bad]))
            with self.assertRaisesRegex(ac.CoordError, "relative path"):
                ac.load_board(self.board)


class LifecycleTest(CoordCase):
    def test_heartbeat_and_check_require_a_live_claim(self):
        self.write_board(make_task("a", ["release.py"]))
        ac.claim("a", "chat-1", now=1000)
        ac.check("a", "chat-1", now=1001)
        ac.heartbeat("a", "chat-1", now=1200)
        self.assertEqual(self.stored_claims()[0]["heartbeat"], 1200)
        with self.assertRaisesRegex(ac.CoordError, "no live claim"):
            ac.check("a", "chat-2", now=1201)
        with self.assertRaisesRegex(ac.CoordError, "no live claim"):
            ac.check("a", "chat-1", now=1200 + 91 * 60)

    def test_reclaiming_after_a_board_scope_change_updates_the_claim(self):
        self.write_board(make_task("a", ["release.py"]))
        ac.claim("a", "chat-1", now=1000)
        self.write_board(make_task("a", ["release.py", "test_release.py"]))
        found, _, _ = ac.claim("a", "chat-1", now=1001)
        self.assertEqual(found["files"], ["release.py", "test_release.py"])
        self.assertEqual(self.stored_claims()[0]["files"],
                         ["release.py", "test_release.py"])

    def test_check_refuses_after_the_board_scope_changed(self):
        self.write_board(make_task("a", ["spaceflex.py"], ["redact"]))
        ac.claim("a", "chat-1", now=1000)
        self.write_board(make_task("a", ["spaceflex.py"], ["redact", "log_event"]))
        with self.assertRaisesRegex(ac.CoordError, "changed while claimed"):
            ac.check("a", "chat-1", now=1001)

    def test_a_new_claim_sees_the_current_scope_of_an_old_claim(self):
        self.write_board(make_task("a", ["spaceflex.py"], ["redact"]),
                         make_task("b", ["spaceflex.py"], ["build_sidebar"]))
        ac.claim("a", "chat-1", now=1000)
        self.write_board(make_task("a", ["spaceflex.py"], ["redact", "build_sidebar"]),
                         make_task("b", ["spaceflex.py"], ["build_sidebar"]))
        with self.assertRaisesRegex(ac.CoordError, "build_sidebar"):
            ac.claim("b", "chat-2", now=1001)

    def test_release_frees_the_workstream(self):
        self.write_board(make_task("a", ["release.py"]))
        ac.claim("a", "chat-1", now=1000)
        ac.release("a", "chat-1", now=1001)
        self.assertEqual(self.stored_claims(), [])
        ac.claim("a", "chat-2", now=1002)
        self.assertEqual(self.stored_claims()[0]["agent"], "chat-2")

    def test_release_done_retires_the_task(self):
        self.write_board(make_task("a", ["release.py"]))
        ac.claim("a", "chat-1", now=1000)
        ac.release("a", "chat-1", done=True, now=1001)
        self.assertEqual(ac.load_board(self.board)["tasks"][0]["status"], "done")
        with self.assertRaisesRegex(ac.CoordError, "is done"):
            ac.claim("a", "chat-2", now=1002)

    def test_one_label_cannot_hold_two_workstreams(self):
        self.write_board(make_task("a", ["release.py"]),
                         make_task("b", ["test_release.py"]))
        ac.claim("a", "chat-1", now=1000)
        with self.assertRaisesRegex(ac.CoordError, "already holds 'a'"):
            ac.claim("b", "chat-1", now=1000)
        ac.release("a", "chat-1", now=1001)
        found, _, _ = ac.claim("b", "chat-1", now=1002)
        self.assertEqual(found["task"], "b")

    def test_a_scope_refresh_cannot_adopt_a_new_dirty_file(self):
        self.write_board(make_task("a", ["release.py"]))
        ac.claim("a", "chat-1", now=1000)
        self.write_board(make_task("a", ["release.py", "new.py"]))
        with mock.patch.object(ac, "_dirty_paths", return_value={"new.py"}):
            with self.assertRaisesRegex(ac.CoordError, "now includes uncommitted"):
                ac.claim("a", "chat-1", now=1001)
            found, _, _ = ac.claim("a", "chat-1", now=1002, allow_dirty=True)
        self.assertIn("new.py", found["files"])

    def test_next_resume_cannot_adopt_a_new_dirty_file(self):
        self.write_board(make_task("a", ["release.py"]))
        ac.next_assignment("chat-1", now=1000)
        self.write_board(make_task("a", ["release.py", "new.py"]))
        with mock.patch.object(ac, "_dirty_paths", return_value={"new.py"}):
            with self.assertRaisesRegex(ac.CoordError, "now includes uncommitted"):
                ac.next_assignment("chat-1", now=1001, resume=True)

    def test_unknown_spaceflex_symbol_is_rejected(self):
        self.write_board(make_task("a", ["release.py"]))
        with self.assertRaisesRegex(ac.CoordError, "unknown spaceflex.py function"):
            ac.add_task("typo", "Title", "Goal.", ["spaceflex.py"],
                        ["pg_display_typo"], board_file=self.board)
        self.write_board(make_task("typo", ["spaceflex.py"], ["pg_display_typo"]))
        with self.assertRaisesRegex(ac.CoordError, "unknown spaceflex.py function"):
            ac.load_board(self.board)

    def test_release_done_takes_the_board_lock_as_well(self):
        self.write_board(make_task("a", ["release.py"]))
        ac.claim("a", "chat-1", now=1000)
        calls = []
        real = ac._locked

        def spy(path):
            calls.append(Path(path).name)
            return real(path)

        with mock.patch.object(ac, "_locked", spy):
            ac.release("a", "chat-1", done=True, now=1001)
        self.assertIn(self.ledger.name, calls)
        self.assertIn(self.board.name, calls)

    def test_releasing_someone_elses_claim_is_refused(self):
        self.write_board(make_task("a", ["release.py"]))
        ac.claim("a", "chat-1", now=1000)
        with self.assertRaisesRegex(ac.CoordError, "no live claim"):
            ac.release("a", "chat-2", now=1001)


class NextTest(CoordCase):
    def test_next_claims_a_task_and_prints_a_self_contained_prompt(self):
        self.write_board(make_task("a", ["release.py"]))
        found, task, claims, resumed = ac.next_assignment("chat-1", now=1000)
        self.assertFalse(resumed)
        self.assertEqual(task["id"], "a")
        prompt = ac.prompt_for(found, task, claims, now=1000)
        self.assertIn("You are chat-1", prompt)
        self.assertIn("Goal: Improve a.", prompt)
        self.assertIn("release.py", prompt)
        self.assertIn("python agent_coord.py check a --agent chat-1", prompt)
        self.assertIn("python agent_coord.py release a --agent chat-1 --done", prompt)
        self.assertIn("python agent_coord.py heartbeat a --agent chat-1", prompt)
        self.assertIn("never rewrite the whole file", prompt)
        self.assertIn("do not widen it", prompt)
        self.assertEqual(len(self.stored_claims()), 1)

    def test_two_chats_calling_next_get_different_tasks(self):
        self.write_board(make_task("a", ["release.py"]),
                         make_task("b", ["test_release.py"]))
        first = ac.next_assignment("chat-1", now=1000)[1]["id"]
        _, second_task, claims, resumed = ac.next_assignment("chat-2", now=1001)
        self.assertNotEqual(first, second_task["id"])
        self.assertFalse(resumed)
        self.assertEqual(len(claims), 2)

    def test_next_refuses_a_reused_label_and_resume_prints_the_same_task(self):
        self.write_board(make_task("a", ["release.py"]),
                         make_task("b", ["test_release.py"]))
        ac.next_assignment("chat-1", now=1000)
        with self.assertRaisesRegex(ac.CoordError, "already holds"):
            ac.next_assignment("chat-1", now=1001)
        found, task, claims, resumed = ac.next_assignment("chat-1", now=1100, resume=True)
        self.assertTrue(resumed)
        self.assertEqual(task["id"], "a")
        self.assertEqual(found["heartbeat"], 1100)
        self.assertEqual(len(claims), 1)

    def test_next_refuses_when_the_agents_claim_was_retired(self):
        self.write_board(make_task("a", ["release.py"]))
        ac.next_assignment("chat-1", now=1000)
        board = ac.load_board(self.board)
        board["tasks"][0]["status"] = "done"
        self.board.write_text(json.dumps(board), encoding="utf-8")
        with self.assertRaisesRegex(ac.CoordError, "is done"):
            ac.next_assignment("chat-1", now=1001, resume=True)

    def test_next_resumes_the_agents_existing_claim(self):
        self.write_board(make_task("a", ["release.py"]),
                         make_task("b", ["test_release.py"]))
        ac.next_assignment("chat-1", now=1000)
        found, task, claims, resumed = ac.next_assignment("chat-1", now=1100, resume=True)
        self.assertTrue(resumed)
        self.assertEqual(task["id"], "a")
        self.assertEqual(found["heartbeat"], 1100)
        self.assertEqual(len(claims), 1)

    def test_next_skips_claimed_conflicting_done_and_blocked_tasks(self):
        self.write_board(make_task("a", ["spaceflex.py"], ["redact"]),
                         make_task("c", ["spaceflex.py"], ["redact"]),
                         make_task("blocked", ["x.py"], status="blocked"),
                         make_task("done", ["y.py"], status="done"),
                         make_task("b", ["spaceflex.py"], ["build_sidebar"]))
        ac.next_assignment("chat-1", now=1000)
        found, task, _, _ = ac.next_assignment("chat-2", now=1000)
        self.assertEqual(task["id"], "b")
        self.assertEqual(found["agent"], "chat-2")

    def test_next_refuses_when_everything_is_claimed(self):
        self.write_board(make_task("a", ["release.py"]))
        ac.next_assignment("chat-1", now=1000)
        with self.assertRaisesRegex(ac.CoordError, "no unclaimed workstream"):
            ac.next_assignment("chat-2", now=1001)

    def test_prompt_lists_the_other_chats_so_the_agent_knows_what_to_avoid(self):
        self.write_board(make_task("a", ["spaceflex.py"], ["redact"]),
                         make_task("b", ["spaceflex.py"], ["build_sidebar"]))
        first = ac.next_assignment("chat-1", now=1000)
        second = ac.next_assignment("chat-2", now=1000)
        prompt = ac.prompt_for(second[0], second[1], second[2], now=1000)
        self.assertIn("Other chats currently hold:", prompt)
        self.assertIn("chat-1", prompt)
        self.assertIn("redact", prompt)


class DirtyWorktreeTest(CoordCase):
    def test_claim_refuses_a_dirty_task_and_adopts_it_with_allow_dirty(self):
        self.write_board(make_task("a", ["release.py"]))
        with mock.patch.object(ac, "_dirty_paths", return_value={"release.py"}):
            with self.assertRaisesRegex(ac.CoordError, "uncommitted changes"):
                ac.claim("a", "chat-1", now=1000)
            found, _, _ = ac.claim("a", "chat-1", now=1001, allow_dirty=True)
        self.assertEqual(found["task"], "a")

    def test_next_skips_a_dirty_task_and_reports_when_all_are_dirty(self):
        self.write_board(make_task("a", ["release.py"]),
                         make_task("b", ["test_release.py"]))
        with mock.patch.object(ac, "_dirty_paths", return_value={"release.py"}):
            _, task, _, _ = ac.next_assignment("chat-1", now=1000)
        self.assertEqual(task["id"], "b")
        self.write_board(make_task("a", ["release.py"]))
        with mock.patch.object(ac, "_dirty_paths", return_value={"release.py"}):
            with self.assertRaisesRegex(ac.CoordError, "Uncommitted files block"):
                ac.next_assignment("chat-2", now=1000)
            _, task, _, _ = ac.next_assignment("chat-2", now=1001, allow_dirty=True)
        self.assertEqual(task["id"], "a")


class DirtyGitTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="sf_git_")
        self.root = Path(self.tmp.name)
        try:
            created = self.git("init")
        except OSError:
            self.skipTest("git is unavailable")
        if created.returncode != 0:
            self.skipTest("git init failed")
        self.git("config", "user.email", "coord@example.test")
        self.git("config", "user.name", "Coord Test")
        (self.root / "tracked.py").write_text("one\n", encoding="utf-8")
        self.git("add", "tracked.py")
        self.git("commit", "-m", "init")

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=str(self.root),
                              capture_output=True, text=True)

    def test_modified_and_untracked_files_are_reported(self):
        (self.root / "tracked.py").write_text("two\n", encoding="utf-8")
        (self.root / "new.py").write_text("new\n", encoding="utf-8")
        dirty = ac._dirty_paths(self.root)
        self.assertIn("tracked.py", dirty)
        self.assertIn("new.py", dirty)

    def test_rename_reports_the_old_path_as_well(self):
        self.git("mv", "tracked.py", "moved.py")
        dirty = ac._dirty_paths(self.root)
        self.assertIn("tracked.py", dirty, "the moved-away owner must see its file")
        self.assertIn("moved.py", dirty)

    def test_a_staged_only_change_is_dirty(self):
        (self.root / "tracked.py").write_text("two\n", encoding="utf-8")
        self.git("add", "tracked.py")
        self.assertIn("tracked.py", ac._dirty_paths(self.root))


class StatusTest(CoordCase):
    def test_status_shows_a_live_claim_whose_task_left_the_board(self):
        self.write_board(make_task("a", ["release.py"]))
        ac.claim("a", "chat-1", now=1000)
        self.write_board()
        text = ac.status(now=1001)
        self.assertIn("no longer on the board", text)
        self.assertIn("chat-1", text)


class AddTaskTest(CoordCase):
    def test_add_registers_a_new_workstream_and_it_can_be_claimed(self):
        self.write_board(make_task("a", ["release.py"]))
        task = ac.add_task("display-page", "Display page", "Polish the display page.",
                           ["spaceflex.py", "test_sidebar.py"], ["pg_display"],
                           ["python test_sidebar.py"], board_file=self.board)
        self.assertEqual(task["id"], "display-page")
        board = ac.load_board(self.board)
        self.assertEqual(board["tasks"][-1]["files"], ["spaceflex.py", "test_sidebar.py"])
        found, _, claims = ac.claim("display-page", "chat-1", now=1000)
        self.assertEqual(found["task"], "display-page")
        self.assertEqual(len(claims), 1)

    def test_add_refuses_a_duplicate_and_a_bad_id(self):
        self.write_board(make_task("a", ["release.py"]))
        with self.assertRaisesRegex(ac.CoordError, "already on the board"):
            ac.add_task("a", "Again", "Again.", ["release.py"], board_file=self.board)
        for bad in ("Display Page", "", "-bad", "bad_"):
            with self.assertRaisesRegex(ac.CoordError, "lowercase letters"):
                ac.add_task(bad, "Title", "Goal.", ["release.py"], board_file=self.board)

    def test_add_and_release_done_preserve_each_others_task(self):
        self.write_board(make_task("a", ["release.py"]))
        ac.claim("a", "chat-1", now=1000)
        ac.add_task("b", "Second area", "Second goal.", ["test_release.py"],
                    board_file=self.board)
        ac.release("a", "chat-1", done=True, now=1001)
        statuses = {task["id"]: task["status"] for task in ac.load_board(self.board)["tasks"]}
        self.assertEqual(statuses, {"a": "done", "b": "open"})

    def test_add_requires_title_goal_and_files(self):
        self.write_board(make_task("a", ["release.py"]))
        with self.assertRaisesRegex(ac.CoordError, "--title and --goal"):
            ac.add_task("b", "", "Goal.", ["release.py"], board_file=self.board)
        with self.assertRaisesRegex(ac.CoordError, "at least one --files"):
            ac.add_task("b", "Title", "Goal.", [], board_file=self.board)


class CliTest(CoordCase):
    def run_cli(self, *args):
        env = os.environ.copy()
        return subprocess.run([sys.executable, str(Path(ac.__file__)), *args],
                              capture_output=True, text=True, env=env, cwd=str(ac.ROOT))

    def test_next_check_status_release_round_trip(self):
        self.write_board(make_task("a", ["release.py"]))
        assigned = self.run_cli("next", "--agent", "chat-cli")
        self.assertEqual(assigned.returncode, 0, assigned.stderr)
        self.assertIn("You are chat-cli", assigned.stdout)
        self.assertIn("release.py", assigned.stdout)

        status = self.run_cli("status")
        self.assertEqual(status.returncode, 0, status.stderr)
        self.assertIn("chat-cli", status.stdout)

        ok = self.run_cli("check", "a", "--agent", "chat-cli")
        self.assertEqual(ok.returncode, 0, ok.stderr)
        foreign = self.run_cli("check", "a", "--agent", "chat-other")
        self.assertEqual(foreign.returncode, 2)
        self.assertIn("no live claim", foreign.stderr)

        done = self.run_cli("release", "a", "--agent", "chat-cli", "--done")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(ac.load_board(self.board)["tasks"][0]["status"], "done")

        empty = self.run_cli("next", "--agent", "chat-other")
        self.assertEqual(empty.returncode, 2)
        self.assertIn("no unclaimed workstream", empty.stderr)

    def test_add_registers_a_workstream_from_the_cli(self):
        self.write_board(make_task("a", ["release.py"]))
        added = self.run_cli("add", "display-page", "--title", "Display page",
                             "--goal", "Polish the display page.",
                             "--files", "spaceflex.py,test_sidebar.py",
                             "--symbols", "pg_display",
                             "--verify", "python test_sidebar.py")
        self.assertEqual(added.returncode, 0, added.stderr)
        self.assertIn("display-page", added.stdout)
        self.assertEqual(ac.load_board(self.board)["tasks"][-1]["id"], "display-page")

    def test_claim_prints_the_assignment_prompt(self):
        self.write_board(make_task("a", ["release.py"]))
        claimed = self.run_cli("claim", "a", "--agent", "chat-cli")
        self.assertEqual(claimed.returncode, 0, claimed.stderr)
        self.assertIn("Goal: Improve a.", claimed.stdout)
        self.assertIn("python test_agent_coord.py", claimed.stdout)
        self.assertIn("python agent_coord.py check a --agent chat-cli", claimed.stdout)

    def test_conflicting_claim_exits_nonzero_with_a_reason(self):
        self.write_board(make_task("a", ["release.py"]),
                         make_task("b", ["test_release.py"]))
        self.assertEqual(self.run_cli("claim", "a", "--agent", "one").returncode, 0)
        clash = self.run_cli("claim", "a", "--agent", "two")
        self.assertEqual(clash.returncode, 2)
        self.assertIn("claimed by one", clash.stderr)


class ConcurrencyTest(CoordCase):
    def test_eight_processes_never_share_a_task(self):
        self.write_board(*[make_task(f"t{i}", [f"file{i}.py"]) for i in range(8)])
        script = ("import sys\n"
                  "import agent_coord as ac\n"
                  "found, task, claims, resumed = ac.next_assignment(sys.argv[1])\n"
                  "print(task['id'])\n")
        env = os.environ.copy()
        procs = [subprocess.Popen(
            [sys.executable, "-c", script, f"chat-{i}"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            env=env, cwd=str(ac.ROOT)) for i in range(8)]
        results = [proc.communicate(timeout=60) for proc in procs]
        for proc, (out, err) in zip(procs, results):
            self.assertEqual(proc.returncode, 0, err)
        tasks = [out.strip() for out, _err in results]
        self.assertEqual(len(tasks), len(set(tasks)), f"duplicate assignments: {tasks}")
        self.assertEqual(sorted(tasks), [f"t{i}" for i in range(8)])
        self.assertEqual(len(self.stored_claims()), 8)


class ShippedBoardTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(ac.__file__).resolve().parent
        self.board = ac.load_board(self.root / "agent_tasks.json")
        self.source = (self.root / "spaceflex.py").read_text(encoding="utf-8")

    def test_the_board_has_distinct_lowercase_ids(self):
        ids = [task["id"] for task in self.board["tasks"]]
        self.assertGreaterEqual(len(ids), 4)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(all(re.fullmatch(r"[a-z0-9-]+", task_id) for task_id in ids))

    def test_every_workstream_can_run_at_once(self):
        claims = [{"task": t["id"], "agent": f"chat-{i}", "files": t["files"],
                   "symbols": t["symbols"]}
                  for i, t in enumerate(self.board["tasks"])]
        for index, first in enumerate(claims):
            for second in claims[index + 1:]:
                self.assertIsNone(ac.conflict_reason(first, second),
                                  f"{first['task']} overlaps {second['task']}")

    def test_every_named_spaceflex_function_still_exists(self):
        for task in self.board["tasks"]:
            if "spaceflex.py" not in task["files"]:
                continue
            self.assertTrue(task["symbols"], f"{task['id']} owns spaceflex.py with no symbols")
            for symbol in task["symbols"]:
                self.assertRegex(
                    self.source, rf"(?m)^\s*def {re.escape(symbol)}\(",
                    f"{task['id']} names missing spaceflex.py function {symbol}")

    def test_every_named_file_exists(self):
        for task in self.board["tasks"]:
            for name in task["files"]:
                self.assertTrue((self.root / name).exists(),
                                f"{task['id']} names missing file {name}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
