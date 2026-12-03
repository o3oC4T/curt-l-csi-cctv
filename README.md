# Wi-Fi CSI와 CCTV 정보를 이용한 실내 환경 변화 탐지 및 Jev 기반 대응 조치 선택

2026학년도 CURT-L 연구에서 ESP32-C3 두 대와 외장 USB 카메라로 같은 사건을 동시에 기록했다. 한 공간에서 2026년 12월 4일에 측정했고, Wi-Fi 송신기와 수신기 사이의 거리는 2 m였다. [연구보고서 PDF](documents/CURT-L_연구보고서.pdf)

## 측정과 결과

| 측정 | 구성 | 결과 |
| --- | --- | --- |
| 예비 실험 | 정상·왕복 보행·의자 이동 각 2회, 정상 연속 기록 20분 | 6회와 연속 기록을 기준 설정 및 별도 평가에 사용 |
| 본 실험 | 정상·보행 후 복귀·의자 배치 변경·조명 변경·카메라 가림 각 5회, 정상 연속 기록 30분 | 반복 회차를 분리한 5조건 평가에서 영상 25/25, CSI 20/25, 결합 24/25 |
| 대응 조치 | 같은 본 실험 25건에서 고정 규칙과 TypeSafe Jev의 선택을 비교 | 22/25건에서 일치 |
| 후속 실험 | 의자를 1 m 옮긴 조건과 소등 조건 각 5회. 회차마다 빈 방과 왕복 보행을 각각 15초 평가 | 무조치·고정 규칙·Jev 모두 의자 이동에서 10/10구간 정답. 소등에서는 빈 방 5/5, 보행 0/5 |

## 자료

- 회차별 사건 분류와 센서 특징은 [예측 결과](results/predictions.csv)와 [사건별 특징표](results/events.csv)에 있다.
- 판단 당시의 입력, Jev 응답, 고정 규칙과의 차이를 확인할 수 있다. [판단 입력](results/decision_inputs.json) · [Jev 응답](results/jev_responses.jsonl) · [조치 비교표](results/jev_comparison.csv)
- 수집 프로그램과 펌웨어, 후속 회차별 평가 결과를 함께 제공한다. [수집 코드](csi-lab) · [ESP32-C3 펌웨어](csi-lab/esp-csi/examples/get-started) · [후속 실험 기록](csi-lab/data/followup)
- 공개 데이터에는 채택 기록 43개의 CSI 패킷과 카메라 프레임 시각이 들어 있다. 파일을 저장소 최상위 폴더에 풀면 각 회차의 메타데이터와 연결된다. 송신 주소는 공통 대체값을 사용했다. 부팅 메시지는 제외했고 형식을 해석할 수 없는 CSI 행은 시각과 오류 표시만 남겼다. 원본 영상은 비공개로 보관한다. [CSI 데이터 릴리스](https://github.com/o3oC4T/curt-l-csi-cctv/releases/tag/data-2026-12-04)

## 결과 확인

저장소 최상위 폴더에서 아래 코드를 실행하면 저장된 예측으로 세 가지 센서 방식의 정답 수를 계산할 수 있다. Python 표준 라이브러리만 사용한다.

```python
import csv

with open("results/predictions.csv", encoding="utf-8-sig", newline="") as file:
    trials = list(csv.DictReader(file))

for method in ("영상", "CSI", "결합"):
    correct = sum(trial[method] == trial["condition"] for trial in trials)
    print(f"{method} {correct}/{len(trials)}")
```

원본 AVI에 접근할 수 있는 연구자는 회차별 폴더에 영상과 CSI를 함께 둔 뒤 `python results/analyze.py`로 특징을 다시 계산할 수 있다. 수집 환경은 Windows, Python 3.11, ESP-IDF v5.5.6이었다. 펌웨어에는 실험에 사용한 Espressif ESP-CSI 예제의 수정본과 원 라이선스를 포함했다. [Python 패키지 버전](csi-lab/requirements-lock.txt) · [ESP-CSI 기준 커밋](https://github.com/espressif/esp-csi/tree/8633d67152db2808f141cc1595970aa9cf406045) · [펌웨어 라이선스](csi-lab/esp-csi/LICENSE)
