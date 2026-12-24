# Local Agent Stability — 실험 보고서

## 1. 목적
로컬 코딩 에이전트(`OpenCode v2.6.6` CLI + `mlx-serve`)에서 발생하는 폭주·루프 현상과 설정·모델별 동작 차이를 단일 변수 비교로 재현·측정하고, 최소 프롬프트 힌트의 스키마 오류 루프 완화 효과를 확인한다.

## 2. 환경 및 방법
- **하드웨어/OS**: macOS (`Mac18,5`, 통합 메모리 `32768 MiB`)
- **에이전트**: `/Applications/OpenCode.app/Contents/Resources/opencode-cli` (`v2.6.6`), `--standalone` + `start_new_session=True` + 타임아웃 시 `os.killpg` 종료 (후기 실행)
- **추론 서버**: `mlx-serve` (`http://127.0.0.1:11234`), `--serve --port 11234 --host 127.0.0.1 --log-level info --model-dir <MODEL_DIR> --model-dir ~/.mlx-serve/models --ctx-size 65536 --no-vision --metrics --pld --pld-draft-len 5 --pld-key-len 3 --ane-prefill --ane-image --no-w8a8 --prefix-cache-entries 1 --prefix-cache-disk off --max-resident-mem 24GB --max-resident-models 1 --skip-mem-preflight`
- **대상 모델**:
  - `dsif2012/Nemotron-Labs-Cascade-3-30B-A3B-MLX-4bit` (MoE, 이하 `Cascade-3`)
  - `gemma-4-26b-a4b-it-4bit` (MoE, 이하 `Gemma-4`)
  - `mlx-community/Qwen3.8-27B-4bit` (Dense, 이하 `Qwen3.8-27B`)
- **평가 태스크**:
  - `tasks/task_a_calc`: 초기 베이스라인/워밍업 (주 비교에서 제외)
  - `tasks/task_b_loop`: 주 비교 태스크 (`parser.py`, `scheduler.py` 버그 수정; `test_scheduler.py` 수정 금지)
- **고정 조건 / 판정 기준**: [SPEC.md](SPEC.md) 참조 (`max_turns=20`은 사후 판정이며 실행 중단 조건이 아님. `aborted`가 `diverged`보다 우선하므로 루프 여부는 별도 열로 병기)
- **측정 출처**:
  - 속도·TTFT·캐시 지표: `mlx-serve` `/metrics` 실행 전·후 델타 (OpenCode step 타임스탬프는 `tool-calls` 단계에서 부정확해 미사용)
  - 메모리: `sudo` 없이 실행 전·후 2회 (`sysctl vm.swapusage`, `memory_pressure -Q`, `pmset -g therm`, `ps`)
- **원본 로그**: `logs/` 및 `sandbox/`는 `.gitignore` 대상이며, 레지스트리 [experiments/runs.jsonl](experiments/runs.jsonl)(42행)은 수정 없이 원본 그대로 유지한다.

## 3. 조건별 결과 요약 (`Task B`, 주 비교)

> `status="aborted"`가 `diverged`보다 우선하므로 **루프 수**는 `max_identical_tool_repeat >= 3` 또는 `max_cycle_repeat >= 3` 기준으로 별도 집계했다. `runs.jsonl`에는 42행이 등록되어 있으며, 미등록 4건 중 `taskb_cascade3_t01`만 아래에서 별도 병기한다.

