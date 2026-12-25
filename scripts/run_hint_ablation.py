#!/usr/bin/env python3
"""Run a planned experiment with its own mlx-serve.

  run_hint_ablation.py --experiment hint|gemma4|breaker|argfix|confirm --phase pilot|main --model-dir <MODEL_DIR>

Plans: experiments/plan_hint_ablation.md, experiments/plan_gemma4_loop.md,
experiments/plan_loop_breaker.md, experiments/plan_arg_fixer.md, experiments/plan_arg_fixer_confirm.md

Main runs resume from the registry: finished slots are skipped, invalid runs are repeated
in place under a new id. Results are not summarized here, to avoid interim looks.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sqlite3
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from notify_discord import send  # noqa: E402
from run_experiment import parse_prometheus_counters, sha256_file  # noqa: E402

URL = "http://127.0.0.1:11234"
SEED = 20261224
EXPERIMENTS = {
    "hint": {"config": "hint_ablation", "registry": "runs_hint_ablation.jsonl", "prefix": "hd",
             "conditions": "ABCD", "blocks": 20, "pilot": "ABCD", "max_invalid": 8,
             "ctx": 65536, "min_budget_mb": 0},
    "gemma4": {"config": "gemma4_loop", "registry": "runs_gemma4_loop.jsonl", "prefix": "g4",
               "conditions": "A", "blocks": 20, "pilot": "AA", "max_invalid": 5,
               "ctx": 32768, "min_budget_mb": 1400},
    "breaker": {"config": "loop_breaker", "registry": "runs_loop_breaker.jsonl", "prefix": "lb",
                "conditions": "AB", "blocks": 30, "pilot": "ABBB", "max_invalid": 6,
                "ctx": 65536, "min_budget_mb": 0, "seed": 20261225},
    "argfix": {"config": "arg_fixer", "registry": "runs_arg_fixer.jsonl", "prefix": "af",
               "conditions": "AB", "blocks": 40, "pilot": "ABB", "max_invalid": 8,
               "ctx": 65536, "min_budget_mb": 0, "seed": 20261226},
    "confirm": {"config": "arg_fixer_confirm", "registry": "runs_arg_fixer_confirm.jsonl", "prefix": "ac",
                "conditions": "AB", "blocks": 40, "pilot": "AAAAABB", "max_invalid": 8,
                "ctx": 65536, "min_budget_mb": 0, "seed": 20261227, "balanced": True},
}
TEMPERATURE = "0.60"
IDLE_WAIT_SEC = 120
MAX_INVALID_STREAK, MAX_BUDGET_STARTS = 3, 4
SERVER_FLAGS = (
    "--serve --port 11234 --host 127.0.0.1 --log-level info --model-dir {d} --model-dir {h}/.mlx-serve/models "
    "--ctx-size {ctx} --no-vision --metrics --pld --pld-draft-len 5 --pld-key-len 3 --ane-prefill --ane-image "
    "--no-w8a8 --prefix-cache-entries 1 --prefix-cache-disk off --max-resident-mem 24GB "
    "--max-resident-models 1 --skip-mem-preflight"
)


def schedule(conditions: str = "ABCD", blocks: int = 20, seed: int = SEED) -> List[str]:
    rng = random.Random(seed)
    out: List[str] = []
    for _ in range(blocks):
        block = list(conditions)
        rng.shuffle(block)
        out += block
    return out


def balanced_schedule(blocks: int, seed: int) -> List[str]:
    """Two-arm blocks, half starting with A and half with B; only the order of blocks is random."""
    pairs = ["AB", "BA"] * (blocks // 2)
    random.Random(seed).shuffle(pairs)
    return list("".join(pairs))


def pending_automations() -> List[str]:
    """Ids of OpenCode automations left by a sandbox run that could still fire. Read-only."""
    db = Path.home() / ".local/share/opencode/opencode.db"
    if not db.exists():
        return []
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)
    try:
        return [i for i, in con.execute("select id from automation where directory like ? and status = 'active'",
                                        (f"{ROOT}/sandbox/%",))]
    finally:
        con.close()


def counters() -> Optional[Dict[str, float]]:
    try:
        with urllib.request.urlopen(URL + "/metrics", timeout=5) as r:
            return parse_prometheus_counters(r.read().decode("utf-8", "replace"))
    except OSError:
        return None


def effective_budget(log_text: str) -> float:
    """Budget in force: the 'resident=a / b MB' line; 'budget clamped' is absent when nothing was clamped."""
    found = re.findall(r"\[hot-cache\] (?:resident=[\d.]+ /|budget (?:clamped|revised) [\d.]+ ->) ([\d.]+) MB", log_text)
    return float(found[-1]) if found else 0.0


def cache_stats(log_text: str) -> Dict[str, Any]:
    """Hot-cache budget and entry size as logged by the server during one run."""
    pairs = [(float(a), float(b)) for a, b in re.findall(r"\[hot-cache\] resident=([\d.]+) / ([\d.]+) MB", log_text)]
    return {
        "budget_mb": sorted({b for _, b in pairs}),
        "max_resident_mb": max((a for a, _ in pairs), default=None),
        "skipped": len(re.findall(r"\[hot-cache\][^\n]*skip", log_text)),
    }


class Bench:
    def __init__(self, model_dir: str, exp: Dict[str, Any]) -> None:
        self.model_dir, self.exp = model_dir, exp
        self.registry = ROOT / "experiments" / exp["registry"]
        self.proc: Optional[subprocess.Popen] = None
        self.log: Optional[Path] = None
        self.cfg_hash = self.config_hash()

    def rows(self) -> List[Dict[str, Any]]:
        if not self.registry.exists():
            return []
        return [json.loads(x) for x in self.registry.read_text().splitlines() if x.strip()]

    def config_hash(self) -> str:
        cfg = json.loads((ROOT / f"configs/{self.exp['config']}_a.json").read_text())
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
        for _ in range(MAX_BUDGET_STARTS):
            self.launch()
            budget = self.load_model()
            print(f"cache budget {budget} MB (minimum {self.exp['min_budget_mb']})", flush=True)
            if budget >= self.exp["min_budget_mb"]:
                break
        else:
            raise SystemExit("cache budget stayed below the minimum; stopping")
        if not self.run("A", "warmup", None)["valid"]:
            raise SystemExit("warmup run was invalid; stopping")

    def load_model(self) -> float:
        """Load the model with a one-token request and return the logged cache budget."""
        cfg = json.loads((ROOT / f"configs/{self.exp['config']}_a.json").read_text())
        body = {"model": cfg["model"].split("/", 1)[1], "max_tokens": 1, "messages": [{"role": "user", "content": "hi"}]}
        req = urllib.request.Request(URL + "/v1/chat/completions", json.dumps(body).encode(),
                                     {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=180) as r:
            r.read()
        assert self.log is not None
        return effective_budget(self.log.read_text(errors="replace"))

    def launch(self) -> None:
        self.stop()
        if counters() is not None:
            raise SystemExit("port 11234 is already served by another process; not touching it")
        self.log = ROOT / "logs" / f"{self.exp['prefix']}_server_{datetime.now():%Y%m%d_%H%M%S}.log"
        flags = SERVER_FLAGS.format(d=self.model_dir, h=Path.home(), ctx=self.exp["ctx"]).split(" ")
        self.proc = subprocess.Popen(["mlx-serve", *flags], stdout=self.log.open("wb"), stderr=subprocess.STDOUT,
                                     start_new_session=True)
        deadline = time.monotonic() + 60
        while counters() is None:
            if self.proc.poll() is not None or time.monotonic() > deadline:
                raise SystemExit(f"mlx-serve did not start; see {self.log}")
            time.sleep(0.5)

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
        prefix = self.exp["prefix"] + {"warmup": "_w", "pilot": "_p", "main": "_"}[phase]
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
                              f"configs/{self.exp['config']}_{cond.lower()}.json", "--exp-id", exp_id],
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
        if summary and (summary.get("breaker") or {}).get("resume_failed"):
            reasons.append("resume_failed")
        fix = (summary or {}).get("argfix")
        if fix and fix["proxy_errors"]:
            reasons.append(f"proxy_errors={fix['proxy_errors']}")
        if fix and summary["metrics"]["tool_calls_total"] and not fix["calls"]:
            reasons.append("proxy_bypassed")
        if not hash_before == self.config_hash() == self.cfg_hash:
            reasons.append("opencode_config_changed")
        if temps != [TEMPERATURE]:
            reasons.append(f"temperature_seen={temps}")
        row = {"exp_id": exp_id, "phase": phase, "slot": slot, "condition": cond, "valid": not reasons,
               "invalid_reasons": reasons, "temperature_seen": temps, "cache": cache_stats(chunk),
               "context_rejected": len(re.findall(r"-> 400 \(prompt \d+ tokens exceeds ctx_size", chunk)), "server_log": self.log.name,
               "recorded_at": datetime.now().astimezone().isoformat(timespec="seconds"),
               "log_sha256": sha256_file(ROOT / "logs" / exp_id / "run.log"),
               "events_sha256": sha256_file(ROOT / "logs" / exp_id / "opencode_events.jsonl"), "summary": summary}
        with self.registry.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(f"{exp_id} phase={phase} slot={slot} valid={row['valid']} {reasons or ''} "
              f"sec={summary and summary['runtime_sec']}", flush=True)
        return row


def progress(name: str, slot: int, total: int, rows: List[Dict[str, Any]]) -> str:
    """Timing and validity only: loop and completion results stay unread until the end."""
    secs = [r["summary"]["runtime_sec"] for r in rows if r["valid"]]
    left = (total - slot) * sum(secs) / len(secs)
    eta = datetime.fromtimestamp(time.time() + left)
    return f"[{name}] {slot}/{total} 완료, 무효 {sum(not r['valid'] for r in rows)}건, 예상 종료 {eta:%H:%M}"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--experiment", choices=sorted(EXPERIMENTS), required=True)
    ap.add_argument("--phase", choices=["pilot", "main"], required=True)
    ap.add_argument("--model-dir", required=True)
    ap.add_argument("--ack-automation", nargs="*", default=[], help="pending automation ids already reviewed")
    ap.add_argument("--notify", action="store_true", help="report progress quarters and the end to Discord")
    args = ap.parse_args()
    notify = send if args.notify else (lambda message: False)
    exp = EXPERIMENTS[args.experiment]
    bench = Bench(args.model_dir, exp)
    plan = list(exp["pilot"]) if args.phase == "pilot" else (
        balanced_schedule(exp["blocks"], exp["seed"]) if exp.get("balanced")
        else schedule(exp["conditions"], exp["blocks"], exp.get("seed", SEED)))
    ending = "오류로 중단됨"
    try:
        bench.start()
        notify(f"[{args.experiment}] {args.phase} 시작, 총 {len(plan)}건")
        for slot, cond in enumerate(plan, 1):
            if args.phase == "main" and any(r["phase"] == "main" and r["slot"] == slot and r["valid"] for r in bench.rows()):
                continue
            while not bench.run(cond, args.phase, slot)["valid"]:
                flags = [r["valid"] for r in bench.rows() if r["phase"] == args.phase]
                streak = len(flags) >= MAX_INVALID_STREAK and not any(flags[-MAX_INVALID_STREAK:])
                if args.phase == "pilot" or flags.count(False) >= exp["max_invalid"] or streak:
                    print("stopping: invalid-run limit reached", flush=True)
                    ending = "무효 실행 한도에 걸려 중단됨"
                    return 4
            if exp.get("balanced"):
                pending = set(pending_automations()) - set(args.ack_automation)
                if pending:
                    print("stopping: pending OpenCode automations", sorted(pending), flush=True)
                    ending = "예약 작업이 남아 확인을 위해 멈춤"
                    return 5
            if slot < len(plan) and slot % max(1, len(plan) // 4) == 0:
                notify(progress(args.experiment, slot, len(plan), [r for r in bench.rows() if r["phase"] == args.phase]))
        print("done", flush=True)
        ending = "완료"
        return 0
    finally:
        bench.stop()
        notify(f"[{args.experiment}] {args.phase} {ending}")


if __name__ == "__main__":
    raise SystemExit(main())
