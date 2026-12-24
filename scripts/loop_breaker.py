#!/usr/bin/env python3
"""Watch an OpenCode run from outside, stop it when it loops, and resume the same session.

mode "off" only records when the breaker would have fired; mode "on" intervenes.
Detection uses the same loop rule as analyze_hint_ablation.find_loops.
"""
from __future__ import annotations

import json
import os
import queue
import signal
import subprocess
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from analyze_hint_ablation import find_loops, tool_call

TAIL = 15  # longest pattern: period 5 x 3 repeats
SILENCE_SEC = 75
MAX_INTERVENTIONS = 3


class Detector:
    """Feed calls one by one; returns True when the calls since the last reset end in a loop."""

    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []

    def feed(self, call: Dict[str, Any]) -> bool:
        self.calls.append(call)
        return bool(find_loops(self.calls[-TAIL:]))

    def reset(self) -> None:
        self.calls = []


def message_for(reason: str, call: Optional[Dict[str, Any]]) -> str:
    if reason == "long_generation" or call is None:
        head = "답변이 너무 길어져 실행을 멈췄다."
    else:
        error = " ".join(call["error"].split())[:200] or "없음"
        head = f"같은 도구 호출이 반복되어 실행을 멈췄다. 반복한 도구: `{call['tool']}`. 마지막 오류: `{error}`."
    return head + (" 같은 인자로 다시 호출하지 말고, 도구의 인자 이름과 파일의 현재 내용을 확인한 뒤 "
                   "다른 방법으로 원래 작업을 계속해라.")


def server_load(url: str) -> Optional[int]:
    """Running plus waiting requests, or None when the server cannot be read."""
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/metrics", timeout=3) as r:
            text = r.read().decode("utf-8", "replace")
    except OSError:
        return None
    total = 0.0
    for line in text.splitlines():
        if line.startswith(("vllm:num_requests_running ", "vllm:num_requests_waiting ")):
            total += float(line.split()[1])
    return int(total)


def supervise(make_cmd: Callable[[Optional[str], Optional[str]], List[str]], cwd: Path, env: Dict[str, str],
              events_path: Path, timeout_sec: float, server_url: str, mode: str,
              silence_sec: float = SILENCE_SEC) -> Dict[str, Any]:
    """make_cmd(session_id, message) builds the command; both are None for the first start."""
    t0 = time.monotonic()
    deadline = t0 + timeout_sec
    detector = Detector()
    fired: List[Dict[str, Any]] = []
    out: Dict[str, Any] = {"mode": mode, "detections": fired, "interventions": 0, "gave_up": False,
                           "resume_failed": False, "agent_returncode": None, "timeout_exceeded": False, "stderr": ""}
    session: Optional[str] = None
    message: Optional[str] = None

    with events_path.open("w", encoding="utf-8", buffering=1) as ef:
        while True:
            resuming = session is not None
            lines: "queue.Queue[str]" = queue.Queue()
            errors: List[str] = []
            proc = subprocess.Popen(make_cmd(session, message), cwd=cwd, env=env, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, bufsize=1, start_new_session=True)
            readers = [threading.Thread(target=lambda p=proc, q=lines: [q.put(x) for x in p.stdout], daemon=True),
                       threading.Thread(target=lambda p=proc, e=errors: e.extend(p.stderr), daemon=True)]
            for r in readers:
                r.start()
            last_event, events_seen, reason, last_call = time.monotonic(), 0, None, None

            while reason is None:
                now = time.monotonic()
                if now >= deadline:
                    out["timeout_exceeded"] = True
                    break
                try:
                    line = lines.get(timeout=min(0.5, deadline - now))
                except queue.Empty:
                    if proc.poll() is not None and not readers[0].is_alive() and lines.empty():
                        break
                    if time.monotonic() - last_event > silence_sec and server_load(server_url):
                        reason, last_event = "long_generation", time.monotonic()
                else:
                    ef.write(line)
                    try:
                        event = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    last_event, events_seen = time.monotonic(), events_seen + 1
                    seen = event.get("sessionID")
                    if session is None:
                        session = seen
                    elif seen and seen != session:
                        out["resume_failed"] = True
                    call = tool_call(event)
                    if call is not None:
                        last_call = call
                        if detector.feed(call):
                            reason = "tool_loop"
                if reason:
                    fired.append({"at_sec": round(time.monotonic() - t0, 1), "reason": reason,
                                  "tool": last_call["tool"] if last_call and reason == "tool_loop" else None})
                    detector.reset()
                    if mode == "off":
                        reason = None

            stopped_at = time.monotonic()
            if out["timeout_exceeded"] or reason:
                stop_group(proc)
            else:
                out["agent_returncode"] = proc.wait()
            for r in readers:
                r.join(timeout=2)
            while not lines.empty():
                ef.write(lines.get())
            out["stderr"] += "".join(errors)
            if resuming and events_seen == 0 and not out["timeout_exceeded"]:
                out["resume_failed"] = True
            if out["timeout_exceeded"] or reason is None or out["resume_failed"]:
                break
            if out["interventions"] >= MAX_INTERVENTIONS or session is None:
                out["gave_up"] = True
                break
            while server_load(server_url) and time.monotonic() < deadline:
                time.sleep(0.2)
            if time.monotonic() >= deadline:
                out["timeout_exceeded"] = True
                break
            message = message_for(reason, last_call)
            out["interventions"] += 1
            fired[-1]["restart_sec"] = round(time.monotonic() - stopped_at, 2)
        ef.flush()
        os.fsync(ef.fileno())
    return out


def stop_group(proc: subprocess.Popen) -> None:
    for sig, wait in ((signal.SIGTERM, 3), (signal.SIGKILL, 2)):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=wait)
            break
        except subprocess.TimeoutExpired:
            continue
    try:  # helper processes that outlived the leader
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