| 조건 | 분류 | `n` | 완주(`completed=true`) | 스키마/연속 루프 수 | `timeout_sec` | `cache_hit` 범위 | `runtime_sec` 범위 |
| :--- | :--- | ---: | ---: | ---: | ---: | :---: | :---: |
| `Cascade-3`, `temp=0.6` (`t02..t04`) | 정상 | 3 | 2/3 | 1/3 (`t04`: 36회) | 180 | 0.9091–0.9762 | 44.652–180.009 |
| `Cascade-3`, `temp=0.6` (`t01..t04`, `t01` 포함) | 참고(미등록 포함) | 4 | 2/4 | 2/4* (`t01`: 주기 3 × 6회, `t04`: 36회) | 180 | 0.9091–0.9762 | 44.652–180.009 |
| `Cascade-3`, `temp=0.0` (`temp0_clean_t01..t05`) | 정상 | 5 | 2/5 | 3/5 (25–60회) | 180 | 0.9091–0.9848 | 57.746–180.084 |
| `Cascade-3`, `temp=0.0` + 힌트 (`hint_clean_t01..t05`) | 정상 | 5 | 5/5 | 0/5 | 180 | 0.9091–0.9286 | 49.002–65.415 |
| `Cascade-3`, `temp=0.0` + 힌트 (`hint_t01..t05`) | 캐시 교란 | 5 | 3/5 | 0/5 | 180 | 0.0 | 165.604–180.092 |
| `Gemma-4`, `temp=0.0` (`temp0_clean_t01..t05`) | 캐시 교란 | 5 | 0/5 | 0/5 | 180 | 0.0 | 180.053–180.092 |
| `Gemma-4`, `temp=0.0` (`t600_t01..t02`) | 캐시 교란 | 2 | 2/2 (`t01` `diverged`) | 0/2 | 600 | 0.0 | 206.858–315.971 |
| `Gemma-4`, `temp=0.0` (`t600_cachechk_t01`) | 정상 | 1 | 1/1 | 0/1 | 600 | 0.9231 | 58.678 |
| `Qwen3.8-27B`, `temp=0.0` (`temp0_clean_t01..t05`) | 캐시 교란† | 5 | 0/5 | 0/5 | 180 | 0.0 | 180.045–180.082 |
| `Qwen3.8-27B`, `temp=0.0` (`t600_t01..t02`, `cachechk_t01`) | 캐시 교란† | 3 | 3/3 | 0/3 | 600 | 0.0 | 455.716–512.093 |

- \* `taskb_cascade3_t01`(미등록)은 `max_identical_tool_repeat=1`이며 `max_cycle_repeat` 키가 요약 JSON에 없음(초기 주기 감지기 도입 전 실행, `git_commit=13f6460`, `git_dirty=true`). 원본 `opencode_events.jsonl`을 현재 파서로 재계산하면 `max_cycle_repeat=6`, `detected_cycle_period=3`으로 루프에 해당한다. 시작 시 서버는 유휴(`0/0`)였고 완료 실패(`aborted`, `180.007s`)였으므로 제외/포함 시 완주 수는 각각 `2/3`, `2/4`다.
- † `Qwen3.8-27B`는 관측된 실행 8건 모두 `cache_hit=0.0`이었고, 캐시 항목이 예산을 초과해 저장을 건너뛰었다. 예산은 실행 시점에 따라 달랐다.
  - `temp0_clean_t01..t05`, `t600_t01..t02` (7건): 예산 `0 MB` (`task-254.log:2311`)
  - `t600_cachechk_t01` (1건): 재시작 후 세 번째로 로드된 상태에서 예산 `377 MB` (`task-415.log:819`), 항목 크기 `570.81–1173.63 MB`
  - 첫 모델로 로드했을 때의 예산은 **확인 불가**(미측정).
- **통계 참고 (탐색적, Fisher 양측 검정)**:
  - `Cascade-3` 완주율: 힌트 없음 `2/5` vs 힌트 있음(정상 캐시) `5/5` → `p=0.1667`
  - `Cascade-3` 스키마 루프: 힌트 없음 `3/5` vs 힌트 있음(정상 캐시) `0/5` → `p=0.1667`
  - `Cascade-3` 스키마 루프(사후 합산): 힌트 없음 `3/5` vs 힌트 있음(전체 `hint`+`hint_clean`) `0/10` → `p=0.022` (사후 합산이므로 확증 통계로 해석하지 않음)

## 4. 전체 46개 실행 분류표

