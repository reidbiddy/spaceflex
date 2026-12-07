#!/usr/bin/env python3
"""One owner per workstream for concurrent agent chats in this checkout.

`agent_tasks.json` is the shared board: workstreams, their files, the functions they own
inside the single-file app, a goal and the commands that verify the change.
`.agent-claims.json` is the local ledger (ignored by git): which chat holds which
workstream and when it last showed a heartbeat.

A claim is granted only when it does not overlap a live claim and its files have no
uncommitted edits from another chat. `spaceflex.py` is the one file two chats may share,
and only when both claims name different functions; every other file is exclusive. `next`
atomically claims one free workstream and prints the prompt for that chat, so two chats
starting together cannot be pointed at the same work. A label that already holds a claim
is refused unless it passes --resume; a different area can be registered with add.

CLI (run from the repo root):

    python agent_coord.py status
    python agent_coord.py next --agent chat-a [--resume] [--allow-dirty]
    python agent_coord.py add <workstream> --title ... --goal ... --files a,b
    python agent_coord.py claim <workstream> --agent chat-a [--allow-dirty]
    python agent_coord.py check <workstream> --agent chat-a
    python agent_coord.py heartbeat <workstream> --agent chat-a
    python agent_coord.py release <workstream> --agent chat-a [--done]

Exit codes: 0 success, 2 refused or nothing available, 1 unexpected error.

Env overrides (tests and unusual checkouts):
SPACEFLEX_AGENT_TASKS, SPACEFLEX_AGENT_CLAIMS, SPACEFLEX_CLAIM_TTL_MIN.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent
TASKS_FILE = "agent_tasks.json"
LEDGER_FILE = ".agent-claims.json"
ENTRY_FILE = "spaceflex.py"          # the only file two claims may share, by function
STATUSES = ("open", "done", "blocked")
LOCK_STALE_SECONDS = 120             # an abandoned lock older than this is removed
LOCK_TIMEOUT_SECONDS = 30            # long enough for two short git checks under a claim


class CoordError(Exception):
    """A refusal the user can act on (conflict, expired claim, bad board)."""


def _path(env_name, default):
    value = os.environ.get(env_name)
    return Path(value) if value else ROOT / default


def tasks_path():
    return _path("SPACEFLEX_AGENT_TASKS", TASKS_FILE)


def ledger_path():
    return _path("SPACEFLEX_AGENT_CLAIMS", LEDGER_FILE)


def claim_ttl():
    try:
        minutes = float(os.environ.get("SPACEFLEX_CLAIM_TTL_MIN", 90))
    except ValueError as exc:
        raise CoordError("SPACEFLEX_CLAIM_TTL_MIN must be a number") from exc
    if minutes <= 0:
        raise CoordError("SPACEFLEX_CLAIM_TTL_MIN must be positive")
    return minutes * 60


# ---- files and validation

def _read_json(path, default):
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return default
    except OSError as exc:
        raise CoordError(f"cannot read {path}: {exc}") from exc
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise CoordError(f"{path} is not valid JSON ({exc}); fix it instead of deleting it") from exc
    if not isinstance(data, dict):
        raise CoordError(f"{path} must contain a JSON object")
    return data


def _write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        os.replace(tmp, path)
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass


@contextmanager
def _locked(path):
    """Serialize ledger/board changes; the lock is a create-exclusive file."""
    lock = Path(str(path) + ".lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            token = f"{os.getpid()}:{uuid.uuid4().hex}"
            os.write(fd, token.encode("ascii"))
            break
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > LOCK_STALE_SECONDS:
                    lock.unlink()
                    continue
            except FileNotFoundError:
                continue
            if time.monotonic() >= deadline:
                raise CoordError(
                    f"{lock.name} is stuck; if no chat is running, delete it and retry")
            time.sleep(0.05)
    try:
        yield
    finally:
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            # only remove the lock we created: a stale-lock sweep may have replaced it
            if lock.read_text(encoding="ascii") == token:
                lock.unlink()
        except (OSError, UnicodeDecodeError):
            pass


def _relpath(raw):
    text = str(raw or "").strip().replace("\\", "/")
    path = Path(text)
    # WindowsPath('/etc/passwd') is rooted but not absolute, and 'C:x' is drive-relative;
    # both must be refused so a claim can never point outside the checkout
    rooted = text.startswith("/") or (len(text) > 1 and text[1] == ":")
    if not text or rooted or path.is_absolute() or any(part == ".." for part in path.parts):
        raise CoordError(f"{raw!r} is not a relative path inside the repo")
    clean = "/".join(part for part in path.parts if part not in ("", "."))
    if not clean:
        raise CoordError(f"{raw!r} is not a file path")
    return clean


def _symbols(raw):
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise CoordError("symbols must be a JSON list")
    out = []
    for item in raw:
        name = str(item).strip()
        if name and name not in out:
            out.append(name)
    return out


_FUNCTIONS = None


def _spaceflex_functions():
    """Every function/method name in spaceflex.py, for validating owned symbols."""
    global _FUNCTIONS
    if _FUNCTIONS is None:
        try:
            source = (ROOT / ENTRY_FILE).read_text(encoding="utf-8")
        except OSError as exc:
            raise CoordError(f"cannot read {ROOT / ENTRY_FILE} to validate symbols: {exc}") from exc
        _FUNCTIONS = set(re.findall(r"(?m)^\s*def (\w+)\(", source))
    return _FUNCTIONS


def _validate_task_symbols(task):
    owns_entry = any(name.casefold() == ENTRY_FILE.casefold() for name in task["files"])
    if not owns_entry or not task["symbols"]:
        return
    missing = [name for name in task["symbols"] if name not in _spaceflex_functions()]
    if missing:
        raise CoordError(
            f"task '{task['id']}' names unknown spaceflex.py function(s) "
            f"{', '.join(missing)}; if the work adds new functions, declare no symbols "
            f"to own the whole file instead")


def _agent_name(agent):
    text = str(agent or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,79}", text):
        raise CoordError("--agent needs a short, shell-safe chat label, e.g. chat-a")
    return text


def load_board(path=None):
    path = Path(path) if path else tasks_path()
    if not path.exists():
        raise CoordError(f"no workstream board at {path}; run from the checkout that has {TASKS_FILE}")
    data = _read_json(path, {"version": 1, "tasks": []})
    tasks = data.get("tasks")
    if not isinstance(tasks, list):
        raise CoordError(f"{path} must have a 'tasks' list")
    seen = set()
    clean = []
    for entry in tasks:
        if not isinstance(entry, dict):
            raise CoordError(f"{path}: every task must be an object")
        task_id = str(entry.get("id") or "").strip()
        if not task_id or task_id in seen or any(c not in "abcdefghijklmnopqrstuvwxyz0123456789-"
                                                 for c in task_id):
            raise CoordError(f"{path}: invalid or duplicate task id {task_id!r}")
        seen.add(task_id)
        status = str(entry.get("status") or "open").strip()
        if status not in STATUSES:
            raise CoordError(f"{path}: task '{task_id}' has unknown status {status!r}")
        files = entry.get("files")
        if not isinstance(files, list) or not files:
            raise CoordError(f"{path}: task '{task_id}' needs a non-empty 'files' list")
        title = str(entry.get("title") or "").strip()
        goal = str(entry.get("goal") or "").strip()
        if not title or not goal:
            raise CoordError(f"{path}: task '{task_id}' needs 'title' and 'goal'")
        verify = entry.get("verify") or []
        if not isinstance(verify, list) or any(not isinstance(v, str) or not v.strip()
                                               for v in verify):
            raise CoordError(f"{path}: task '{task_id}' has a bad 'verify' list")
        task = {
            "id": task_id,
            "title": title,
            "goal": goal,
            "files": [_relpath(f) for f in files],
            "symbols": _symbols(entry.get("symbols")),
            "verify": [v.strip() for v in verify],
            "status": status,
        }
        _validate_task_symbols(task)
        clean.append(task)
    return {"version": 1, "tasks": clean}


def load_ledger(path=None):
    path = Path(path) if path else ledger_path()
    data = _read_json(path, {"version": 1, "claims": []})
    claims = data.get("claims", [])
    if not isinstance(claims, list):
        raise CoordError(f"{path} must have a 'claims' list")
    clean = []
    for claim in claims:
        if not isinstance(claim, dict):
            raise CoordError(f"{path}: every claim must be an object")
        try:
            task = str(claim["task"]).strip()
            agent = _agent_name(claim["agent"])
            files = [_relpath(f) for f in claim["files"]]
            symbols = _symbols(claim.get("symbols"))
            started = float(claim["started"])
            heartbeat = float(claim["heartbeat"])
            claim_id = str(claim.get("claim") or "").strip() or "?"
        except (KeyError, TypeError, ValueError) as exc:
            raise CoordError(f"{path}: a claim is malformed ({exc})") from exc
        clean.append({"task": task, "agent": agent, "files": files, "symbols": symbols,
                      "started": started, "heartbeat": heartbeat, "claim": claim_id})
    return {"version": 1, "claims": clean}


def _find_task(board, task_id):
    for task in board["tasks"]:
        if task["id"] == task_id:
            return task
    raise CoordError(f"no workstream '{task_id}' on the board; run status")


def _live(claims, now, ttl):
    return [claim for claim in claims if now - float(claim["heartbeat"]) < ttl]


def _effective(claim, board):
    """The claim's scope as the board defines it now, not as it was when claimed."""
    for task in board["tasks"]:
        if task["id"] == claim["task"]:
            return {**claim, "files": task["files"], "symbols": task["symbols"]}
    return claim


