#!/usr/bin/env python3
"""Classify loops in OpenCode event logs and compare hint-ablation conditions.

  analyze_hint_ablation.py --check-phase1   re-derive phase-1 loop labels
  analyze_hint_ablation.py                  analyze valid main runs
  --registry experiments/<file>.jsonl       analyze another experiment
"""
from __future__ import annotations

import argparse
import json
from math import comb, sqrt
from pathlib import Path
from statistics import median
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "experiments" / "runs_hint_ablation.jsonl"
REPEAT_LIMIT = 3
CONDITIONS = "ABCD"


def tool_call(event: Any) -> Optional[Dict[str, Any]]:
    part = (event.get("part") or {}) if isinstance(event, dict) else {}
    if part.get("type") != "tool":
        return None
    state = part.get("state") or {}
    error = str(state.get("error") or "") if state.get("status") == "error" else ""
    return {
        "tool": part.get("tool"),
        "sig": f"{part.get('tool')}:{json.dumps(state.get('input'), sort_keys=True, ensure_ascii=False)}",
        "error": error,
        "schema_error": error.startswith("Invalid arguments"),
    }


def load_calls(events: Path) -> List[Dict[str, Any]]:
    calls = []
    for line in events.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            call = tool_call(json.loads(line))
        except json.JSONDecodeError:
            continue
        if call is not None:
            calls.append(call)
    return calls


def find_loops(calls: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Every run of >= REPEAT_LIMIT repeats with period 1-5 (period 1 = identical calls)."""
    sigs = [c["sig"] for c in calls]
    found = []
    for period in range(1, 6):
        for start in range(len(sigs) - period * REPEAT_LIMIT + 1):
            pattern = sigs[start:start + period]
            if period > 1 and len(set(pattern)) == 1:
                continue
            reps = 1
            while sigs[start + reps * period:start + (reps + 1) * period] == pattern:
                reps += 1
            if reps >= REPEAT_LIMIT:
                segment = calls[start:start + reps * period]
                found.append({"period": period, "reps": reps,
                              "schema": any(c["schema_error"] for c in segment)})
    return found


def classify(events: Path) -> Dict[str, Any]:
    calls = load_calls(events)
    loops = find_loops(calls)
    first = next((i for i, c in enumerate(calls) if c["schema_error"]), None)
    fixed: Optional[bool] = None
    if first is not None:
        nxt = next((c for c in calls[first + 1:] if c["tool"] == calls[first]["tool"]), None)
        fixed = None if nxt is None else not nxt["schema_error"]
    return {
        "calls": len(calls),
        "schema_errors": sum(c["schema_error"] for c in calls),
        "any_loop": bool(loops),
        "schema_loop": any(x["schema"] for x in loops),
        "other_loop": any(not x["schema"] for x in loops),
        "had_schema_error": first is not None,
        "fixed_after_first_error": fixed,
    }


def fisher(a: int, n1: int, b: int, n2: int) -> float:
    k = a + b
    w = {x: comb(n1, x) * comb(n2, k - x) for x in range(max(0, k - n2), min(n1, k) + 1)}
    return sum(v for v in w.values() if v <= w[a]) / comb(n1 + n2, k)


def wilson(k: int, n: int, z: float = 1.959964) -> tuple:
    p, d = k / n, 1 + z * z / n
    mid, half = (p + z * z / (2 * n)) / d, z * sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return mid - half, mid + half


def newcombe(a: int, n1: int, b: int, n2: int) -> tuple:
    p, q = a / n1, b / n2
    (l1, u1), (l2, u2) = wilson(a, n1), wilson(b, n2)
    return p - q, p - q - sqrt((p - l1) ** 2 + (u2 - q) ** 2), p - q + sqrt((u1 - p) ** 2 + (q - l2) ** 2)


def check_phase1() -> int:
    bad = n = 0
    for path in sorted((ROOT / "logs").glob("20261224_taskb_*/summary.json")):
        m = json.loads(path.read_text())["metrics"]
        got = classify(path.parent / "opencode_events.jsonl")
        if m.get("max_identical_tool_repeat") is None:
            print(f"SKIP {path.parent.name}: no tool calls")
            continue
        n += 1
        want = m["max_identical_tool_repeat"] >= 3 or (m.get("max_cycle_repeat") or 0) >= 3
        note = "" if want == got["any_loop"] else "  <-- differs"
        bad += bool(note)
        if note or got["any_loop"]:
            print(f"{path.parent.name}: recorded={want} any={got['any_loop']} schema={got['schema_loop']} other={got['other_loop']}{note}")
    print(f"checked={n} differs={bad}")
    return bad


def report(registry: Path = REGISTRY) -> None:
    rows = [json.loads(x) for x in registry.read_text().splitlines() if x.strip()]
    main = [r for r in rows if r["phase"] == "main"]
    runs: Dict[str, list] = {c: [] for c in CONDITIONS}
    for r in main:
        if r["valid"]:
            runs[r["condition"]].append((r, classify(ROOT / "logs" / r["exp_id"] / "opencode_events.jsonl")))
    print(f"main rows={len(main)} invalid={sum(not r['valid'] for r in main)}")
    print("cond n any_loop schema_loop other_loop had_error fixed/evaluable completed median_sec median_turns calls failed")
    for c in CONDITIONS:
        xs = runs[c]
        if not xs:
            continue
        ev = [k["fixed_after_first_error"] for _, k in xs if k["fixed_after_first_error"] is not None]
        ms = [r["summary"]["metrics"] for r, _ in xs]
        turns = [m["turns_observed"] for m in ms if m["turns_observed"] is not None]
        print(c, len(xs), sum(k["any_loop"] for _, k in xs), sum(k["schema_loop"] for _, k in xs), sum(k["other_loop"] for _, k in xs),
              sum(k["had_schema_error"] for _, k in xs), f"{sum(ev)}/{len(ev)}", sum(m["completed"] for m in ms),
              round(median(r["summary"]["runtime_sec"] for r, _ in xs), 1), median(turns) if turns else None,
              sum(m["tool_calls_total"] or 0 for m in ms), sum(m["tool_calls_failed"] or 0 for m in ms))
    if not all(runs[c] for c in "ABC"):
        for c in CONDITIONS:
            if runs[c]:
                k_any, n_c = sum(x["any_loop"] for _, x in runs[c]), len(runs[c])
                lo, hi = wilson(k_any, n_c)
                print(f"{c}: any_loop={k_any}/{n_c} CI95=[{lo:.3f},{hi:.3f}]")
        return
    # Primary outcome: any loop, regardless of cause.
    k = {c: sum(x["any_loop"] for _, x in runs[c]) for c in "ABC"}
    n = {c: len(runs[c]) for c in "ABC"}
    ps = sorted((fisher(k["A"], n["A"], k[c], n[c]), c) for c in "BC")
    adj = {ps[0][1]: min(1.0, 2 * ps[0][0])}
    adj[ps[1][1]] = max(adj[ps[0][1]], ps[1][0])
    for p, c in ps:
        d, lo, hi = newcombe(k["A"], n["A"], k[c], n[c])
        print(f"A-{c}: diff={d:.3f} CI95=[{lo:.3f},{hi:.3f}] p={p:.4f} p_holm={adj[c]:.4f}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check-phase1", action="store_true")
    ap.add_argument("--registry", type=Path, default=REGISTRY)
    args = ap.parse_args()
    if args.check_phase1:
        raise SystemExit(1 if check_phase1() else 0)
    report(args.registry)
