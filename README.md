# local-agent-stability

맥에서 로컬 모델로 코딩 에이전트를 돌리다 보면, 같은 도구 호출을 계속 반복하다가 끝나버릴 때가 있다. 이 저장소는 그 현상을 재현하고 원인을 나눠 본 실험 기록이다. 에이전트는 OpenCode v2.6.6, 추론 서버는 mlx-serve를 썼고 Apple M6 (32GB) 한 대에서 측정했다.

지금 올라와 있는 것은 1차 실험 결과다. 연구는 아직 진행 중이고, 실험이 더해지면 내용이 바뀔 수 있다.

## 결과

작은 파이썬 버그 수정 과제(Task B)를 풀게 하고, 제한 시간 안에 테스트를 모두 통과하면 완주로 셌다. 아래는 모두 temperature 0.0에서 잰 값이다.

| 모델 | 조건 | 제한 시간 | 완주 | 반복 루프 | 캐시 |
| :--- | :--- | ---: | ---: | ---: | :--- |
| Cascade-3 30B-A3B | 기본 프롬프트 | 180초 | 2/5 | 3/5 | 정상 |
| Cascade-3 30B-A3B | 힌트 추가 | 180초 | 5/5 | 0/5 | 정상 |
| Gemma-4 26B-A4B | 기본 프롬프트 | 180초 | 0/5 | 0/5 | 동작 안 함 |
| Gemma-4 26B-A4B | 기본 프롬프트 | 600초 | 2/2 | 0/2 | 동작 안 함 |
| Gemma-4 26B-A4B | 기본 프롬프트 | 600초 | 1/1 | 0/1 | 정상 |
| Qwen3.8-27B | 기본 프롬프트 | 180초 | 0/5 | 0/5 | 동작 안 함 |
| Qwen3.8-27B | 기본 프롬프트 | 600초 | 3/3 | 0/3 | 동작 안 함 |

Cascade-3가 실패한 세 번은 모두 `edit` 도구의 인자 이름을 틀린 경우였다. `path`를 써야 하는데 `file_path`나 `filePath`를 보냈고, 오류 메시지를 받고도 29~60번 연달아 같은 실수를 했다. 프롬프트에 올바른 인자 이름과 "같은 인자로 재시도하지 말라"는 문장을 넣은 뒤로는 이 루프가 나오지 않았다.

Gemma-4와 Qwen3.8은 180초 안에 한 번도 끝내지 못했지만 루프에 빠진 것은 아니었다. 프롬프트 캐시가 저장되지 않아 매 턴 입력을 처음부터 다시 처리했고, 시간을 600초로 늘리자 모두 완주했다. 그래서 위 표를 모델 순위로 읽으면 안 된다.

46개 실행의 개별 수치와 분류 기준은 [REPORT.md](REPORT.md)에 있다.

## 측정하면서 걸린 것들

- 타임아웃으로 OpenCode CLI를 종료해도 백그라운드 서비스가 요청을 계속 보냈다. 다음 실행의 생성 속도가 절반 안팎으로 떨어졌고, 이렇게 오염된 8건은 비교에서 뺐다. 지금은 `--standalone`으로 띄우고 프로세스 그룹째 종료한다.
- mlx-serve의 캐시 예산은 실행 시점에 따라 달랐다. 예산이 0MB일 때는 Cascade-3도 49~65초 걸리던 작업에 165초 넘게 썼다. `cache_hit`을 같이 보지 않으면 모델이 느린 것으로 착각하기 쉽다.
- 타임아웃 판정이 루프 판정보다 우선이라, 루프에 빠진 실행도 `status`에는 `aborted`로 남는다. 루프는 `max_identical_tool_repeat`와 `max_cycle_repeat`로 확인해야 한다.

## 실행 방법

macOS, Python 3, OpenCode, mlx-serve가 필요하다. 추가로 설치할 파이썬 패키지는 없다.

먼저 mlx-serve를 11234 포트에 띄운다. 실험에 쓴 전체 옵션은 [SPEC.md](SPEC.md)에 적어 두었다.

그다음 `~/.config/opencode/opencode.jsonc`의 `mlx-serve` 제공자에 모델을 등록한다. 세 모델 모두 같은 값을 썼다.

```jsonc
"dsif2012/Nemotron-Labs-Cascade-3-30B-A3B-MLX-4bit": {
  "limit": { "context": 65536, "output": 8192 },
  "body": {
    "temperature": 0.0,
    "top_p": 0.95,
    "top_k": 20,
    "repetition_penalty": 1.05
  }
}
```

temperature는 `configs/`가 아니라 이 파일에서 정해진다. 설정 파일 이름에 `temp0`이 있어도 여기 값이 다르면 그 값으로 실행된다.

설정이 맞는지 먼저 확인하고 실행한다.

```bash
python3 scripts/run_experiment.py --config configs/task_b_cascade3_hint.json --exp-id my_run_01 --dry-run
python3 scripts/run_experiment.py --config configs/task_b_cascade3_hint.json --exp-id my_run_01
```

과제는 `sandbox/<exp-id>/`에 복사되어 실행되고, 로그와 요약은 `logs/<exp-id>/`에 남는다. 같은 `exp-id`는 다시 쓸 수 없다. 에이전트는 `--auto`로 실행되어 도구 호출마다 승인을 묻지 않으니 참고하자.

## 폴더 구성

| 경로 | 내용 |
| :--- | :--- |
| `tasks/` | 버그가 들어 있는 과제 원본과 프롬프트 |
| `configs/` | 모델, 제한 시간, 프롬프트 조합 |
| `scripts/` | 실행 스크립트와 메모리 기록 스크립트 |
| `experiments/runs.jsonl` | 실행 42건의 요약 기록 |
| `SPEC.md` | 실험 조건과 판정 기준 |
| `REPORT.md` | 전체 결과와 한계 |

원본 로그는 저장소에 올리지 않았다. `runs.jsonl`에는 비교에서 뺀 실행도 별도 표시 없이 들어 있으니, 직접 집계할 때는 `REPORT.md`의 분류표를 먼저 확인하는 게 좋다.

`runs.jsonl`에 적힌 커밋 해시는 공개 전의 값이다. 지금 해시와의 대응은 [experiments/commit_map.md](experiments/commit_map.md)에 정리했다.

## 한계

과제 하나를 장비 한 대에서 조건당 1~5번 돌린 결과다. 힌트를 넣고 완주가 2/5에서 5/5로 늘었지만 표본이 작아 통계적으로 뚜렷한 차이는 아니다(Fisher 양측 p≈0.17). 힌트의 두 문장 중 어느 쪽이 효과가 있었는지도 따로 확인하지 않았다. 다른 과제나 서버에서도 같은 결과가 나올지는 아직 모른다.

## 라이선스

[MIT](LICENSE)
