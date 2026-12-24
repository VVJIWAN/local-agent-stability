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
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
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


def fetch_metrics_snapshot(base_url: Optional[str], out_path: Path) -> Optional[str]:
    if not base_url:
        return None
    url = base_url.rstrip("/") + "/metrics"
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            text = resp.read().decode("utf-8", errors="replace")
        out_path.write_text(text, encoding="utf-8")
        return text
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        out_path.write_text(f"METRICS_FETCH_ERROR: {exc}\n", encoding="utf-8")
        return None


def parse_prometheus_counters(text: Optional[str]) -> Dict[str, float]:
    out: Dict[str, float] = {}
    if not text:
        return out
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "{" in line:
            continue
        parts = line.split()
        if len(parts) != 2:
            continue
        key, val_str = parts
        try:
            out[key] = float(val_str)
        except ValueError:
            continue
    return out


def compute_metrics_delta(before_text: Optional[str], after_text: Optional[str]) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "server_gen_tokens": None,
        "server_prefill_tokens": None,
        "server_prefix_cache_tokens": None,
        "server_requests_success": None,
        "gen_tok_s": None,
        "prefill_tok_s": None,
        "mean_ttft_s": None,
        "mean_e2e_s": None,
        "prefix_cache_hit_rate": None,
        "server_memory_mb_after": None,
        "server_hot_cache_bytes_after": None,
    }
    b = parse_prometheus_counters(before_text)
    a = parse_prometheus_counters(after_text)
    if not b or not a:
        return result

    def delta(key: str) -> Optional[float]:
        if key not in a or key not in b:
            return None
        d = a[key] - b[key]
        return d if d >= 0 else None

    d_gen = delta("vllm:generation_tokens_total")
    d_prefill = delta("mlx_serve:prefill_tokens_total")
    d_cache_tok = delta("mlx_serve:prefix_cache_tokens_total")
    d_req_ok = delta("vllm:request_success_total")
    d_decode_s = delta("vllm:request_decode_time_seconds_sum")
    d_prefill_s = delta("vllm:request_prefill_time_seconds_sum")
    d_ttft_s = delta("vllm:time_to_first_token_seconds_sum")
    d_ttft_n = delta("vllm:time_to_first_token_seconds_count")
    d_e2e_s = delta("vllm:e2e_request_latency_seconds_sum")
    d_e2e_n = delta("vllm:e2e_request_latency_seconds_count")
    d_hits = delta("vllm:prefix_cache_hits_total")
    d_queries = delta("vllm:prefix_cache_queries_total")

    if d_gen is not None:
        result["server_gen_tokens"] = int(d_gen)
    if d_prefill is not None:
        result["server_prefill_tokens"] = int(d_prefill)
    if d_cache_tok is not None:
        result["server_prefix_cache_tokens"] = int(d_cache_tok)
    if d_req_ok is not None:
        result["server_requests_success"] = int(d_req_ok)
    if d_gen is not None and d_decode_s is not None and d_decode_s > 0:
        result["gen_tok_s"] = round(d_gen / d_decode_s, 2)
    if d_prefill is not None and d_prefill_s is not None and d_prefill_s > 0:
        result["prefill_tok_s"] = round(d_prefill / d_prefill_s, 2)
    if d_ttft_s is not None and d_ttft_n is not None and d_ttft_n > 0:
        result["mean_ttft_s"] = round(d_ttft_s / d_ttft_n, 3)
    if d_e2e_s is not None and d_e2e_n is not None and d_e2e_n > 0:
        result["mean_e2e_s"] = round(d_e2e_s / d_e2e_n, 3)
    if d_hits is not None and d_queries is not None and d_queries > 0:
        result["prefix_cache_hit_rate"] = round(d_hits / d_queries, 4)
    if "mlx_serve:memory_mb" in a:
        result["server_memory_mb_after"] = int(a["mlx_serve:memory_mb"])
    if "mlx_serve:hot_cache_bytes" in a:
        result["server_hot_cache_bytes_after"] = int(a["mlx_serve:hot_cache_bytes"])
    return result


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
        "max_identical_tool_total": None,
        "max_cycle_repeat": None,
        "detected_cycle_period": None,
        "turns_observed": None,
        "turn_limit_exceeded": None,
        "output_anomaly": None,
        "tokens_input_sum": None,
        "tokens_output_sum": None,
        "tokens_reasoning_sum": None,
        "tokens_cache_read_sum": None,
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
    reasons_seen = 0
    tokens_seen = False
    tok_in = 0
    tok_out = 0
    tok_reason = 0
    tok_cache_read = 0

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

        tokens = part.get("tokens")
        if isinstance(tokens, dict):
            tokens_seen = True
            if isinstance(tokens.get("input"), (int, float)):
                tok_in += int(tokens["input"])
            if isinstance(tokens.get("output"), (int, float)):
                tok_out += int(tokens["output"])
            if isinstance(tokens.get("reasoning"), (int, float)):
                tok_reason += int(tokens["reasoning"])
            cache = tokens.get("cache")
            if isinstance(cache, dict) and isinstance(cache.get("read"), (int, float)):
                tok_cache_read += int(cache["read"])

        reason = (
            ev.get("finish_reason")
            or ev.get("stop_reason")
            or part.get("reason")
            or (ev.get("info", {}) if isinstance(ev.get("info"), dict) else {}).get("finish")
        )
        if reason is not None:
            reasons_seen += 1
            if str(reason).lower() in ("length", "max_tokens"):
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

        counts: Dict[str, int] = {}
        for s in tool_sigs:
            counts[s] = counts.get(s, 0) + 1
        metrics["max_identical_tool_total"] = max(counts.values())

        best_cycle_rep = 1
        best_period: Optional[int] = None
        n = len(tool_sigs)
        for period in range(2, 6):
            for start in range(0, n - period * 2 + 1):
                pattern = tool_sigs[start : start + period]
                if len(set(pattern)) == 1:
                    continue
                reps = 1
                pos = start + period
                while pos + period <= n and tool_sigs[pos : pos + period] == pattern:
                    reps += 1
                    pos += period
                if reps > best_cycle_rep:
                    best_cycle_rep = reps
                    best_period = period
        metrics["max_cycle_repeat"] = best_cycle_rep
        metrics["detected_cycle_period"] = best_period

        if tool_status_seen:
            metrics["tool_calls_failed"] = tool_failed
            metrics["tool_fail_rate"] = round(tool_failed / len(tool_sigs), 4)

    if turns_seen > 0:
        metrics["turns_observed"] = turns_seen
        metrics["turn_limit_exceeded"] = turns_seen >= max_turns

    if output_anomaly:
        metrics["output_anomaly"] = True
    elif reasons_seen > 0:
        metrics["output_anomaly"] = False

    if tokens_seen:
        metrics["tokens_input_sum"] = tok_in
        metrics["tokens_output_sum"] = tok_out
        metrics["tokens_reasoning_sum"] = tok_reason
        metrics["tokens_cache_read_sum"] = tok_cache_read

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
    max_cycle = parsed.get("max_cycle_repeat")
    if (
        (max_rep is not None and max_rep >= repeat_limit)
        or (max_cycle is not None and max_cycle >= repeat_limit)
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
    ap.add_argument("--show-in-app", action="store_true", help="Omit --archived so the session appears in OpenCode app")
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
    metrics_before_path = log_dir / "metrics_before.txt"
    metrics_after_path = log_dir / "metrics_after.txt"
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
        "--standalone",
        "--model",
        cfg["model"],
        "--format",
        "json",
        "--auto",
    ]
    if not args.show_in_app:
        cmd.append("--archived")
    cmd.extend([
        "--title",
        f"exp:{exp_id}",
        prompt_text,
    ])

    cfg_hashes = {}
    for p_str in cfg.get("opencode_config_paths", []):
        cfg_hashes[p_str] = sha256_file(Path(p_str).expanduser())

    # Optional per-run OpenCode override; the global opencode.jsonc is left untouched.
    override = cfg.get("opencode_config_content")
    child_env = os.environ.copy()
    if override is not None:
        child_env["OPENCODE_CONFIG_CONTENT"] = json.dumps(override, ensure_ascii=False)
    sandbox_exclude = cfg.get("sandbox_exclude", [])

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
        f"condition={format_meta_val(cfg.get('condition'))}",
        f"opencode_config_content={json.dumps(override, sort_keys=True)}",
        f"sandbox_exclude={json.dumps(sandbox_exclude)}",
        f"command={json.dumps(cmd[:-1] + ['<PROMPT>'], ensure_ascii=False)}",
        "---",
    ]

    if args.dry_run:
        print("\n".join(header_lines))
        print(f"sandbox_target={sandbox_dir}")
        print(f"log_dir_target={log_dir}")
        print("dry_run_ok=true")
        return 0

    # Fail-fast gate: refuse to start if mlx-serve already has running/waiting requests.
    if cfg.get("mlx_serve_url"):
        pre_url = cfg["mlx_serve_url"].rstrip("/") + "/metrics"
        try:
            with urllib.request.urlopen(pre_url, timeout=5) as resp:
                pre_text = resp.read().decode("utf-8", errors="replace")
            pre_counters = parse_prometheus_counters(pre_text)
            n_run = int(pre_counters.get("vllm:num_requests_running", 0))
            n_wait = int(pre_counters.get("vllm:num_requests_waiting", 0))
            if n_run > 0 or n_wait > 0:
                print(
                    f"ERROR: mlx-serve is NOT idle (num_requests_running={n_run}, num_requests_waiting={n_wait}). "
                    "Aborting to prevent contaminated run.",
                    file=sys.stderr,
                )
                return 3
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            print(f"ERROR: failed to check mlx-serve idle state at {pre_url}: {exc}", file=sys.stderr)
            return 3

    log_dir.mkdir(parents=True, exist_ok=False)
    shutil.copytree(task_dir, sandbox_dir, ignore=shutil.ignore_patterns(*sandbox_exclude))

    with run_log.open("w", encoding="utf-8") as lf:
        lf.write("\n".join(header_lines) + "\n")

    run_snapshot(f"before:{exp_id}", mem_before)
    metrics_before_text = fetch_metrics_snapshot(cfg.get("mlx_serve_url"), metrics_before_path)

    t0 = time.monotonic()
    timeout_exceeded = False
    oom_detected = False
    agent_returncode: Optional[int] = None
    stderr_text = ""

    breaker: Optional[Dict[str, Any]] = None
    argfix: Optional[Dict[str, Any]] = None
    fixer = None
    if cfg.get("argfix"):
        from arg_fixer import ArgFixer
        fixer = ArgFixer(cfg["mlx_serve_url"], cfg["argfix"], log_dir / "argfix.jsonl")
        merged = json.loads(json.dumps(override or {}))
        provider = merged.setdefault("providers", {}).setdefault(cfg["model"].split("/", 1)[0], {})
        provider.setdefault("settings", {})["baseURL"] = fixer.url + "/v1"
        child_env["OPENCODE_CONFIG_CONTENT"] = json.dumps(merged, ensure_ascii=False)
        t0 = time.monotonic()
    try:
        if cfg.get("breaker"):
            from loop_breaker import supervise

            def make_cmd(session: Optional[str], message: Optional[str]) -> List[str]:
                if session is None:
                    return cmd
                base = cmd[:cmd.index("--title")]
                return base + ["--session", session, str(message)]

            breaker = supervise(make_cmd, sandbox_dir, child_env, events_log, int(cfg["timeout_sec"]),
                                cfg["mlx_serve_url"], cfg["breaker"])
            agent_returncode = breaker.pop("agent_returncode")
            timeout_exceeded = breaker.pop("timeout_exceeded")
            stderr_text = breaker.pop("stderr")
            raise StopIteration
        stderr_chunks: List[str] = []
        with events_log.open("w", encoding="utf-8", buffering=1) as ef:
            proc = subprocess.Popen(
                cmd,
                cwd=sandbox_dir,
                env=child_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                start_new_session=True,
            )

            def _drain_stdout() -> None:
                assert proc.stdout is not None
                for line in proc.stdout:
                    ef.write(line)
                    ef.flush()

            def _drain_stderr() -> None:
                assert proc.stderr is not None
                for line in proc.stderr:
                    stderr_chunks.append(line)

            t_out = threading.Thread(target=_drain_stdout, daemon=True)
            t_err = threading.Thread(target=_drain_stderr, daemon=True)
            t_out.start()
            t_err.start()

            try:
                agent_returncode = proc.wait(timeout=int(cfg["timeout_sec"]))
            except subprocess.TimeoutExpired:
                timeout_exceeded = True
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.wait(timeout=2)

            t_out.join(timeout=2)
            t_err.join(timeout=2)
            ef.flush()
            os.fsync(ef.fileno())
            stderr_text = "".join(stderr_chunks)
    except StopIteration:
        pass
    except Exception as exc:
        stderr_text += f"\nRUNNER_ERROR: {exc}\n"

    runtime_sec = round(time.monotonic() - t0, 3)
    if fixer is not None:
        argfix = fixer.close()

    run_snapshot(f"after:{exp_id}", mem_after)
    metrics_after_text = fetch_metrics_snapshot(cfg.get("mlx_serve_url"), metrics_after_path)
    server_delta = compute_metrics_delta(metrics_before_text, metrics_after_text)

    if agent_returncode in (-9, 137) or re.search(r"\b(oom|out of memory)\b", stderr_text, re.I):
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
            "condition": cfg.get("condition"),
            "prompt_file": cfg["prompt_file"],
            "prompt_sha256": sha256_file(prompt_path),
            "opencode_config_content": override,
            "opencode_jsonc_sha256": cfg_hashes.get("~/.config/opencode/opencode.jsonc"),
        },
        "metrics": {
            "completed": completed,
            "verify_returncode": verify_res.returncode,
            "agent_returncode": agent_returncode,
            "timeout_exceeded": timeout_exceeded,
            "oom_detected": oom_detected,
            **parsed,
            **server_delta,
        },
        "notes": "",
    }
    if breaker is not None:
        summary["breaker"] = breaker
    if argfix is not None:
        summary["argfix"] = argfix
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    with run_log.open("a", encoding="utf-8") as lf:
        lf.write("--- SUMMARY ---\n")
        lf.write(json.dumps(summary, indent=2, ensure_ascii=False) + "\n")

    print(f"exp_id={exp_id} status={status} completed={completed} runtime_sec={runtime_sec}")
    print(f"summary={summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
