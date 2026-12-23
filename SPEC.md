# Local Agent Stability — Experiment Spec

## 1. 목적
로컬 코딩 에이전트(`OpenCode v2.6.6` + `mlx-serve`)의 폭주·루프 현상과 설정별 동작을 단일 변수 비교로 재현·측정한다.

## 2. 확인된 실행 환경 (기준선)
- 레포: `/Volumes/MySSD/Projects/local-agent-stability`
- OpenCode CLI: `/Applications/OpenCode.app/Contents/Resources/opencode-cli` (`v2.6.6`)
- `mlx-serve`: `http://127.0.0.1:11234/v1` (실행 플래그: `--serve --port 11234 --host 127.0.0.1 --log-level info --model-dir /Volumes/MySSD/models --model-dir /Users/vvjiwan/.mlx-serve/models --ctx-size 65536 --no-vision --metrics --pld --pld-draft-len 5 --pld-key-len 3 --ane-prefill --ane-image --no-w8a8 --prefix-cache-entries 1 --prefix-cache-disk off --max-resident-mem 24GB --max-resident-models 1 --skip-mem-preflight`)
- 대상 모델 ID: `mlx-serve/dsif2012/Nemotron-Labs-Cascade-3-30B-A3B-MLX-4bit` (추가 비교 모델: `mlx-serve/gemma-4-26b-a4b-it-4bit`, `mlx-serve/mlx-community/Qwen3.8-27B-4bit`)
  - `Cascade-3` 디스크 크기: `17,775,425,379` bytes (~16.6 GiB), `context_length: 65536`
  - `~/.config/opencode/opencode.jsonc` 기준 `body`: 초기 기준선 `temperature=0.6` → 현재 설정 `temperature=0.0` (공통: `top_p=0.95`, `top_k=20`, `repetition_penalty=1.05`, `limit.context=65536`, `limit.output=8192`)
- 머신 메모리(API 보고값): `total_mib: 32768`, `free_mib: 15888` (유휴 시점 1회 관측값)

## 3. 디렉터리 구조
- `tasks/`: 고정 평가 태스크 원본 (수정 금지)
- `sandbox/<exp_id>/`: 실행마다 `tasks/`에서 새로 복사해 쓰는 격리 작업 디렉터리 (기존 `exp_id` 덮어쓰기 금지)
- `configs/`: 실행 설정 JSON (고정 조건 + 변경 변수)
- `scripts/`: 메모리 스냅샷(`snapshot_mem.sh`) 및 실행 래퍼(`run_experiment.py`)
- `logs/<exp_id>/`: 원본 로그 (`run.log`, `opencode_events.jsonl`, `mem_before.txt`, `mem_after.txt`, `verify.log`, `summary.json`)
- `experiments/runs.jsonl`: `exp-log` append-only 레지스트리 (비교 대상 종료 run만 기록)

## 4. 고정 조건 vs 변경 변수 (단일 변수 원칙)
- **고정 조건**: 태스크(`tasks/task_a_calc`: 초기 베이스라인·워밍업, `tasks/task_b_loop`: 주 비교 평가), 기본 프롬프트(`prompt.txt`), `max_turns=20`, 기본 `timeout_sec=180`, `repeat_limit=3`, `~/.config/opencode/AGENTS.md` 및 `opencode.jsonc` (실행마다 SHA-256 기록), `mlx-serve` 플래그
- **변경 변수 (1회 비교당 정확히 1개)**:
  - 모델 ID (`Cascade-3`, `Gemma-4`, `Qwen3.8-27B`)
  - 샘플링 파라미터 (`temperature`: `0.6` vs `0.0`, 그 외 `top_p`, `top_k`, `repetition_penalty`)
  - 타임아웃 (`timeout_sec`: `180` vs `600`)
  - 프롬프트 힌트 (`prompt.txt` vs `prompt_schema_hint.txt` — 스키마 안내와 `Invalid arguments` 재시도 규칙을 함께 포함)
  - 컨텍스트 크기 (`--ctx-size`)
  - 추론 가속 (`--pld` on/off)
- 참고: `~/.config/opencode/opencode.jsonc`에는 글로벌 MCP 서버 `browse`가 등록되어 있다. 변경 없이 고정 조건으로 취급한다.

## 5. 폭주·실패 판정 기준 (정량 기준)
임계치는 베이스라인 실행 전에 확정하며, 비교 스윕 도중 변경하지 않는다.
- `max_turns`: `20` (**사후 판정 기준** — 실행 중인 에이전트를 강제 중단하지 않음. 실제 `cascade3_temp0_clean_t04`에서 최대 `63`턴 진행 관측)
- `timeout_sec`: `180` (타임아웃 확장 비교 시 `600`)
- `repeat_limit`: `3` (정규화된 `(tool_name, args_hash)` 동일 호출 연속 3회)

`exp-log` `status` 매핑 우선순위 (상위 조건 우선):
1. `oom`: 메모리 부족 종료 / 강제 kill / 명시적 OOM 로그
2. `aborted`: `timeout_exceeded == true` 또는 사용자/래퍼 중단
3. `diverged`: `max_identical_tool_repeat >= repeat_limit` OR `max_cycle_repeat >= repeat_limit` (주기 2~5) OR `turn_limit_exceeded == true` OR `output_anomaly == true`
4. `failed`: `completed == false` 또는 에이전트 비정상 종료
5. `ok`: `completed == true` 이고 위 조건 미해당

> 표기 유의: `aborted`가 `diverged`보다 우선하므로, 루프 상태에서 타임아웃된 run은 `status="aborted"`로 기록된다. 보고서 표에서는 기존 `status`를 유지하되 **루프 여부(`max_identical_tool_repeat >= 3` 또는 `max_cycle_repeat >= 3`)를 별도 열**로 표기한다.

보조 루프 지표: `max_identical_tool_total` (동일 `(tool_name, args_hash)` 누적 최대 호출 횟수), `detected_cycle_period` (`max_cycle_repeat >= 2`일 때의 주기).

누락값 원칙: 원본 로그에서 직접 확인되지 않은 값은 `0`이나 추정치 대신 `null`로 기록한다.

## 6. 메모리 기록 (`sudo` 없음, 실행 전·후 2회만)
- 시작 전 `logs/<exp_id>/mem_before.txt`, 종료 후 `logs/<exp_id>/mem_after.txt`
- 수집 명령: `sysctl vm.swapusage`, `memory_pressure -Q`, `pmset -g therm`(OS 경고 여부만), `ps -o pid,rss,vsz,%mem,etime,comm -p <mlx_serve_pid>`
- 기본 제외: 상시 폴링, 정밀 GPU 온도·전력(`powermetrics`) — 장시간 스윕에서 후반부 `tok/s` 저하가 관측될 때만 추가 검토

## 7. 로그 및 감사 절차
1. 모든 `logs/<exp_id>/run.log` 첫 50줄 이내에 `[EXP_META] git_commit=<hash|null> git_dirty=<true|false|null>` 출력
2. 장시간 반복 스윕 직전: `preflight-check` 드라이런 게이트 실행
3. 비교 대상 run 종료 후: `exp-log`로 `experiments/runs.jsonl`에 기록 및 `diff` / `export-md`
4. 종료 시 1회 (경량 Goldfish 검증): `research-audit`으로 원본 로그 ↔ 결과 표 수치 대조
