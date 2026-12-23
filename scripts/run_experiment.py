#!/usr/bin/env python3
"""Minimal single-run harness for local coding agent stability experiments.

- Creates isolated sandbox/<exp_id>/ from tasks/<task_dir> (never overwrites).
- Logs [EXP_META] in the first lines of logs/<exp_id>/run.log for exp-log compatibility.
- Captures sudo-free memory snapshots twice only (before and after run).
- Runs OpenCode CLI with --format json --auto --archived and a wall-clock timeout.
- Verifies task completion using config verify_cmd.
- Leaves unknown/unparsed metrics as null (never 0 or guesses).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


REPO_ROOT = Path(__file__).resolve().parent.parent


def get_git_meta(cwd: Path) -> Tuple[Optional[str], Optional[bool]]:
    """Return (git_commit, git_dirty), using None when unavailable (e.g., no commits yet)."""
    try:
        head = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if head.returncode != 0:
            return None, None
        commit = head.stdout.strip() or None
        status = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if status.returncode != 0:
            return commit, None
        dirty = bool(status.stdout.strip())
        return commit, dirty
    except Exception:
        return None, None


def sha256_file(path: Path) -> Optional[str]:
    if not path.is_file():
        return None
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def check_ci_collision(parent: Path, name: str) -> None:
    """Prevent case-insensitive collisions on macOS APFS."""
    if not parent.exists():
        return
    target_lower = name.lower()
    for entry in parent.iterdir():
        if entry.name.lower() == target_lower:
            raise FileExistsError(
                f"Refusing to overwrite existing path (case-insensitive match): {entry}"
            )


def format_meta_val(val: Any) -> str:
    if val is None:
        return "null"
    if isinstance(val, bool):
        return "true" if val else "false"
    return str(val)


def run_snapshot(label: str, out_path: Path) -> None:
    script = REPO_ROOT / "scripts" / "snapshot_mem.sh"
    res = subprocess.run(
        ["bash", str(script), label],
        capture_output=True,
        text=True,
        timeout=15,
    )
    out_path.write_text(res.stdout + res.stderr, encoding="utf-8")


def parse_events_defensively(events_path: Path, repeat_limit: int, max_turns: int) -> Dict[str, Any]:
    """Best-effort parser for OpenCode JSONL output.

    Because event schemas can vary across versions, unrecognized fields stay null.
    """
    metrics: Dict[str, Any] = {
        "events_count": None,
        "tool_calls_total": None,
        "tool_calls_failed": None,
        "tool_fail_rate": None,
        "max_identical_tool_repeat": None,
        "turns_observed": None,
        "turn_limit_exceeded": None,
        "output_anomaly": None,
        "parse_errors": None,
    }
    if not events_path.is_file():
        return metrics

    raw_lines = [ln for ln in events_path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
    if not raw_lines:
        return metrics

    events: List[Dict[str, Any]] = []
    parse_errors = 0
    for ln in raw_lines:
        try:
            obj = json.loads(ln)
            if isinstance(obj, dict):
                events.append(obj)
            else:
                parse_errors += 1
        except json.JSONDecodeError:
            parse_errors += 1

    metrics["events_count"] = len(events)
    metrics["parse_errors"] = parse_errors

    tool_sigs: List[str] = []
    tool_failed = 0
    tool_status_seen = False
    turns_seen = 0
    output_anomaly = False

    for ev in events:
        ev_type = str(ev.get("type", "")).lower()
        part = ev.get("part") if isinstance(ev.get("part"), dict) else {}
        part_type = str(part.get("type", "")).lower()

        if ev_type in ("step_start", "turn_start") or part_type == "step-start":
            turns_seen += 1

        if ev_type == "tool_use" or part_type == "tool":
            tool_name = part.get("tool") or ev.get("tool") or ev.get("name") or "unknown"
            state = part.get("state") if isinstance(part.get("state"), dict) else {}
            args = state.get("input") or part.get("input") or ev.get("input") or ev.get("args")
            args_canon = json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)
            sig = hashlib.sha256(f"{tool_name}:{args_canon}".encode("utf-8")).hexdigest()[:16]
            tool_sigs.append(f"{tool_name}:{sig}")

            status = state.get("status") or ev.get("status")
            if status is not None:
                tool_status_seen = True
                if str(status).lower() in ("error", "failed"):
                    tool_failed += 1

        reason = (
            ev.get("finish_reason")
            or ev.get("stop_reason")
            or part.get("reason")
            or (ev.get("info", {}) if isinstance(ev.get("info"), dict) else {}).get("finish")
        )
        if reason is not None and str(reason).lower() in ("length", "max_tokens"):
            output_anomaly = True

    if tool_sigs:
        metrics["tool_calls_total"] = len(tool_sigs)
        max_run = 1
        cur_run = 1
        for i in range(1, len(tool_sigs)):
            if tool_sigs[i] == tool_sigs[i - 1]:
                cur_run += 1
                if cur_run > max_run:
                    max_run = cur_run
            else:
                cur_run = 1
        metrics["max_identical_tool_repeat"] = max_run
        if tool_status_seen:
            metrics["tool_calls_failed"] = tool_failed
            metrics["tool_fail_rate"] = round(tool_failed / len(tool_sigs), 4)

    if turns_seen > 0:
        metrics["turns_observed"] = turns_seen
        metrics["turn_limit_exceeded"] = turns_seen >= max_turns

    if output_anomaly:
        metrics["output_anomaly"] = True

    return metrics


def determine_status(
    *,
    oom_detected: bool,
    timeout_exceeded: bool,
    agent_returncode: Optional[int],
    completed: Optional[bool],
    parsed: Dict[str, Any],
    repeat_limit: int,
) -> str:
    if oom_detected:
        return "oom"
    if timeout_exceeded:
        return "aborted"
    max_rep = parsed.get("max_identical_tool_repeat")
    if (
        (max_rep is not None and max_rep >= repeat_limit)
        or parsed.get("turn_limit_exceeded") is True
        or parsed.get("output_anomaly") is True
    ):
        return "diverged"
    if completed is False or (agent_returncode is not None and agent_returncode != 0):
        return "failed"
    if completed is True:
        return "ok"
    return "failed"


def main() -> int:
    ap = argparse.ArgumentParser(description="Run one isolated local-agent stability experiment.")
    ap.add_argument("--config", required=True, help="Path to JSON config file (relative to repo root or absolute)")
    ap.add_argument("--exp-id", required=True, help="Unique experiment run ID")
    ap.add_argument("--dry-run", action="store_true", help="Prepare metadata and command without running OpenCode")
    args = ap.parse_args()

    cfg_path = Path(args.config)
    if not cfg_path.is_absolute():
        cfg_path = REPO_ROOT / cfg_path
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))

    exp_id = args.exp_id.strip()
    if not exp_id or "/" in exp_id or "\\" in exp_id:
        print(f"ERROR: invalid exp_id: {exp_id!r}", file=sys.stderr)
        return 2

    logs_parent = REPO_ROOT / "logs"
    sandbox_parent = REPO_ROOT / "sandbox"
    logs_parent.mkdir(parents=True, exist_ok=True)
    sandbox_parent.mkdir(parents=True, exist_ok=True)

    check_ci_collision(logs_parent, exp_id)
    check_ci_collision(sandbox_parent, exp_id)

    log_dir = logs_parent / exp_id
    sandbox_dir = sandbox_parent / exp_id
    run_log = log_dir / "run.log"
    events_log = log_dir / "opencode_events.jsonl"
    verify_log = log_dir / "verify.log"
    mem_before = log_dir / "mem_before.txt"
    mem_after = log_dir / "mem_after.txt"
    summary_path = log_dir / "summary.json"

    task_dir = REPO_ROOT / cfg["task_dir"]
    prompt_path = REPO_ROOT / cfg["prompt_file"]
    if not task_dir.is_dir():
        print(f"ERROR: task_dir not found: {task_dir}", file=sys.stderr)
        return 2
    if not prompt_path.is_file():
        print(f"ERROR: prompt_file not found: {prompt_path}", file=sys.stderr)
        return 2

    git_commit, git_dirty = get_git_meta(REPO_ROOT)
    prompt_text = prompt_path.read_text(encoding="utf-8")

    cmd = [
        cfg["opencode_bin"],
        "run",
        "--model",
        cfg["model"],
        "--format",
        "json",
        "--auto",
        "--archived",
        "--title",
        f"exp:{exp_id}",
        prompt_text,
    ]

    cfg_hashes = {}
    for p_str in cfg.get("opencode_config_paths", []):
        p = Path(p_str)
        cfg_hashes[str(p)] = sha256_file(p)

    header_lines = [
        f"[EXP_META] git_commit={format_meta_val(git_commit)} git_dirty={format_meta_val(git_dirty)}",
        f"exp_id={exp_id}",
        f"started_at={datetime.now().astimezone().isoformat()}",
        f"config_path={cfg_path}",
        f"config_sha256={sha256_file(cfg_path)}",
        f"model={cfg['model']}",
        f"task_dir={cfg['task_dir']}",
        f"prompt_sha256={sha256_file(prompt_path)}",
        f"max_turns={cfg['max_turns']} timeout_sec={cfg['timeout_sec']} repeat_limit={cfg['repeat_limit']}",
        f"dry_run={str(args.dry_run).lower()}",
        f"opencode_config_hashes={json.dumps(cfg_hashes, sort_keys=True)}",
        f"command={json.dumps(cmd[:-1] + ['<PROMPT>'], ensure_ascii=False)}",
        "---",
    ]

    if args.dry_run:
        print("\n".join(header_lines))
        print(f"sandbox_target={sandbox_dir}")
        print(f"log_dir_target={log_dir}")
        print("dry_run_ok=true")
        return 0

    log_dir.mkdir(parents=True, exist_ok=False)
    shutil.copytree(task_dir, sandbox_dir)

    with run_log.open("w", encoding="utf-8") as lf:
        lf.write("\n".join(header_lines) + "\n")

    run_snapshot(f"before:{exp_id}", mem_before)

    t0 = time.monotonic()
    timeout_exceeded = False
    oom_detected = False
    agent_returncode: Optional[int] = None
    stderr_text = ""

    try:
        with events_log.open("w", encoding="utf-8") as ef:
            proc = subprocess.run(
                cmd,
                cwd=sandbox_dir,
                stdout=ef,
                stderr=subprocess.PIPE,
                text=True,
                timeout=int(cfg["timeout_sec"]),
            )
            agent_returncode = proc.returncode
            stderr_text = proc.stderr or ""
    except subprocess.TimeoutExpired as exc:
        timeout_exceeded = True
        if exc.stderr:
            stderr_text = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else str(exc.stderr)

    runtime_sec = round(time.monotonic() - t0, 3)

    run_snapshot(f"after:{exp_id}", mem_after)

    if agent_returncode in (-9, 137) or "out of memory" in stderr_text.lower() or "oom" in stderr_text.lower():
        oom_detected = True

    with run_log.open("a", encoding="utf-8") as lf:
        lf.write(f"ended_at={datetime.now().astimezone().isoformat()}\n")
        lf.write(f"runtime_sec={runtime_sec}\n")
        lf.write(f"agent_returncode={format_meta_val(agent_returncode)}\n")
        lf.write(f"timeout_exceeded={str(timeout_exceeded).lower()}\n")
        lf.write(f"oom_detected={str(oom_detected).lower()}\n")
        if stderr_text:
            lf.write("--- STDERR ---\n")
            lf.write(stderr_text)
            if not stderr_text.endswith("\n"):
                lf.write("\n")

    # Verify task completion deterministically
    verify_res = subprocess.run(
        cfg["verify_cmd"],
        cwd=sandbox_dir,
        capture_output=True,
        text=True,
        timeout=30,
    )
    verify_log.write_text(verify_res.stdout + verify_res.stderr, encoding="utf-8")
    completed = verify_res.returncode == 0

    parsed = parse_events_defensively(events_log, int(cfg["repeat_limit"]), int(cfg["max_turns"]))
    status = determine_status(
        oom_detected=oom_detected,
        timeout_exceeded=timeout_exceeded,
        agent_returncode=agent_returncode,
        completed=completed,
        parsed=parsed,
        repeat_limit=int(cfg["repeat_limit"]),
    )

    summary = {
        "exp_id": exp_id,
        "status": status,
        "git_commit": git_commit,
        "git_dirty": git_dirty,
        "runtime_sec": runtime_sec,
        "log_path": str(run_log.relative_to(REPO_ROOT)),
        "config": {
            "model": cfg["model"],
            "task_dir": cfg["task_dir"],
            "max_turns": cfg["max_turns"],
            "timeout_sec": cfg["timeout_sec"],
            "repeat_limit": cfg["repeat_limit"],
        },
        "metrics": {
            "completed": completed,
            "verify_returncode": verify_res.returncode,
            "agent_returncode": agent_returncode,
            "timeout_exceeded": timeout_exceeded,
            "oom_detected": oom_detected,
            **parsed,
        },
        "notes": "",
    }
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    with run_log.open("a", encoding="utf-8") as lf:
        lf.write("--- SUMMARY ---\n")
        lf.write(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")

    print(f"exp_id={exp_id} status={status} completed={completed} runtime_sec={runtime_sec}")
    print(f"summary={summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