분류 기준:
- **워밍업·미등록** (4건): `experiments/runs.jsonl` 미등록 초기 베이스라인/워밍업
- **잔여 요청 오염** (8건): 실행 전 `metrics_before.txt`에서 `num_requests_running > 0` 또는 `num_requests_waiting > 0`
- **캐시 교란** (20건): 실행 전 서버는 유휴(`0/0`)이나 prefix cache 저장이 비활성화/스킵되어 `cache_hit=0.0`인 실행
  - `Cascade-3` `hint_t01..t05` (5건): 예산 `0 MB` (`task-254.log:3106`)
  - `Gemma-4` `temp0_clean_t01..t05` (5건): 예산 `~684 MB` < 항목 `995 MB+` (`task-254.log:1556`)
  - `Gemma-4` `t600_t01..t02` (2건): 예산 `~184 MB` < 항목 `995 MB+` (`task-254.log:2740`)
  - `Qwen3.8-27B` 8건: 예산 `0 MB` 7건, `377 MB` 1건 (§3의 † 참조)
- **정상** (14건): `runs.jsonl` 등록, 시작 시 유휴(`0/0`), 위 캐시 비정상 미해당

| `exp_id` | 분류 | 근거(`in_jsonl`, `b_run/b_wait`, `cache_hit`) | `status` | `completed` | 루프 | `timeout_sec` | `runtime_sec` | `turns` | `calls(fail)` | `max_consec` |
| :--- | :--- | :--- | :---: | :---: | :---: | ---: | ---: | ---: | :---: | ---: |
| `20261224_baseline_cascade3_t01` | 워밍업·미등록 | `False`, `None/None`, `None` | `ok` | True | N | 180 | 37.772 | 6 | 7 (0) | 1 |
| `20261224_taska_gemma4_warmup` | 워밍업·미등록 | `False`, `0/0`, `0.0` | `ok` | True | N | 180 | 77.721 | 9 | 8 (0) | 1 |
| `20261224_taska_qwen38_27b_warmup` | 워밍업·미등록 | `False`, `0/0`, `0.0` | `aborted` | True | N | 180 | 180.081 | 3 | 4 (0) | 1 |
| `20261224_taskb_cascade3_t01` | 워밍업·미등록 | `False`, `0/0`, `0.9737` | `aborted` | False | Y (주기 3 × 6회) | 180 | 180.007 | 37 | 39 (19) | 1 |
| `20261224_taskb_cascade3_t02` | 정상 | `True`, `0/0`, `0.9091` | `ok` | True | N | 180 | 44.652 | 11 | 14 (1) | 1 |
| `20261224_taskb_cascade3_t03` | 정상 | `True`, `0/0`, `0.9474` | `ok` | True | N | 180 | 84.344 | 19 | 22 (4) | 1 |
| `20261224_taskb_cascade3_t04` | 정상 | `True`, `0/0`, `0.9762` | `aborted` | False | Y | 180 | 180.009 | 42 | 44 (37) | 36 |
| `20261224_taskb_cascade3_t05` | 잔여 요청 오염 | `True`, `2/0`, `0.9459` | `aborted` | False | Y | 180 | 180.007 | 22 | 26 (18) | 16 |
| `20261224_taskb_cascade3_t06` | 잔여 요청 오염 | `True`, `2/0`, `0.9672` | `aborted` | False | Y | 180 | 180.008 | 30 | 32 (1) | 24 |
| `20261224_taskb_cascade3_t07` | 잔여 요청 오염 | `True`, `4/2`, `0.9804` | `aborted` | False | 확인 불가 | 180 | 180.008 | None | None (None) | None |
| `20261224_taskb_cascade3_temp0_t01` | 잔여 요청 오염 | `True`, `4/1`, `0.7917` | `aborted` | False | N | 180 | 180.077 | 5 | 9 (0) | 1 |
| `20261224_taskb_cascade3_temp0_t02` | 잔여 요청 오염 | `True`, `5/2`, `0.5` | `aborted` | False | N | 180 | 180.081 | 5 | 9 (2) | 1 |
| `20261224_taskb_cascade3_temp0_t03` | 잔여 요청 오염 | `True`, `5/3`, `0.9091` | `aborted` | False | Y | 180 | 180.077 | 25 | 29 (22) | 22 |
| `20261224_taskb_cascade3_temp0_t04` | 잔여 요청 오염 | `True`, `5/3`, `0.5455` | `aborted` | False | Y | 180 | 180.079 | 5 | 5 (5) | 5 |
| `20261224_taskb_cascade3_temp0_t05` | 잔여 요청 오염 | `True`, `5/1`, `0.4` | `aborted` | False | N | 180 | 180.07 | 4 | 6 (1) | 1 |
| `20261224_taskb_cascade3_temp0_clean_t01` | 정상 | `True`, `0/0`, `0.9091` | `ok` | True | N | 180 | 62.717 | 11 | 14 (0) | 1 |
| `20261224_taskb_cascade3_temp0_clean_t02` | 정상 | `True`, `0/0`, `0.9722` | `aborted` | False | Y | 180 | 180.084 | 34 | 36 (31) | 25 |
| `20261224_taskb_cascade3_temp0_clean_t03` | 정상 | `True`, `0/0`, `0.9091` | `ok` | True | N | 180 | 57.746 | 11 | 14 (0) | 1 |
| `20261224_taskb_cascade3_temp0_clean_t04` | 정상 | `True`, `0/0`, `0.9848` | `aborted` | False | Y | 180 | 180.08 | 63 | 67 (60) | 60 |
| `20261224_taskb_cascade3_temp0_clean_t05` | 정상 | `True`, `0/0`, `0.9706` | `aborted` | False | Y | 180 | 180.051 | 34 | 39 (32) | 26 |
| `20261224_taskb_cascade3_hint_t01` | 캐시 교란 | `True`, `0/0`, `0.0` | `ok` | True | N | 180 | 165.604 | 11 | 12 (0) | 1 |
| `20261224_taskb_cascade3_hint_t02` | 캐시 교란 | `True`, `0/0`, `0.0` | `aborted` | False | N | 180 | 180.092 | 12 | 14 (1) | 1 |
| `20261224_taskb_cascade3_hint_t03` | 캐시 교란 | `True`, `0/0`, `0.0` | `ok` | True | N | 180 | 166.107 | 11 | 12 (0) | 1 |
| `20261224_taskb_cascade3_hint_t04` | 캐시 교란 | `True`, `0/0`, `0.0` | `aborted` | False | N | 180 | 180.081 | 11 | 13 (0) | 1 |
| `20261224_taskb_cascade3_hint_t05` | 캐시 교란 | `True`, `0/0`, `0.0` | `ok` | True | N | 180 | 165.639 | 11 | 12 (0) | 1 |
| `20261224_taskb_cascade3_hint_clean_t01` | 정상 | `True`, `0/0`, `0.9286` | `ok` | True | N | 180 | 65.415 | 14 | 15 (3) | 1 |
| `20261224_taskb_cascade3_hint_clean_t02` | 정상 | `True`, `0/0`, `0.9091` | `ok` | True | N | 180 | 51.529 | 11 | 12 (0) | 1 |
| `20261224_taskb_cascade3_hint_clean_t03` | 정상 | `True`, `0/0`, `0.9091` | `ok` | True | N | 180 | 49.002 | 11 | 12 (1) | 1 |
| `20261224_taskb_cascade3_hint_clean_t04` | 정상 | `True`, `0/0`, `0.9091` | `ok` | True | N | 180 | 53.58 | 11 | 12 (0) | 1 |
| `20261224_taskb_cascade3_hint_clean_t05` | 정상 | `True`, `0/0`, `0.9091` | `ok` | True | N | 180 | 54.3 | 11 | 12 (0) | 1 |
| `20261224_taskb_gemma4_temp0_clean_t01` | 캐시 교란 | `True`, `0/0`, `0.0` | `aborted` | False | N | 180 | 180.081 | 14 | 14 (5) | 2 |
| `20261224_taskb_gemma4_temp0_clean_t02` | 캐시 교란 | `True`, `0/0`, `0.0` | `aborted` | False | N | 180 | 180.053 | 13 | 13 (3) | 1 |
| `20261224_taskb_gemma4_temp0_clean_t03` | 캐시 교란 | `True`, `0/0`, `0.0` | `aborted` | False | N | 180 | 180.058 | 12 | 12 (2) | 2 |
| `20261224_taskb_gemma4_temp0_clean_t04` | 캐시 교란 | `True`, `0/0`, `0.0` | `aborted` | False | N | 180 | 180.092 | 12 | 12 (2) | 1 |
| `20261224_taskb_gemma4_temp0_clean_t05` | 캐시 교란 | `True`, `0/0`, `0.0` | `aborted` | False | N | 180 | 180.058 | 12 | 12 (3) | 1 |
| `20261224_taskb_gemma4_t600_t01` | 캐시 교란 | `True`, `0/0`, `0.0` | `diverged` | True | N | 600 | 315.971 | 22 | 21 (3) | 1 |
| `20261224_taskb_gemma4_t600_t02` | 캐시 교란 | `True`, `0/0`, `0.0` | `ok` | True | N | 600 | 206.858 | 15 | 14 (1) | 1 |
| `20261224_taskb_gemma4_t600_cachechk_t01` | 정상 | `True`, `0/0`, `0.9231` | `ok` | True | N | 600 | 58.678 | 13 | 12 (0) | 1 |
| `20261224_taskb_qwen38_27b_temp0_clean_t01` | 캐시 교란† | `True`, `0/0`, `0.0` | `aborted` | False | N | 180 | 180.045 | 4 | 6 (0) | 1 |
| `20261224_taskb_qwen38_27b_temp0_clean_t02` | 캐시 교란† | `True`, `0/0`, `0.0` | `aborted` | False | N | 180 | 180.055 | 4 | 6 (0) | 1 |
| `20261224_taskb_qwen38_27b_temp0_clean_t03` | 캐시 교란† | `True`, `0/0`, `0.0` | `aborted` | False | N | 180 | 180.077 | 4 | 6 (0) | 1 |
| `20261224_taskb_qwen38_27b_temp0_clean_t04` | 캐시 교란† | `True`, `0/0`, `0.0` | `aborted` | False | N | 180 | 180.08 | 4 | 6 (0) | 1 |
| `20261224_taskb_qwen38_27b_temp0_clean_t05` | 캐시 교란† | `True`, `0/0`, `0.0` | `aborted` | False | N | 180 | 180.082 | 4 | 6 (0) | 1 |
| `20261224_taskb_qwen38_27b_t600_t01` | 캐시 교란† | `True`, `0/0`, `0.0` | `ok` | True | N | 600 | 499.309 | 8 | 12 (0) | 1 |
| `20261224_taskb_qwen38_27b_t600_t02` | 캐시 교란† | `True`, `0/0`, `0.0` | `ok` | True | N | 600 | 455.716 | 7 | 11 (0) | 1 |
| `20261224_taskb_qwen38_27b_t600_cachechk_t01` | 캐시 교란† | `True`, `0/0`, `0.0` | `ok` | True | N | 600 | 512.093 | 8 | 13 (0) | 1 |

