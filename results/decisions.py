"""Prepare the matched offline comparison and optionally request genuine TypeSafe Jev decisions."""
import argparse
import csv
import datetime
import json
import os
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
API_URL = 'https://api.typesafe.ai/v1/systemone'
FIXED_ACTIONS = {
    '정상': '관찰 유지', '보행 후 복귀': '관찰 유지', '의자 배치 변경': '기준 재보정 검토',
    '조명 변경': '추가 관찰', '카메라 가림': '추가 관찰',
}
CRITERIA = {
    '관찰 유지': '정상 또는 일시 변화 후 복귀한 경우.',
    '추가 관찰': '센서 품질이 저하되거나 상태가 모호해 최대 30초 추가 관찰이 필요한 경우.',
    '기준 재보정 검토': '지속적인 배치 변화가 의심되어 새 배치에서 정상 구간을 확인하고 기준을 다시 잡을 필요가 있는 경우.',
    '재학습 검토': '재보정 이후 별도 인식 평가에서 성능 저하가 확인된 경우.',
}
WINDOW_FIELDS = {
    'rx_rate_hz': 'CSI 수신률(Hz)', 'rx_max_gap_ms': 'CSI 최대 공백(ms)',
    'malformed_csi': 'CSI 형식 오류(건)', 'frame_rate_hz': '영상 프레임률(Hz)',
    'frame_max_gap_ms': '영상 최대 공백(ms)', 'csi_reference_difference': 'CSI 기준 진폭 차이 중앙값',
    'csi_packet_step': 'CSI 연속 패킷 진폭 차이 중앙값', 'motion_p95': '영상 움직임 95백분위',
    'scene_reference_difference': '영상 기준 차이 중앙값', 'brightness_change': '영상 밝기 변화',
    'left_minus_right_change': '영상 왼쪽 변화량과 오른쪽 변화량의 차이',
}
EVENT_FIELDS = {
    'csi_action_p95': '조작 중 CSI 기준 차이 95백분위', 'csi_action_step95': '조작 중 CSI 연속 패킷 차이 95백분위',
    'csi_post': '퇴장 기한 후 CSI 기준 차이 중앙값', 'csi_post_step': '퇴장 기한 후 CSI 연속 패킷 차이 중앙값',
    'motion_p95': '조작 중 영상 움직임 95백분위', 'scene_post': '퇴장 기한 후 영상 기준 차이 중앙값',
    'brightness_delta': '퇴장 기한 후 영상 밝기 변화', 'left_right_delta': '퇴장 기한 후 영상 좌우 변화량 차이',
}


def load(name):
    with (ROOT / name).open(encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))


def indexed(rows):
    result = {int(row['event']): row for row in rows}
    if len(result) != len(rows) or set(result) != set(range(1, 26)):
        raise ValueError('Expected one record per accepted event from 1 through 25')
    return result


def fixed_action(state):
    return FIXED_ACTIONS[state['결합 센서 잠정 분류']]


def prepare_inputs():
    events = indexed(load('events.csv'))
    windows = indexed(load('decision_windows.csv'))
    predictions = indexed(load('predictions.csv'))
    threshold = load('normal_alarms.csv')[0]
    inputs = []
    for number, event in sorted(events.items()):
        window = windows[number]
        prediction = predictions[number]['결합']
        state = {
            '판단 시점(시작 후 초)': float(window['cutoff_s']),
            '결합 센서 잠정 분류': prediction,
            '구간 특징': {label: round(float(event[key]), 4) for key, label in EVENT_FIELDS.items()},
            '지금까지 연속 기준 초과(초)': float(window['recent_exceedance_s']),
            '기준 초과 판정': {
                '측정': '최근 10초의 기준 차이 중앙값을 0.5초마다 계산. 어느 한 센서라도 해당 임계값을 넘으면 초과.',
                'CSI 임계값': round(float(threshold['csi_threshold']), 4),
                '영상 임계값': round(float(threshold['video_threshold']), 4),
            },
            '이번 사건의 직전 정책 조치': '없음',
            '검토 가능한 추가 관찰 상한(초)': 30,
            '재보정 후 별도 인식 평가': '자료 없음',
        }
        for duration in (10, 30):
            state[f'최근 {duration}초'] = {
                label: round(float(window[f'{key}_{duration}s']), 4) for key, label in WINDOW_FIELDS.items()
            }
        inputs.append({'event': number, 'state': state, 'fixed': fixed_action(state)})
    return inputs


