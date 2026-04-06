#!/usr/bin/env python3
"""
Hermes repo learning orchestrator.

Sequentially clones/pulls repos and runs Hermes on each until satisfied.
"""
import json
import os
import subprocess
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List

HERMES_HOME = Path(os.path.expanduser("~/.hermes"))
HERMES_AGENT_DIR = HERMES_HOME / "hermes-agent"
HERMES_PYTHON = HERMES_AGENT_DIR / "venv" / "bin" / "python"
if not HERMES_PYTHON.exists():
    HERMES_PYTHON = Path("/usr/bin/python3")
REPO_LIST_PATH = HERMES_HOME / "cron" / "hermes_repo_list.txt"
STATE_PATH = HERMES_HOME / "cron" / "hermes_repo_state.json"
NOTES_DIR = HERMES_HOME / "cron" / "learning_notes"
REPO_BASE_DIR = HERMES_HOME / "repos" / "hermes-learning"
LOG_PATH = HERMES_HOME / "logs" / "hermes_repo_learn.log"

MAX_TURNS = int(os.environ.get("HERMES_REPO_MAX_TURNS", "10"))
MAX_ITERATIONS_PER_REPO = int(os.environ.get("HERMES_REPO_MAX_ITERS", "1"))
SLEEP_BETWEEN_ITERS = float(os.environ.get("HERMES_REPO_SLEEP", "0"))
MAX_REPOS_PER_RUN = int(os.environ.get("HERMES_REPO_MAX_REPOS_PER_RUN", "2"))
RUN_TIMEOUT_SECONDS = int(os.environ.get("HERMES_REPO_RUN_TIMEOUT", "300"))

SATISFIED_MARKER = "HERMES_SATISFIED"
MORE_MARKER = "HERMES_MORE"


def _now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _slug_to_dir(slug: str) -> str:
    # Preserve readability; avoid filesystem separators
    return slug.replace("/", "__")


def _load_repo_list() -> List[str]:
    if not REPO_LIST_PATH.exists():
        raise FileNotFoundError(f"Repo list not found: {REPO_LIST_PATH}")
    items: List[str] = []
    seen = set()
    for raw in REPO_LIST_PATH.read_text().splitlines():
        slug = raw.strip()
        if not slug or slug.startswith("#"):
            continue
        if slug in seen:
            continue
        seen.add(slug)
        items.append(slug)
    return items


def _load_state() -> Dict[str, dict]:
    if not STATE_PATH.exists():
        return {}
    try:
        return json.loads(STATE_PATH.read_text())
    except Exception:
        return {}


def _save_state(state: Dict[str, dict]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(state, indent=2, sort_keys=True))


def _log_line(line: str) -> None:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(line.rstrip() + "\n")


def _run(cmd: List[str], cwd: Path = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env={**os.environ, "HERMES_HOME": str(HERMES_HOME)},
    )


def _ensure_repo(slug: str) -> Path:
    REPO_BASE_DIR.mkdir(parents=True, exist_ok=True)
    repo_dir = REPO_BASE_DIR / _slug_to_dir(slug)
    if (repo_dir / ".git").exists():
        _log_line(f"[{_now_utc()}] git pull {slug}")
        _run(["git", "-C", str(repo_dir), "fetch", "--all", "--prune"])
        _run(["git", "-C", str(repo_dir), "pull", "--ff-only"])
        return repo_dir

    repo_url = f"https://github.com/{slug}.git"
    _log_line(f"[{_now_utc()}] git clone {slug}")
    result = _run(["git", "clone", repo_url, str(repo_dir)])
    if result.returncode != 0:
        _log_line(f"[{_now_utc()}] git clone failed for {slug}: {result.stdout.strip()}")
        # Leave a marker directory for failed clones
        repo_dir.mkdir(parents=True, exist_ok=True)
    return repo_dir


def _build_prompt(slug: str, repo_dir: Path, iteration: int) -> str:
    return (
        "You are Hermes, improving yourself by studying external codebases.\n"
        f"Repository: {slug}\n"
        f"Local path: {repo_dir}\n\n"
        "Task:\n"
        "1) Inspect the repo and extract concrete techniques, patterns, prompts, tool ideas, or architectures that could improve Hermes.\n"
        "2) Produce a concise, actionable improvement list Hermes could implement (reference Hermes files if applicable).\n"
        "3) If you believe there is nothing new left to learn from this repo, end your final response with the exact token 'HERMES_SATISFIED'.\n"
        "4) Otherwise end your final response with the exact token 'HERMES_MORE' and briefly say what you would inspect next.\n\n"
        f"Iteration: {iteration}\n"
        "Format:\n"
        "LEARNINGS: bullet list\n"
        "ACTIONS: bullet list\n"
        "NEXT: one sentence + marker token\n"
    )


def _run_hermes(prompt: str) -> str:
    cmd = [
        str(HERMES_PYTHON),
        str(HERMES_AGENT_DIR / "run_agent.py"),
        f"--query={prompt}",
        "--model=qwen/qwen3-coder:free",
        "--provider=openrouter",
        "--base_url=https://openrouter.ai/api/v1",
        f"--max_turns={MAX_TURNS}",
    ]
    result = _run(cmd, cwd=HERMES_AGENT_DIR)
    return result.stdout