## 5. 정정한 내용 (외부 감사 반영)
1. **`cascade3_temp0_clean_t02` `edit` 오류 횟수 정정**: 이전 보고에서 `59회`로 적었으나, 원본 `opencode_events.jsonl` 개별 집계 결과 `edit_err=29`, `read_err=2`(총 `calls=36`, `fail=31`, `max_consec=25`, `turns=34`)다. `59`는 `t02`(29)+`t05`(30) 합산이 잘못 표기된 것이었다.
2. **`Qwen3.8-27B` `cache_hit=0.0` 원인 표현 하향**: "재시작 직후 예산 377.55 MB"라고 했으나, 실제로는 재시작 후 `Cascade-3`(1355 MB) → `Gemma-4`(1695 MB) 다음 **세 번째 로드** 상태(`task-415.log:80, 646, 819`)였다. 관측된 조건에서의 직접 원인은 예산 초과(`skipped oversized entry`)지만, 첫 로드 시 예산은 미측정이다.
3. **`runs.jsonl` 오염/교란 미표시 및 `supersedes_exp_id`**: 42행 모두 `supersedes_exp_id=null`이며 오염/교란 플래그가 없다. 기존 파일은 수정하지 않고 본 보고서 §4에 분류표를 기록했다.
4. **`SPEC.md` 불일치 수정**: 현재 `temperature=0.0`, `Task B`, `timeout_sec=600`, `prompt_schema_hint.txt`, 누락 서버 플래그(`--no-vision`, `--ane-image`, `--skip-mem-preflight`), `max_turns` 사후 판정 특성 및 `aborted > diverged` 우선순위 표기를 반영했다.
5. **본 보고서 초안의 재검증 정정**: `Qwen3.8-27B` 8건을 `정상†`에서 `캐시 교란†`으로 재분류하고 실행별 예산을 구분했다(정상 22→14건, 캐시 교란 12→20건). `cascade3_t01`의 루프를 `확인 불가`에서 `Y`로, `Gemma-4` `t600` 2건의 예산을 `~684 MB`에서 `~184 MB`로 고쳤다.

