#!/usr/bin/env python3
"""Compare breaker OFF (A) and ON (B). Completion is re-verified with the original test file."""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from statistics import median

from analyze_hint_ablation import ROOT, find_loops, fisher, load_calls, newcombe

REGISTRY = ROOT / "experiments" / "runs_loop_breaker.jsonl"
TASK = ROOT / "tasks" / "task_b_loop"


def verify(exp_id: str, task: Path = TASK) -> tuple:
    """(passes the original tests, test file untouched)"""
    test_name = next(task.glob("test_*.py")).name
    box = ROOT / "sandbox" / exp_id
    with tempfile.TemporaryDirectory() as tmp:
        for name in sorted(p.name for p in task.glob("*.py") if p.name != test_name):
            if (box / name).exists():
                shutil.copy(box / name, tmp)
        shutil.copy(task / test_name, tmp)
        try:
            ok = subprocess.run(["python3", "-m", "unittest", "discover"], cwd=tmp, capture_output=True, timeout=30).returncode == 0
        except subprocess.TimeoutExpired:
            ok = False
    test = box / test_name
    return ok, test.exists() and test.read_bytes() == (task / test_name).read_bytes()


def main() -> None:
    rows = [json.loads(x) for x in REGISTRY.read_text().splitlines() if x.strip()]
    main_rows = [r for r in rows if r["phase"] == "main"]
    print("invalid:", [(r["exp_id"], r["condition"], r["invalid_reasons"]) for r in main_rows if not r["valid"]])
    done = {}
    for cond, label in (("A", "OFF"), ("B", "ON")):
        xs = []
        for r in main_rows:
            if not r["valid"] or r["condition"] != cond:
                continue
            ok, same = verify(r["exp_id"])
            loops = find_loops(load_calls(ROOT / "logs" / r["exp_id"] / "opencode_events.jsonl"))
            xs.append({"ok": ok, "same": same, "longest": max((x["reps"] * x["period"] for x in loops), default=0),
                       "sec": r["summary"]["runtime_sec"], "tok": r["summary"]["metrics"]["server_gen_tokens"],
                       "recorded": r["summary"]["metrics"]["completed"], "b": r["summary"]["breaker"]})
        if not xs:
            continue
        done[cond] = (sum(x["ok"] for x in xs), len(xs))
        det = [x for x in xs if x["b"]["detections"]]
        reasons = [d["reason"] for x in xs for d in x["b"]["detections"]]
        print(f"{label}: n={len(xs)} completed={done[cond][0]} (recorded {sum(x['recorded'] for x in xs)}) "
              f"test_file_changed={sum(not x['same'] for x in xs)} median_sec={median(x['sec'] for x in xs):.1f} "
              f"median_gen_tokens={median(x['tok'] for x in xs)}")
        if det:
            print(f"   detected={len(det)} completed_among_detected={sum(x['ok'] for x in det)} "
                  f"detected_once={sum(len(x['b']['detections']) == 1 for x in det)} "
                  f"first_at_median={median(x['b']['detections'][0]['at_sec'] for x in det)} "
                  f"longest_repeat_median={median(x['longest'] for x in det)} "
                  f"gave_up={sum(x['b']['gave_up'] for x in xs)} "
                  f"reasons={ {k: reasons.count(k) for k in set(reasons)} }")
        starts = [d["restart_sec"] for x in xs for d in x["b"]["detections"] if "restart_sec" in d]
        if starts:
            print(f"   interventions={len(starts)} stop_to_restart_median={median(starts)}")
    if len(done) == 2:
        (a, n1), (b, n2) = done["B"], done["A"]
        d, lo, hi = newcombe(a, n1, b, n2)
        print(f"ON-OFF completion: diff={d:.3f} CI95=[{lo:.3f},{hi:.3f}] p={fisher(a, n1, b, n2):.4f}")


if __name__ == "__main__":
    main()
