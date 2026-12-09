from collections import Counter
from math import prod

from .admission import Bag, bank_unavailable, fit, open_paths, validate_policy


def held_during(records, start, end):
    return {(row['slot'], row['gate_revision']) for row in records if row.get('kind') == 'reservation' and
            row['state'] == 'held' and row['opened'] < end and start < row['expires']}


def evaluate(query, records, policy, context):
    validate_policy(policy)
    bag = Bag.parse(query)
    distances = open_paths(records, bag.station, policy['max_walk_m'] if bag.walk else 0)
    banks = {row['id']: row for row in records if row.get('kind') == 'bank'}
    held = held_during(records, bag.minute, bag.minute + 1)
    items, excluded = [], Counter()
    for row in records:
        kind = row.get('kind')
        if kind not in {'slot', 'desk'} or row.get('station') not in distances:
            continue
        orientation = fit(row, bag, policy['gap_mm'])
        if orientation is None:
            excluded['无法按要求入柜或交台'] += 1
            continue
        distance, path = distances[row['station']]
        if kind == 'slot':
            bank = banks.get(row['bank'])
            reason = bank_unavailable(bank, bag.minute, policy['telemetry_minutes'])
            if reason:
                excluded[reason] += 1
                continue
            if row['occupied'] or (row['id'], bank['gate_revision']) in held:
                excluded['格口已占用'] += 1
                continue
            identity = {'bank_revision': bank['revision'], 'slot_revision': row['slot_revision'],
                        'gate_revision': bank['gate_revision'],
                        'position': row['position']}
        else:
            if not row['staffed'] or not row['accept_from'] <= bag.minute % 1440 < row['accept_until']:
                excluded['值班台已停止收件'] += 1
                continue
            identity = {'accept_until': row['accept_until']}
        result = {'id': row['id'], 'title': row['title'], 'mode': kind, 'station': row['station'],
                  'distance_m': distance, 'path': list(path), 'fit': orientation, **identity}
        items.append((distance, kind != 'slot', prod(row['dimensions']), row['id'], result))
    items.sort()
    return {'items': [item[-1] for item in items], 'excluded': dict(excluded), 'station': bag.station}