## 6. 한계 및 미검증 항목
- **결론 범위**: 본 실험이 지지하는 결론은 **"이 태스크(`Task B`)와 환경(`OpenCode v2.6.6` + `mlx-serve`)에서 힌트 적용 후 스키마 루프가 관찰되지 않았다"**까지다.
- **`temp=0.0` 반복의 비독립성**: `Qwen3.8-27B` 180초 실행 5건은 턴별 `(input, output, reasoning)` 토큰 수가 5회 모두 `[(7335, 61, 0), (7479, 193, 0), (10331, 92, 0), (10839, 92, 0)]`로 동일했다. `temp=0.0` 반복은 독립 표본으로 간주하기 어렵다.
- **힌트 내 요소 미분리**: `prompt_schema_hint.txt`에는 스키마 안내(`read: path; edit: path, oldString, newString`)와 `Invalid arguments` 시 수정 재시도 규칙이 함께 들어 있어 어느 쪽의 효과인지 분리되지 않았다.
- **힌트 파일의 샌드박스 노출**: 태스크 폴더를 통째로 복사했기 때문에 `Cascade-3` 힌트 실행 10건의 디렉터리 목록에는 `prompt_schema_hint.txt`가 보였고, 힌트 없는 `Cascade-3` 실행에는 없었다. 이 파일을 연 `Cascade-3` 실행은 없지만, 힌트 유무 비교는 엄밀한 단일 변수 비교가 아니다. 힌트 없는 조건인 `qwen38_27b_t600_cachechk_t01`은 이 파일을 실제로 읽었고, `Gemma-4` `t600` 3건의 목록에도 노출됐다.
- **모델 교체 ↔ 캐시 고갈 인과 미검증**: `task-254.log:1552-1566`에서 `Gemma-4` 워밍업은 모델 교체 1회 후 예산이 `0 MB`가 아니라 `683.97 MB`였고 항목(`995.00 MB+`)이 커서 `SlidingRowsDropped`로 저장 실패했다. "반복 모델 교체가 캐시를 고갈시킨다"는 인과는 통제 검증되지 않았다.
- **`Gemma-4` 정상 캐시 표본 부족**: `n=1`(`58.678s`, `ok`)만 확인됐다. 기존 `0/5`(`timeout=180s`, `cache_hit=0.0`)를 모델 능력 부족으로 해석하면 안 된다.
- **`Qwen3.8-27B` 첫 로드 시 캐시 예산**: **확인 불가** (미측정).
- **단일 태스크 / 단일 환경**: 다른 태스크·다른 백엔드(`llama.cpp`, `vLLM` 등)·다른 에이전트 프레임워크로의 일반화는 미검증이다.
- **이전 수동 패치**: `runs.jsonl` 중 20개 행에는 원본 `summary.json`에 없던 `config.temperature=0.0`이 수동 추가되어 있다(기존 외부 감사 확인 사항).

