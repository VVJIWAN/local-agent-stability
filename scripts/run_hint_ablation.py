#!/usr/bin/env python3
"""Run the hint ablation (experiments/plan_hint_ablation.md) with its own mlx-serve.

  run_hint_ablation.py --phase pilot|main --model-dir <MODEL_DIR>

Main runs resume from the registry: finished slots are skipped, invalid runs are repeated
in place under a new id. Results are not summarized here, to avoid interim looks.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from run_experiment import parse_prometheus_counters, sha256_file  # noqa: E402

REGISTRY = ROOT / "experiments" / "runs_hint_ablation.jsonl"
URL = "http://127.0.0.1:11234"
SEED, BLOCKS = 20261224, 20
TEMPERATURE = "0.60"
IDLE_WAIT_SEC = 120
MAX_INVALID, MAX_INVALID_STREAK = 8, 3
SERVER_FLAGS = (
    "--serve --port 11234 --host 127.0.0.1 --log-level info --model-dir {d} --model-dir {h}/.mlx-serve/models "
    "--ctx-size 65536 --no-vision --metrics --pld --pld-draft-len 5 --pld-key-len 3 --ane-prefill --ane-image "
    "--no-w8a8 --prefix-cache-entries 1 --prefix-cache-disk off --max-resident-mem 24GB "
    "--max-resident-models 1 --skip-mem-preflight"
)


def schedule() -> List[str]:
    rng = random.Random(SEED)
    out: List[str] = []
    for _ in range(BLOCKS):
        block = list("ABCD")
        rng.shuffle(block)
        out += block
    return out


def counters() -> Optional[Dict[str, float]]:
    try:
        with urllib.request.urlopen(URL + "/metrics", timeout=5) as r:
            return parse_prometheus_counters(r.read().decode("utf-8", "replace"))
    except OSError:
        return None


def rows() -> List[Dict[str, Any]]:
    return [json.loads(x) for x in REGISTRY.read_text().splitlines() if x.strip()] if REGISTRY.exists() else []


class Bench:
    def __init__(self, model_dir: str, phase: str) -> None:
        self.model_dir, self.phase = model_dir, phase
        self.proc: Optional[subprocess.Popen] = None
        self.log: Optional[Path] = None
        self.cfg_hash = self.config_hash()

    @staticmethod
    def config_hash() -> str:
        cfg = json.loads((ROOT / "configs/hint_ablation_a.json").read_text())
        joined = "".join(str(sha256_file(Path(p).expanduser())) for p in cfg["opencode_config_paths"])
        return hashlib.sha256(joined.encode()).hexdigest()

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(20)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(10)
        self.proc = None

    def start(self) -> None:
        self.stop()
        if counters() is not None:
            raise SystemExit("port 11234 is already served by another process; not touching it")
        self.log = ROOT / "logs" / f"hd_server_{datetime.now():%Y%m%d_%H%M%S}.log"
        flags = SERVER_FLAGS.format(d=self.model_dir, h=Path.home()).split(" ")
        self.proc = subprocess.Popen(["mlx-serve", *flags], stdout=self.log.open("wb"), stderr=subprocess.STDOUT,
                                     start_new_session=True)
        deadline = time.monotonic() + 60
        while counters() is None:
            if self.proc.poll() is not None or time.monotonic() > deadline:
                raise SystemExit(f"mlx-serve did not start; see {self.log}")
            time.sleep(0.5)
        if not self.run("A", "warmup", None)["valid"]:
            raise SystemExit("warmup run was invalid; stopping")

    def wait_idle(self) -> bool:
        deadline = time.monotonic() + IDLE_WAIT_SEC
        while time.monotonic() < deadline:
            c = counters()
            if c is None:
                return False
            if not c.get("vllm:num_requests_running") and not c.get("vllm:num_requests_waiting"):
                return True
            time.sleep(1)
        return False

    def next_id(self, phase: str) -> str:
        prefix = {"warmup": "hd_w", "pilot": "hd_p", "main": "hd_"}[phase]
        width = 3 if phase == "main" else 2
        i = 1
        while (ROOT / "logs" / f"{prefix}{i:0{width}d}").exists():
            i += 1
        return f"{prefix}{i:0{width}d}"

    def run(self, cond: str, phase: str, slot: Optional[int]) -> Dict[str, Any]:
        if not self.wait_idle():
            if phase == "warmup":
                raise SystemExit("server not idle before warmup")
            print("server not idle or unreachable; restarting", flush=True)
            self.start()
        assert self.log is not None and self.proc is not None
        exp_id, offset, before = self.next_id(phase), self.log.stat().st_size, counters() or {}
        hash_before = self.config_hash()
        res = subprocess.run([sys.executable, str(ROOT / "scripts/run_experiment.py"), "--config",
                              f"configs/hint_ablation_{cond.lower()}.json", "--exp-id", exp_id],
                             cwd=ROOT, capture_output=True, text=True)
        after = counters()
        with self.log.open("rb") as f:
            f.seek(offset)
            chunk = f.read().decode("utf-8", "replace")
        (ROOT / "logs" / exp_id).mkdir(exist_ok=True)
        (ROOT / "logs" / exp_id / "server.log").write_text(chunk)
        temps = sorted(set(re.findall(r"POST /v1/chat/completions \(.*?temp=([\d.]+)", chunk)))
        spath = ROOT / "logs" / exp_id / "summary.json"
        summary = json.loads(spath.read_text()) if spath.exists() else None

        reasons = []
        if res.returncode != 0 or summary is None:
            reasons.append(f"runner_exit_{res.returncode}: {res.stderr.strip()[-200:]}")
        elif summary["metrics"]["prefix_cache_hit_rate"] in (None, 0.0):
            reasons.append(f"cache_hit={summary['metrics']['prefix_cache_hit_rate']}")
        failed = None if after is None else (after.get("mlx_serve:request_failed_total", 0)
                                             - before.get("mlx_serve:request_failed_total", 0))
        if self.proc.poll() is not None or after is None:
            reasons.append("server_down")
        elif failed:
            reasons.append(f"server_request_failed={int(failed)}")
        if not hash_before == self.config_hash() == self.cfg_hash:
            reasons.append("opencode_config_changed")
        if temps != [TEMPERATURE]:
            reasons.append(f"temperature_seen={temps}")
        row = {"exp_id": exp_id, "phase": phase, "slot": slot, "condition": cond, "valid": not reasons,
               "invalid_reasons": reasons, "temperature_seen": temps, "server_log": self.log.name,
               "recorded_at": datetime.now().astimezone().isoformat(timespec="seconds"),
               "log_sha256": sha256_file(ROOT / "logs" / exp_id / "run.log"),
               "events_sha256": sha256_file(ROOT / "logs" / exp_id / "opencode_events.jsonl"), "summary": summary}
        with REGISTRY.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(f"{exp_id} phase={phase} slot={slot} valid={row['valid']} {reasons or ''} "
              f"sec={summary and summary['runtime_sec']}", flush=True)
        return row


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--phase", choices=["pilot", "main"], required=True)
    ap.add_argument("--model-dir", required=True)
    args = ap.parse_args()
    bench = Bench(args.model_dir, args.phase)
    plan = list("ABCD") if args.phase == "pilot" else schedule()
    try:
        bench.start()
        for slot, cond in enumerate(plan, 1):
            if args.phase == "main" and any(r["phase"] == "main" and r["slot"] == slot and r["valid"] for r in rows()):
                continue
            while not bench.run(cond, args.phase, slot)["valid"]:
                flags = [r["valid"] for r in rows() if r["phase"] == args.phase]
                streak = len(flags) >= MAX_INVALID_STREAK and not any(flags[-MAX_INVALID_STREAK:])
                if args.phase == "pilot" or flags.count(False) >= MAX_INVALID or streak:
                    print("stopping: invalid-run limit reached", flush=True)
                    return 4
        print("done", flush=True)
        return 0
    finally:
        bench.stop()


if __name__ == "__main__":
    raise SystemExit(main())
