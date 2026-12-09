from hashlib import sha256

from .admission import MAX_MINUTE, bank_unavailable, flag, integer, key, validate_policy
from .engine import evaluate, held_during


def find(records, code, kind):
    row = next((row for row in records if row.get('kind') == kind and row['id'] == code), None)
    if row is None:
        raise ValueError(f'无登记记录：{code}')
    return row


def blocked(bank, minute, policy):
    return dict(bank, state='blocked', successes=0, retry_after=minute + policy['cooldown_minutes'], probe=None,
                gate_revision=bank['gate_revision'] + 1)


def issue_probe(bank, payload, minute, policy):
    if bank['state'] not in {'blocked', 'probing'} or minute < bank['retry_after']:
        raise ValueError('当前柜组没有到试投时间')
    active = bank['probe']
    if active and minute < active['until']:
        raise ValueError('当前有未结束的试投凭证')
    ticket = key(payload.get('ticket'), '试投凭证')
    return dict(bank, state='probing', probe={'ticket': ticket, 'until': minute + policy['probe_minutes']},
                successes=0 if active else bank['successes'])


def observe_probe(bank, payload, minute, policy):
    active = bank['probe']
    if bank['state'] != 'probing' or not active or payload.get('ticket') != active['ticket'] or minute >= active['until']:
        raise ValueError('试投凭证已失效或属于另一轮')
    ok = flag(payload.get('closed_ok'), '试投关门结果')
    if not ok:
        return blocked(bank, minute, policy)
    successes = bank['successes'] + 1
    recovered = successes >= policy['probe_successes']
    return dict(bank, state='normal' if recovered else 'probing', successes=successes, probe=None,
                faults=0 if recovered else bank['faults'], retry_after=0 if recovered else minute)


def monitor(command, payload, records, policy, context):
    if context['role'] != 'publisher':
        raise ValueError('柜机健康更新限站务复核员')
    bank = find(records, key(payload.get('bank'), '柜组'), 'bank')
    minute = integer(payload.get('minute'), '柜机观测分钟', 0, MAX_MINUTE)
    revision = integer(payload.get('bank_revision'), '柜机修订', 1, 100_000_000)
    if revision != bank['revision'] or minute <= bank['last_tick']:
        raise ValueError('柜机遥测过期或修订已经变化')
    changes = []
    if command == 'open_probe':
        proposed = issue_probe(bank, payload, minute, policy)
        receipt = 'probe-' + sha256(f"{bank['id']}:{proposed['probe']['ticket']}".encode()).hexdigest()
        if any(row['id'] == receipt for row in records):
            raise ValueError('试投凭证编号已经使用')
        changes.append({'id': receipt, 'kind': 'probe_receipt', 'bank': bank['id'], 'issued': minute,
                        'ticket': proposed['probe']['ticket'], 'issuer': context['actor']})
    elif command == 'observe_probe':
        proposed = observe_probe(bank, payload, minute, policy)
    else:
        if bank['state'] != 'normal':
            raise ValueError('暂停中的柜组需使用试投凭证恢复')
        good = flag(payload.get('closed_ok'), '关门反馈')
        faults = 0 if good else bank['faults'] + 1
        proposed = dict(bank, faults=faults)
        if faults >= policy['normal_failures']:
            proposed = blocked(proposed, minute, policy)
    proposed.update(revision=revision + 1, last_tick=minute)
    return {'changes': [proposed, *changes], 'response': {field: proposed[field] for field in
            ('id', 'state', 'faults', 'successes', 'revision', 'retry_after', 'probe')}}


def hold(payload, records, policy, context):
    claim = key(payload.get('claim'), '投袋单')
    if any(row['id'] == claim for row in records):
        raise ValueError('投袋单号已使用')
    query = payload.get('query')
    if not isinstance(query, dict):
        raise ValueError('锁格需要原始投递查询')
    slot = key(payload.get('slot'), '格口')
    choices = evaluate(query, records, policy, context)['items']
    choice = next((row for row in choices if row['id'] == slot and row['mode'] == 'slot'), None)
    if choice is None:
        raise ValueError('格口已不可入柜，请重新查找')
    for version in ('bank_revision', 'slot_revision'):
        requested = integer(payload.get(version), version, 1, 100_000_000)
        if requested != choice[version]:
            raise ValueError('柜机或格口已经改版')
    minute = query['minute']
    expires = minute + policy['hold_minutes']
    if (slot, choice['gate_revision']) in held_during(records, minute, expires):
        raise ValueError('格口存在相交的投袋保留时间')
    reservation = {'id': claim, 'kind': 'reservation', 'slot': slot, 'owner': context['actor'],
                   'opened': minute, 'expires': expires, 'state': 'held',
                   'bank_revision': choice['bank_revision'], 'slot_revision': choice['slot_revision'],
                   'gate_revision': choice['gate_revision']}
    return {'changes': [reservation], 'response': {'claim': claim, 'slot': slot, 'expires': reservation['expires']}}


def complete(payload, records, policy, context):
    claim = find(records, key(payload.get('claim'), '投袋单'), 'reservation')
    minute = integer(payload.get('minute'), '扫描分钟', 0, MAX_MINUTE)
    scan = key(payload.get('scan'), '收件扫描')
    if claim['state'] != 'held' or not claim['opened'] <= minute < claim['expires']:
        raise ValueError('投袋凭证过期或已使用')
    if any(row.get('scan') == scan for row in records):
        raise ValueError('收件扫描已使用')
    slot = find(records, claim['slot'], 'slot')
    bank = find(records, slot['bank'], 'bank')
    if slot['occupied'] or slot['slot_revision'] != claim['slot_revision']:
        raise ValueError('格口状态已变')
    if bank_unavailable(bank, minute, policy['telemetry_minutes']) or claim['gate_revision'] != bank['gate_revision']:
        raise ValueError('当前柜组暂停入柜')
    accepted = dict(claim, state='accepted', scan=scan, accepted_by=context['actor'], accepted_minute=minute)
    occupied = dict(slot, occupied=True, slot_revision=slot['slot_revision'] + 1)
    return {'changes': [accepted, occupied], 'response': {'claim': claim['id'], 'slot': slot['id'], 'scan': scan}}


def apply(command, payload, records, policy, context):
    validate_policy(policy)
    if command in {'observe_bank', 'open_probe', 'observe_probe'}:
        return monitor(command, payload, records, policy, context)
    if command == 'hold_slot':
        return hold(payload, records, policy, context)
    if command == 'complete_admission':
        return complete(payload, records, policy, context)
    raise ValueError('未知寄件柜操作')