def request_body(item, model):
    return {
        'model': model,
        'state': item['state'],
        'questions': {'action': {
            'type': 'choice',
            'instructions': '현재까지 관찰한 복구 전 센서 요약과 잠정 분류를 보고 다음 조치 하나를 선택하세요.',
            'criteria': CRITERIA,
        }},
    }


def paired_result(number, fixed_action, record):
    reply = record['response']
    answer = reply['answers']['action']
    usage = reply['usage']
    if answer['type'] != 'choice' or answer['choice'] not in CRITERIA or not 0 <= answer['confidence'] <= 1:
        raise ValueError(f'Unusable Jev answer in event {number}')
    return {
        'event': number, 'fixed': fixed_action, 'jev': answer['choice'],
        'agree': int(fixed_action == answer['choice']), 'confidence': answer['confidence'],
        'model': reply['model'], 'utc': record['utc'], 'elapsed_s': record['elapsed_s'],
        'input_tokens': usage['input_tokens'], 'output_tokens': usage['output_tokens'],
    }


def write_inputs(inputs):
    with tempfile.NamedTemporaryFile('w', dir=ROOT, encoding='utf-8', delete=False) as f:
        json.dump(inputs, f, ensure_ascii=False, indent=2, allow_nan=False)
    os.replace(f.name, ROOT / 'decision_inputs.json')


def run_jev(inputs, model):
    key = os.environ.get('TYPESAFE_API_KEY')
    if not key:
        sys.exit('TypeSafe Jev 호출에는 TYPESAFE_API_KEY 설정이 필요합니다.')
    # Keep the append-only log locked across the run to avoid duplicate paid requests.
    with (ROOT / 'jev_responses.jsonl').open('a+', encoding='utf-8') as log:
        log.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(log.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(log, fcntl.LOCK_EX | fcntl.LOCK_NB)
        stored = {}
        for line in log:
            record = json.loads(line)
            number = record['event']
            if number in stored or number not in range(1, 26):
                raise ValueError('Unexpected or repeated event in Jev log')
            stored[number] = record
        for item in inputs:
            number = item['event']
            if number in stored:
                if stored[number]['request'] != request_body(item, model):
                    raise ValueError(f'The existing Jev request differs for event {number}')
                paired_result(number, item['fixed'], stored[number])
        log.seek(0, os.SEEK_END)
        for item in inputs:
            number = item['event']
            if number in stored:
                continue
            body = request_body(item, model)
            request = urllib.request.Request(
                API_URL, json.dumps(body, ensure_ascii=False, allow_nan=False).encode('utf-8'),
                {'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'},
            )
            stamp = datetime.datetime.now(datetime.timezone.utc).isoformat()
            start = time.monotonic()
            with urllib.request.urlopen(request, timeout=45) as response:
                reply = json.load(response)
            record = {'event': number, 'request': body, 'response': reply,
                      'utc': stamp, 'elapsed_s': time.monotonic() - start}
            # Preserve actual responses, including any malformed response, before validating it.
            log.write(json.dumps(record, ensure_ascii=False) + '\n')
            log.flush()
            os.fsync(log.fileno())
            stored[number] = record
            paired_result(number, item['fixed'], record)
        results = [paired_result(i['event'], i['fixed'], stored[i['event']]) for i in inputs]
        with tempfile.NamedTemporaryFile('w', dir=ROOT, encoding='utf-8-sig', newline='', delete=False) as f:
            writer = csv.DictWriter(f, fieldnames=list(results[0]))
            writer.writeheader()
            writer.writerows(results)
        os.replace(f.name, ROOT / 'jev_comparison.csv')
        print(f"고정 규칙과 Jev의 조치 일치 {sum(r['agree'] for r in results)}/{len(results)}")


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--run-jev', action='store_true')
    parser.add_argument('--model', default='jev-latest')
    args = parser.parse_args()
    inputs = prepare_inputs()
    write_inputs(inputs)
    if args.run_jev:
        run_jev(inputs, args.model)