def _dirty_paths(repo_root):
    """Repo-relative files with uncommitted edits or untracked content (empty outside git)."""
    root = str(Path(repo_root))
    try:
        # --no-renames: a moved-away file must show as deleted, or its old owner looks clean
        diff = subprocess.run(["git", "diff", "--name-only", "--no-renames", "-z", "HEAD"],
                              cwd=root, capture_output=True, timeout=5)
        untracked = subprocess.run(
            ["git", "ls-files", "--others", "--exclude-standard", "-z"],
            cwd=root, capture_output=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return set()
    if diff.returncode != 0 or untracked.returncode != 0:
        return set()                 # not a git checkout: no ownership signal to apply
    dirty = set()
    for blob in (diff.stdout, untracked.stdout):
        for raw in blob.decode("utf-8", "replace").split("\0"):
            if raw:
                dirty.add(Path(raw.replace("\\", "/")).as_posix().casefold())
    return dirty


def _dirty_overlap(task, dirty):
    return sorted(name for name in task["files"] if name.casefold() in dirty)


def _newly_dirty(existing, task, board):
    """Dirty files a refresh would add to an existing claim (its old files are its own)."""
    old = {name.casefold() for name in existing["files"]}
    added = [name for name in task["files"] if name.casefold() not in old]
    return _dirty_overlap({"files": added}, _dirty_paths(board.parent))


def conflict_reason(first, second):
    """Why these two claims cannot run together, or None when their scopes are disjoint."""
    if first["task"] == second["task"]:
        return f"workstream '{first['task']}' is already claimed by {second['agent']}"
    first_files = {name.casefold() for name in first["files"]}
    second_files = {name.casefold() for name in second["files"]}
    shared = sorted(first_files & second_files)
    if not shared:
        return None
    exclusive = [name for name in shared if name != ENTRY_FILE.casefold()]
    if exclusive:
        return (f"shares {', '.join(exclusive)} with {second['agent']} on "
                f"'{second['task']}'")
    if not first["symbols"] or not second["symbols"]:
        return (f"shares spaceflex.py with {second['agent']} on '{second['task']}' "
                f"and one side names no functions")
    both = sorted(set(first["symbols"]) & set(second["symbols"]))
    if both:
        return (f"owns spaceflex.py function(s) {', '.join(both)} with {second['agent']} "
                f"on '{second['task']}'")
    return None


def _candidate(task, agent, now):
    return {
        "task": task["id"],
        "agent": agent,
        "files": list(task["files"]),
        "symbols": list(task["symbols"]),
        "started": now,
        "heartbeat": now,
        "claim": uuid.uuid4().hex[:8],
    }


def claim(task_id, agent, board_file=None, ledger_file=None, now=None, allow_dirty=False):
    """Claim an open workstream for one chat. Returns (claim, task, all live claims)."""
    board = Path(board_file) if board_file else tasks_path()
    ledger = Path(ledger_file) if ledger_file else ledger_path()
    agent = _agent_name(agent)
    task_id = str(task_id).strip()
    now = time.time() if now is None else float(now)
    ttl = claim_ttl()
    with _locked(ledger):
        board_data = load_board(board)
        task = _find_task(board_data, task_id)
        if task["status"] != "open":
            raise CoordError(f"'{task_id}' is {task['status']}; choose an open workstream")
        ledger_data = load_ledger(ledger)
        claims = _live(ledger_data["claims"], now, ttl)
        effective = {c["claim"]: _effective(c, board_data) for c in claims}
        existing = next((c for c in claims if c["task"] == task_id), None)
        other_mine = next((c for c in claims
                           if c["agent"] == agent and c["task"] != task_id), None)
        if other_mine:
            raise CoordError(f"{agent} already holds '{other_mine['task']}'; release it "
                             f"before claiming another workstream")
        if existing and existing["agent"] == agent:
            if existing["files"] != task["files"] or existing["symbols"] != task["symbols"]:
                if not allow_dirty:
                    dirty = _newly_dirty(existing, task, board)
                    if dirty:
                        raise CoordError(f"'{task_id}' now includes uncommitted file(s) "
                                         f"{', '.join(dirty)}; use --allow-dirty only if "
                                         f"those changes are yours")
                candidate = {**existing, "files": task["files"],
                             "symbols": task["symbols"]}
                for other in claims:
                    if other is existing:
                        continue
                    reason = conflict_reason(candidate, effective[other["claim"]])
                    if reason:
                        raise CoordError(f"'{task_id}' changed on the board and now "
                                         f"conflicts: {reason}")
                existing["files"] = task["files"]
                existing["symbols"] = task["symbols"]
            existing["heartbeat"] = now
            _write_json(ledger, {"version": 1, "claims": claims})
            return existing, task, claims
        if existing:
            raise CoordError(f"'{task_id}' is claimed by {existing['agent']}; "
                             f"run status and take another workstream")
        if not allow_dirty:
            dirty = _dirty_overlap(task, _dirty_paths(board.parent))
            if dirty:
                raise CoordError(f"'{task_id}' has uncommitted changes in "
                                 f"{', '.join(dirty)}; another chat may be working there. "
                                 f"Use --allow-dirty only if those changes are yours")
        candidate = _candidate(task, agent, now)
        for other in claims:
            reason = conflict_reason(candidate, effective[other["claim"]])
            if reason:
                raise CoordError(f"cannot claim '{task_id}': {reason}")
        claims.append(candidate)
        _write_json(ledger, {"version": 1, "claims": claims})
        return candidate, task, claims


def heartbeat(task_id, agent, ledger_file=None, now=None):
    agent = _agent_name(agent)
    ledger = Path(ledger_file) if ledger_file else ledger_path()
    now = time.time() if now is None else float(now)
    ttl = claim_ttl()
    with _locked(ledger):
        ledger_data = load_ledger(ledger)
        claims = _live(ledger_data["claims"], now, ttl)
        found = next((c for c in claims if c["task"] == task_id and c["agent"] == agent), None)
        if not found:
            raise CoordError(f"no live claim on '{task_id}' for {agent}; "
                             f"run claim first or stop and report")
        found["heartbeat"] = now
        _write_json(ledger, {"version": 1, "claims": claims})
        return found


def release(task_id, agent, done=False, board_file=None, ledger_file=None, now=None):
    agent = _agent_name(agent)
    board = Path(board_file) if board_file else tasks_path()
    ledger = Path(ledger_file) if ledger_file else ledger_path()
    now = time.time() if now is None else float(now)
    ttl = claim_ttl()
    with _locked(ledger):
        ledger_data = load_ledger(ledger)
        claims = _live(ledger_data["claims"], now, ttl)
        found = next((c for c in claims if c["task"] == task_id and c["agent"] == agent), None)
        if not found:
            raise CoordError(f"no live claim on '{task_id}' for {agent}; "
                             f"nothing to release")
        claims.remove(found)
        _write_json(ledger, {"version": 1, "claims": claims})
        if done:
            # the board has its own lock (shared with add_task); taking only the ledger
            # lock here used to lose a workstream registered at the same moment
            with _locked(board):
                board_data = load_board(board)
                _find_task(board_data, task_id)["status"] = "done"
                _write_json(board, board_data)
        return found


def check(task_id, agent, board_file=None, ledger_file=None, now=None):
    """Read-only guard before edits or a commit: the claim must exist and not clash."""
    agent = _agent_name(agent)
    board = Path(board_file) if board_file else tasks_path()
    ledger = Path(ledger_file) if ledger_file else ledger_path()
    now = time.time() if now is None else float(now)
    board_data = load_board(board)
    task = _find_task(board_data, task_id)
    if task["status"] != "open":
        raise CoordError(f"'{task_id}' is {task['status']}; finish or release the claim")
    ledger_data = load_ledger(ledger)
    claims = _live(ledger_data["claims"], now, claim_ttl())
    found = next((c for c in claims if c["task"] == task_id and c["agent"] == agent), None)
    if not found:
        raise CoordError(f"no live claim on '{task_id}' for {agent}; "
                         f"do not edit until you hold a claim")
    if found["files"] != task["files"] or found["symbols"] != task["symbols"]:
        raise CoordError(f"the board scope for '{task_id}' changed while claimed; "
                         f"run `python agent_coord.py claim {task_id} --agent {agent}` "
                         f"to refresh it")
    mine = _effective(found, board_data)
    for other in claims:
        if other is found:
            continue
        reason = conflict_reason(mine, _effective(other, board_data))
        if reason:
            raise CoordError(f"claim '{task_id}' is no longer safe: {reason}")
    return found


def next_assignment(agent, board_file=None, ledger_file=None, now=None,
                    resume=False, allow_dirty=False):
    """Claim one free workstream for a fresh chat label.

    A label that already holds a claim is refused unless resume=True, so two chats given
    the same label cannot be handed the same assignment by a repeated `next`.
    Returns (claim, task, all live claims, resumed).
    """
    agent = _agent_name(agent)
    board = Path(board_file) if board_file else tasks_path()
    ledger = Path(ledger_file) if ledger_file else ledger_path()
    now = time.time() if now is None else float(now)
    ttl = claim_ttl()
    with _locked(ledger):
        board_data = load_board(board)
        ledger_data = load_ledger(ledger)
        claims = _live(ledger_data["claims"], now, ttl)
        effective = [_effective(c, board_data) for c in claims]
        mine = [c for c in claims if c["agent"] == agent]
        if mine:
            found = mine[0]
            if not resume:
                raise CoordError(
                    f"{agent} already holds '{found['task']}'; next is for a new chat. "
                    f"Resume with `python agent_coord.py next --agent {agent} --resume`, "
                    f"or release it first. Do not reuse one label for two chats")
            task = _find_task(board_data, found["task"])
            if task["status"] != "open":
                raise CoordError(f"your claim on '{task['id']}' is {task['status']}; "
                                 f"release it before starting another workstream")
            if found["files"] != task["files"] or found["symbols"] != task["symbols"]:
                if not allow_dirty:
                    dirty = _newly_dirty(found, task, board)
                    if dirty:
                        raise CoordError(f"'{task['id']}' now includes uncommitted file(s) "
                                         f"{', '.join(dirty)}; use --allow-dirty only if "
                                         f"those changes are yours")
                candidate = {**found, "files": task["files"], "symbols": task["symbols"]}
                for other in effective:
                    if other["claim"] == found["claim"]:
                        continue
                    reason = conflict_reason(candidate, other)
                    if reason:
                        raise CoordError(f"your workstream changed on the board and now "
                                         f"conflicts: {reason}; release and coordinate")
                found["files"] = task["files"]
                found["symbols"] = task["symbols"]
            found["heartbeat"] = now
            _write_json(ledger, {"version": 1, "claims": claims})
            return found, task, claims, True
        dirty = set() if allow_dirty else _dirty_paths(board.parent)
        dirty_blocked = []
        for task in board_data["tasks"]:
            if task["status"] != "open":
                continue
            if any(c["task"] == task["id"] for c in claims):
                continue
            if not allow_dirty:
                overlap = _dirty_overlap(task, dirty)
                if overlap:
                    dirty_blocked.append(f"{task['id']} ({', '.join(overlap)})")
                    continue
            candidate = _candidate(task, agent, now)
            if any(conflict_reason(candidate, other) for other in effective):
                continue
            claims.append(candidate)
            _write_json(ledger, {"version": 1, "claims": claims})
            return candidate, task, claims, False
        message = ("no unclaimed workstream is available; open tasks are claimed and the "
                   "rest are done or blocked. Run status, release finished work, or "
                   "register an area with `add` — do not start a duplicate task")
        if dirty_blocked:
            message += (" Uncommitted files block: " + "; ".join(dirty_blocked)
                        + ". Use --allow-dirty only if those changes are yours")
        raise CoordError(message)


# ---- reporting

def add_task(task_id, title, goal, files, symbols=(), verify=(), board_file=None):
    """Register a workstream that is not on the board yet, atomically."""
    board = Path(board_file) if board_file else tasks_path()
    task_id = str(task_id or "").strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", task_id):
        raise CoordError("a task id is lowercase letters, digits and hyphens, e.g. display-page")
    title = str(title or "").strip()
    goal = str(goal or "").strip()
    if not title or not goal:
        raise CoordError("a new workstream needs --title and --goal")
    if isinstance(files, str):
        files = [part for part in files.split(",") if part.strip()]
    if not files:
        raise CoordError("a new workstream needs at least one --files path")
    if isinstance(symbols, str):
        symbols = [part for part in symbols.split(",") if part.strip()]
    task = {
        "id": task_id,
        "title": title,
        "goal": goal,
        "files": [_relpath(name) for name in files],
        "symbols": _symbols(list(symbols)),
        "verify": [str(cmd).strip() for cmd in verify if str(cmd).strip()],
        "status": "open",
    }
    _validate_task_symbols(task)
    with _locked(board):
        board_data = load_board(board)
        if any(existing["id"] == task_id for existing in board_data["tasks"]):
            raise CoordError(f"workstream '{task_id}' is already on the board")
        board_data["tasks"].append(task)
        _write_json(board, board_data)
    return task


def _scope_lines(task):
    lines = []
    for name in task["files"]:
        if name.casefold() == ENTRY_FILE.casefold():
            continue
        lines.append(name)
    if any(name.casefold() == ENTRY_FILE.casefold() for name in task["files"]):
        lines.append(f"spaceflex.py functions: {', '.join(task['symbols']) or '(whole file)'}")
    return lines


def _age(seconds):
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    return f"{seconds // 3600}h"


def prompt_for(claim, task, claims, now=None):
    """The assignment a chat receives. Keep it self-contained: it is the only prompt."""
    now = time.time() if now is None else float(now)
    others = [c for c in claims if c is not claim and c["task"] != claim["task"]]
    lines = [
        f"You are {claim['agent']} on the SpaceFlex workstream "
        f"\"{task['title']}\" ({task['id']}).",
        f"Claim {claim['claim']}, heartbeat {_age(now - claim['heartbeat'])} ago. "
        f"This assignment is yours alone; do not pick or edit another workstream.",
        "",
        f"Goal: {task['goal']}",
        "",
        "Edit only:",
    ]
    scope = _scope_lines(task)
    lines.extend(f"  - {line}" for line in scope)
    lines += ["", "Verify with:"]
    if task["verify"]:
        lines.extend(f"  - {cmd}" for cmd in task["verify"])
    else:
        lines.append("  - (no command listed; use your judgement and report what you ran)")
    if others:
        lines += ["", "Other chats currently hold:"]
        for other in others:
            where = ", ".join(other["files"])
            if other["symbols"]:
                where += f" (functions: {', '.join(other['symbols'])})"
            lines.append(f"  - {other['agent']} on '{other['task']}': {where}")
    lines += [
        "",
        "Rules:",
        f"  - Run `python agent_coord.py check {task['id']} --agent {claim['agent']}` "
        "before editing and before committing.",
        f"  - If the change needs a file or function outside this scope, stop and run "
        f"`python agent_coord.py release {task['id']} --agent {claim['agent']}`; do not widen it.",
        f"  - Long run: run `python agent_coord.py heartbeat {task['id']} --agent "
        f"{claim['agent']}` at least hourly; claims expire after 90 minutes without one.",
        "  - In spaceflex.py use targeted replacements only; never rewrite the whole file, "
        "because another chat may hold different functions in it.",
        "  - Never stage, revert or commit files you did not change; another chat may be "
        "working in this checkout.",
        "  - Keep every existing test green; run `python -m py_compile spaceflex.py` first.",
        "",
        "Finish:",
        f"  python agent_coord.py release {task['id']} --agent {claim['agent']} --done",
    ]
    return "\n".join(lines)


def status(now=None):
    board = load_board()
    ledger = load_ledger()
    now = time.time() if now is None else float(now)
    ttl = claim_ttl()
    claims = _live(ledger["claims"], now, ttl)
    live_ids = {c["claim"] for c in claims}
    stale = [c for c in ledger["claims"] if c["claim"] not in live_ids]
    by_task = {c["task"]: c for c in claims}
    width = max([len(t["id"]) for t in board["tasks"]] + [4])
    lines = [f"{'TASK'.ljust(width)}  BOARD    CLAIM",
             f"{'-' * width}  -------  -----"]
    for task in board["tasks"]:
        held = by_task.get(task["id"])
        state = (f"{held['agent']} ({_age(now - held['heartbeat'])} ago)"
                 if held else "-")
        lines.append(f"{task['id'].ljust(width)}  {task['status'].ljust(7)}  {state}")
    known = {task["id"] for task in board["tasks"]}
    orphans = [c for c in claims if c["task"] not in known]
    if orphans:
        lines += ["", "Live claims for tasks no longer on the board:"]
        for claim in orphans:
            lines.append(f"  {claim['task']} — {claim['agent']} (claim {claim['claim']})")
    if stale:
        lines += ["", "Ignored stale claims:"]
        for claim in stale:
            lines.append(f"  {claim['task']} — {claim['agent']}, "
                         f"last heartbeat {_age(now - claim['heartbeat'])} ago")
    if not claims and not stale:
        lines += ["", "No active claims. Start with: python agent_coord.py next --agent <chat>"]
    return "\n".join(lines)


# ---- command line

def _parser():
    parser = argparse.ArgumentParser(
        description="One owner per SpaceFlex workstream for concurrent agent chats.")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="show the board and who holds each workstream")

    p_next = sub.add_parser("next", help="claim one free workstream and print its prompt")
    p_next.add_argument("--agent", required=True, help="this chat's unique label")
    p_next.add_argument("--resume", action="store_true",
                        help="reprint and renew this label's existing claim")
    p_next.add_argument("--allow-dirty", action="store_true",
                        help="adopt uncommitted files that are yours")

    p_claim = sub.add_parser("claim", help="claim or renew a workstream you choose")
    p_claim.add_argument("task")
    p_claim.add_argument("--agent", required=True)
    p_claim.add_argument("--allow-dirty", action="store_true",
                         help="adopt uncommitted files that are yours")

    p_add = sub.add_parser("add", help="register a workstream the board does not have")
    p_add.add_argument("task")
    p_add.add_argument("--title", required=True)
    p_add.add_argument("--goal", required=True)
    p_add.add_argument("--files", required=True,
                       help="comma-separated repo-relative paths")
    p_add.add_argument("--symbols", default="",
                       help="comma-separated spaceflex.py functions this task owns")
    p_add.add_argument("--verify", action="append", default=[],
                       help="verification command; repeat for more")

    p_check = sub.add_parser("check", help="verify your claim before editing or committing")
    p_check.add_argument("task")
    p_check.add_argument("--agent", required=True)

    p_beat = sub.add_parser("heartbeat", help="keep a long-running claim alive")
    p_beat.add_argument("task")
    p_beat.add_argument("--agent", required=True)

    p_release = sub.add_parser("release", help="release a claim; --done retires the task")
    p_release.add_argument("task")
    p_release.add_argument("--agent", required=True)
    p_release.add_argument("--done", action="store_true")
    return parser


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        if args.command == "status":
            print(status())
        elif args.command == "next":
            found, task, claims, resumed = next_assignment(
                args.agent, resume=args.resume, allow_dirty=args.allow_dirty)
            if resumed:
                print("agent_coord: resuming this label's existing claim", file=sys.stderr)
            print(prompt_for(found, task, claims))
        elif args.command == "claim":
            found, task, claims = claim(args.task, args.agent,
                                        allow_dirty=args.allow_dirty)
            print(f"claimed '{task['id']}' for {args.agent} (claim {found['claim']})",
                  file=sys.stderr)
            print(prompt_for(found, task, claims))
        elif args.command == "add":
            task = add_task(args.task, args.title, args.goal, args.files,
                            args.symbols, args.verify)
            print(f"added workstream '{task['id']}'; claim it with: "
                  f"python agent_coord.py claim {task['id']} --agent <chat>")
        elif args.command == "check":
            found = check(args.task, args.agent)
            print(f"ok: {args.agent} holds '{args.task}' (claim {found['claim']})")
        elif args.command == "heartbeat":
            found = heartbeat(args.task, args.agent)
            print(f"heartbeat: '{args.task}' renewed for {args.agent}")
        elif args.command == "release":
            release(args.task, args.agent, done=args.done)
            print(f"released '{args.task}' for {args.agent}"
                  + (" and marked it done" if args.done else ""))
        return 0
    except CoordError as exc:
        print(f"agent_coord: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
