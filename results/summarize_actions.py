"""Summarize the 25 recorded TypeSafe decisions without making API requests."""
import csv
import json
import os
import platform
import statistics
import tempfile
import timeit
from collections import Counter
from decimal import Decimal

from decisions import ROOT, CRITERIA, fixed_action, paired_result, request_body

UNIT_PRICE = Decimal('0.042')
PRICE_SOURCE = 'https://help.typesafe.ai/articles/5187202169-how-much-does-jev-cost'


def main():
    inputs = json.loads((ROOT / 'decision_inputs.json').read_text(encoding='utf-8'))
    with (ROOT / 'jev_responses.jsonl').open(encoding='utf-8') as log:
        records = [json.loads(line) for line in log]
    with (ROOT / 'events.csv').open(encoding='utf-8-sig') as f:
        conditions = {int(row['event']): row['condition'] for row in csv.DictReader(f)}
    with (ROOT / 'jev_comparison.csv').open(encoding='utf-8-sig') as f:
        saved = {int(row['event']): row for row in csv.DictReader(f)}
    states = {row['event']: row for row in inputs}
    completed = {row['event']: row for row in records}
    expected = set(range(1,26))
    if len(records) != 25 or len(inputs) != 25 or any(set(s) != expected for s in (conditions,saved,states,completed)):
        raise ValueError('Expected one input, sensor label and genuine Jev response per accepted event')
    pairs = []
    for number in sorted(expected):
        input_record = states[number]
        response_record = completed[number]
        action = fixed_action(input_record['state'])
        if response_record['request'] != request_body(input_record, 'jev-latest') or input_record['fixed'] != action:
            raise ValueError(f'Input differs for event {number}')
        pair = paired_result(number, action, response_record)
        if any(str(value) != saved[number][field] for field, value in pair.items()):
            raise ValueError(f'CSV differs from raw TypeSafe response in event {number}')
        pairs.append(pair)

    # Measure the local action lookup on the same saved states. Sensor processing and network are outside this timer.
    ordered_states = [states[number]['state'] for number in sorted(expected)]
    repetitions = 10000
    timer = timeit.Timer('for state in states: select_action(state)',
                         globals={'states': ordered_states, 'select_action': fixed_action})
    batches = timer.repeat(repeat=7, number=repetitions)
    fixed_us = statistics.median(batches) * 1e6 / (len(ordered_states) * repetitions)
    c_fixed = Counter(p['fixed'] for p in pairs)
    c_jev = Counter(p['jev'] for p in pairs)
    latencies = [p['elapsed_s'] for p in pairs]
    input_tokens = sum(p['input_tokens'] for p in pairs)
    input_cost = Decimal(input_tokens) * UNIT_PRICE / Decimal(1_000_000)
    summary = {
        'n': len(pairs),
        'agreements': sum(p['agree'] for p in pairs),
        'requested_model': 'jev-latest',
        'returned_model_counts': dict(Counter(p['model'] for p in pairs)),
        'fixed_counts': {a: c_fixed[a] for a in CRITERIA},
        'jev_counts': {a: c_jev[a] for a in CRITERIA},
        'disagreements': [
            {'event': p['event'], 'condition': conditions[p['event']], 'fixed': p['fixed'],
             'jev': p['jev'], 'jev_confidence': p['confidence']} for p in pairs if not p['agree']
        ],
        'median_jev_confidence': statistics.median(p['confidence'] for p in pairs),
        'median_api_roundtrip_s': statistics.median(latencies),
        'sum_api_roundtrip_s': sum(latencies),
        'fixed_timing': {'python': platform.python_version(), 'platform': platform.system(),
                         'states_per_pass': len(ordered_states), 'passes_per_batch': repetitions,
                         'batch_seconds': batches, 'median_batch_us_per_state': fixed_us},
        'input_tokens': input_tokens,
        'output_tokens': sum(p['output_tokens'] for p in pairs),
        'input_usd_per_million': str(UNIT_PRICE),
        'output_usd_per_million': '0',
        'estimated_api_usage_usd': str(input_cost),
        'price_source': PRICE_SOURCE,
    }
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=ROOT, delete=False) as f:
        json.dump(summary, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write('\n')
    os.replace(f.name, ROOT / 'jev_summary.json')
    print(f"{summary['agreements']}/{summary['n']} actions matched, estimated usage USD {input_cost}, "
          f"local lookup {fixed_us:.3f} microseconds per state")


if __name__ == '__main__':
    main()