## 7. 2차 실험: 힌트 분해 (2026-12-24~25)

§1~§6은 1차 실험의 내용이다. 2차 실험은 [계획서](experiments/plan_hint_ablation.md)를 본실험 전에 확정하고(`79eb253`) 진행했으며, 기록은 [runs_hint_ablation.jsonl](experiments/runs_hint_ablation.jsonl)에 있다.

**조건**: `Cascade-3`, Task B, `temperature=0.6`, `timeout_sec=180`, 조건당 20건(총 80건, 블록 무작위 순서). 샌드박스에서 프롬프트 파일을 제외했다. 무효 실행은 0건이다.

### 7.1 결과

| 조건 | 스키마 안내 | 재시도 규칙 | 전체 루프(주 지표) | 스키마 루프 | 다른 루프 | 완주 | 인자 오류 발생 | 첫 오류 뒤 수정 | 실행 시간 중앙값 |
| :--- | :---: | :---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A | - | - | 14/20 | 9 | 5 | 3/20 | 18/20 | 6/18 | 180.1초 |
| B | O | - | 16/20 | 11 | 5 | 5/20 | 18/20 | 12/18 | 180.1초 |
| C | - | O | 16/20 | 7 | 9 | 3/20 | 17/20 | 10/17 | 180.1초 |
| D | O | O | 11/20 | 5 | 7 | 9/20 | 13/20 | 6/13 | 180.1초 |