def _write_notes(slug: str, iteration: int, output: str) -> Path:
    notes_dir = NOTES_DIR / _slug_to_dir(slug)
    notes_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = notes_dir / f"iter_{iteration:03d}_{ts}.md"
    path.write_text(output, encoding="utf-8")
    return path


def _acquire_lock(lock_path: Path, stale_seconds: int = 3600) -> bool:
    """Acquire a lock file. Return True if acquired, False if another run is active.
    Auto-cleans stale locks (older than stale_seconds).
    """
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    if lock_path.exists():
        age = time.time() - lock_path.stat().st_mtime
        if age < stale_seconds:
            # Fresh lock — another run is active
            return False
        # Stale lock — remove it
        try:
            lock_path.unlink()
        except OSError:
            return False
    lock_path.write_text(str(os.getpid()), encoding="utf-8")
    return True


def _release_lock(lock_path: Path) -> None:
    try:
        lock_path.unlink()
    except OSError:
        pass


def main() -> int:
    LOCK_PATH = HERMES_HOME / "cron" / "hermes_repo_learn.lock"
    # Stale threshold: 15 min (run timeout is 5 min, so 3x buffer)
    if not _acquire_lock(LOCK_PATH, stale_seconds=900):
        print("Lock held by another run — skipping.")
        return 0

    start_time = time.time()
    repos_processed = 0

    try:
        repos = _load_repo_list()
        state = _load_state()

        _log_line(f"[{_now_utc()}] Starting Hermes repo learning run (max {MAX_REPOS_PER_RUN} repos, timeout {RUN_TIMEOUT_SECONDS}s)")

        for slug in repos:
            # Check timeout budget
            elapsed = time.time() - start_time
            if elapsed > RUN_TIMEOUT_SECONDS:
                _log_line(f"[{_now_utc()}] Run timeout reached ({RUN_TIMEOUT_SECONDS}s), stopping after {repos_processed} repos")
                break

            # Check repo budget
            if repos_processed >= MAX_REPOS_PER_RUN:
                _log_line(f"[{_now_utc()}] Repo budget reached ({MAX_REPOS_PER_RUN}), stopping")
                break

            repo_state = state.get(slug, {"iterations": 0, "satisfied": False})
            # Only skip if fully satisfied for real (has notes and satisfied flag)
            if repo_state.get("satisfied") is True and repo_state.get("iterations", 0) > 0:
                continue
            # Skip entries that failed repeatedly
            if repo_state.get("last_status") == "clone_failed" and repo_state.get("iterations", 0) < 1:
                continue

            repo_dir = _ensure_repo(slug)
            if not (repo_dir / ".git").exists():
                # Clone failed (likely org/users entry). Mark and move on.
                repo_state["last_run"] = _now_utc()
                repo_state["last_status"] = "clone_failed"
                repo_state["iterations"] = repo_state.get("iterations", 0) + 1
                state[slug] = repo_state
                _save_state(state)
                continue

            iteration_limit = MAX_ITERATIONS_PER_REPO
            while True:
                # Check timeout before each agent run
                if time.time() - start_time > RUN_TIMEOUT_SECONDS:
                    _log_line(f"[{_now_utc()}] Timeout reached during {slug} iteration")
                    break

                repo_state["iterations"] = int(repo_state.get("iterations", 0)) + 1
                iteration = repo_state["iterations"]
                prompt = _build_prompt(slug, repo_dir, iteration)
                _log_line(f"[{_now_utc()}] Hermes run {slug} iteration {iteration}")

                output = _run_hermes(prompt)
                notes_path = _write_notes(slug, iteration, output)
                _log_line(f"[{_now_utc()}] Notes saved: {notes_path}")

                satisfied = SATISFIED_MARKER in output
                more = MORE_MARKER in output

                repo_state["last_run"] = _now_utc()
                repo_state["last_notes"] = str(notes_path)
                repo_state["last_status"] = "satisfied" if satisfied else "more" if more else "unknown"
                repo_state["last_output_length"] = len(output)
                state[slug] = repo_state
                _save_state(state)

                if satisfied:
                    _log_line(f"[{_now_utc()}] Hermes satisfied for {slug}")
                    repo_state["satisfied"] = True
                    state[slug] = repo_state
                    _save_state(state)
                    try:
                        if repo_dir.exists():
                            shutil.rmtree(repo_dir)
                            _log_line(f"[{_now_utc()}] Removed repo directory for {slug}: {repo_dir}")
                    except Exception as exc:
                        _log_line(f"[{_now_utc()}] Failed to remove repo directory for {slug}: {exc}")
                    break

                time.sleep(SLEEP_BETWEEN_ITERS)
                if iteration_limit > 0 and iteration >= iteration_limit:
                    _log_line(f"[{_now_utc()}] Iteration cap reached for {slug}: {iteration_limit}")
                    break

            repos_processed += 1
            # Move to next repo after max iterations or satisfaction.

        _log_line(f"[{_now_utc()}] Completed Hermes repo learning run: {repos_processed} repos processed in {int(time.time() - start_time)}s")
        return 0
    finally:
        _release_lock(LOCK_PATH)


if __name__ == "__main__":
    raise SystemExit(main())
