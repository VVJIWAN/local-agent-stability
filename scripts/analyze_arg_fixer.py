#!/usr/bin/env python3
"""Compare the argument fixer OFF (A) and ON (B). Completion is re-verified with the original test file.

  analyze_arg_fixer.py                                            phase 5
  analyze_arg_fixer.py --registry runs_arg_fixer_confirm.jsonl    phase 6 (also runs experiments/checks)
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import tempfile
from collections import Counter
from pathlib import Path
from statistics import median

from analyze_hint_ablation import ROOT, find_loops, fisher, load_calls, newcombe
from analyze_loop_breaker import verify



def extra_check(exp_id: str, task: Path) -> bool:
    """Behaviour outside the visible tests, from experiments/checks."""
    with tempfile.TemporaryDirectory() as tmp:
        for src in task.glob("*.py"):
            mine = ROOT / "sandbox" / exp_id / src.name
            if not src.name.startswith("test_") and mine.exists():
                shutil.copy(mine, tmp)
        shutil.copy(ROOT / "experiments" / "checks" / f"{task.name}.py", Path(tmp) / "extra_check.py")
        try:
            return subprocess.run(["python3", "-m", "unittest", "extra_check"], cwd=tmp, capture_output=True, timeout=30).returncode == 0
        except subprocess.TimeoutExpired:
            return False


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--registry", default="runs_arg_fixer.jsonl")
    registry = ROOT / "experiments" / ap.parse_args().registry
    rows = [r for r in map(json.loads, registry.read_text().splitlines()) if r["phase"] == "main"]
    print("invalid:", [(r["exp_id"], r["condition"], r["invalid_reasons"]) for r in rows if not r["valid"]])
    done, looped = {}, {}
    for cond, label in (("A", "OFF"), ("B", "ON")):
        xs = []
        for r in rows:
            if not r["valid"] or r["condition"] != cond:
                continue
            log = ROOT / "logs" / r["exp_id"]
            calls = load_calls(log / "opencode_events.jsonl")
            loops = find_loops(calls)
            task = ROOT / r["summary"]["config"]["task_dir"]
            ok, same = verify(r["exp_id"], task)
            has_extra = (ROOT / "experiments" / "checks" / f"{task.name}.py").exists()
            xs.append({"ok": ok, "extra": ok and extra_check(r["exp_id"], task) if has_extra else None, "same": same, "fix": r["summary"]["argfix"], "m": r["summary"]["metrics"],
                       "loop": bool(loops), "schema_loop": any(x["schema"] for x in loops) if loops else False,
                       "longest": max((x["reps"] * x["period"] for x in loops), default=0),
                       "arg_errors": sum(bool(c["schema_error"]) for c in calls),
                       "tools": Counter(c["tool"] for c in calls if c["error"] and not c["schema_error"]),
                       "sec": r["summary"]["runtime_sec"],
                       "compacted": "MUST summarize" in (log / "server.log").read_text(errors="replace")})
        if not xs:
            continue
        total = lambda f: sum(f(x) for x in xs)  # noqa: E731
        done[cond], looped[cond] = (total(lambda x: x["ok"]), len(xs)), (total(lambda x: x["loop"]), len(xs))
        print(f"{label}: n={len(xs)} completed={done[cond][0]} (recorded {total(lambda x: x['m']['completed'])}) "
              f"looped={looped[cond][0]} schema_loop={total(lambda x: x['schema_loop'])} "
              f"completed_with_loop={total(lambda x: x['ok'] and x['loop'])} "
              f"timeouts={total(lambda x: x['m']['timeout_exceeded'])} test_file_changed={total(lambda x: not x['same'])}")
        print(f"   fixable={total(lambda x: x['fix']['fixable'])} in {total(lambda x: x['fix']['fixable'] > 0)} runs, "
              f"fixed={total(lambda x: x['fix']['fixed'])} unparsed={total(lambda x: x['fix']['unparsed'])} "
              f"arg_errors_left={total(lambda x: x['arg_errors'])} compacted={total(lambda x: x['compacted'])}")
        if xs[0]["extra"] is not None:
            print(f"   completed_and_extra_checks={total(lambda x: bool(x['extra']))} "
                  f"completed_before_timeout={total(lambda x: x['ok'] and not x['m']['timeout_exceeded'])}")
        print(f"   median_sec={median(x['sec'] for x in xs):.1f} "
              f"median_gen_tokens={median(x['m']['server_gen_tokens'] for x in xs)} "
              f"longest_repeat_median={median(x['longest'] for x in xs)} "
              f"other_errors={dict(sum((x['tools'] for x in xs), Counter()))}")
    if len(done) == 2:
        for name, d in (("completion", done), ("loops", looped)):
            (a, n1), (b, n2) = d["B"], d["A"]
            diff, lo, hi = newcombe(a, n1, b, n2)
            print(f"ON-OFF {name}: diff={diff:.3f} CI95=[{lo:.3f},{hi:.3f}] p={fisher(a, n1, b, n2):.4f}")


if __name__ == "__main__":
    main()