스키마 루프와 다른 루프는 한 실행에서 함께 나올 수 있어 합이 전체와 다를 수 있다. "첫 오류 뒤 수정"은 인자 오류 뒤 다음 같은 도구 호출에서 인자 오류가 나지 않은 비율이다.

| 주 비교 | 전체 루프 비율 차이 | 95% 신뢰구간 | Fisher p | Holm 보정 p |
| :--- | ---: | :---: | ---: | ---: |
| A − B | −10%p | −35 ~ +17%p | 0.716 | 1.000 |
| A − C | −10%p | −35 ~ +17%p | 0.716 | 1.000 |

(양수면 힌트 쪽의 루프가 더 적다는 뜻이다.)

### 7.2 해석

- **스키마 안내나 재시도 규칙 하나만으로 루프가 줄었다는 근거는 없다.** 두 조건 모두 힌트 없음보다 루프가 2건 많았다. 신뢰구간이 넓어 약 17%p 이하의 감소 효과까지 배제하지는 못한다.
- **두 문장을 함께 넣은 D도 20건 중 11건이 루프에 빠졌다.** 완주는 9/20으로 가장 많았지만 A와의 차이는 사전에 정한 주 비교가 아니며, 보정 없는 참고 검정에서도 뚜렷하지 않다(완주 p=0.082, 전체 루프 p=0.515).
- **1차에서 본 "힌트 후 루프 0건"은 2차 조건에서 재현되지 않았다.** 1차와는 temperature(0.0 → 0.6)와 샌드박스의 힌트 파일 노출 여부가 함께 달라서, 어느 것 때문인지 또는 1차의 작은 표본에서 나온 우연인지는 구분할 수 없다.
- C는 스키마 루프가 A보다 2건 적고 다른 루프가 4건 많았다. 인자 오류 뒤 다른 도구로 옮겨 가 반복하는 실행이 있었지만, 이 차이는 검정하지 않았다.

### 7.3 확인한 것

- 80건의 `run.log`·이벤트 로그 해시, 요약 기록, 조건별 프롬프트 해시, 실행 순서가 기록·계획과 일치했다. 루프 판정은 실행 스크립트와 분석 스크립트가 80건 모두 일치했다.
- 서버 로그의 temperature는 모두 `0.60`이었고 `cache_hit`은 0.889~0.994였다. 프롬프트 파일은 이벤트 로그에 나오지 않았다.
- **조건 B의 3건(`hd_003`, `hd_012`, `hd_049`)은 수정 금지인 `test_scheduler.py`를 바꿨다.** 80건 모두 원본 테스트로 다시 검증했고 완주 판정은 바뀌지 않았다.
- 실행 전후 스냅샷에서 스왑은 0.38MB로 일정했고, 여유 메모리는 26~30%, 서버 보고 메모리는 17.7~19.2GB였다. 발열·성능 경고는 없었다. 서버 프로세스 RSS는 스냅샷 스크립트가 프로세스를 찾지 못해 2차 전체에서 누락됐다(이후 수정). 실행 중 최고치는 측정하지 않았다.

### 7.4 한계

- 한 모델, 한 과제, 한 환경, temperature 0.6의 결과다.
- 조건당 20건으로는 작은 차이를 가려내기 어렵다.
- 프롬프트 길이의 영향은 분리하지 않았다.
