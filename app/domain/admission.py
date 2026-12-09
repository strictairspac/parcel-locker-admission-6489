from dataclasses import dataclass
from heapq import heappop, heappush
from itertools import permutations
import re


ID = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9._:-]{0,79}\Z')
MAX_MINUTE = 10_000_000


def key(value, label):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError(f'{label}编号格式无效')
    return value


def integer(value, label, first, last):
    if type(value) is not int or not first <= value <= last:
        raise ValueError(f'{label}应在 {first} 至 {last} 之间')
    return value


def flag(value, label):
    if type(value) is not bool:
        raise ValueError(f'{label}应为布尔值')
    return value


@dataclass(frozen=True)
class Bag:
    station: str
    minute: int
    dimensions: tuple
    mass: int
    upright: bool
    walk: bool

    @classmethod
    def parse(cls, query):
        dimensions = query.get('dimensions')
        if not isinstance(dimensions, list) or len(dimensions) != 3:
            raise ValueError('长宽高应是三个毫米整数，第三项为袋底到封口的高度')
        return cls(key(query.get('station'), '首选站'), integer(query.get('minute'), '受理分钟', 0, MAX_MINUTE),
                   tuple(integer(value, '封签袋尺寸', 30, 1500) for value in dimensions),
                   integer(query.get('mass_g'), '克重', 10, 100_000), flag(query.get('upright'), '封口朝上'),
                   flag(query.get('allow_walk'), '允许转介'))


def open_paths(records, origin, max_walk):
    edges = {}
    for row in records:
        if row.get('kind') != 'path' or not row['open']:
            continue
        a, b = row['endpoints']
        edges.setdefault(a, []).append((b, row['distance']))
        edges.setdefault(b, []).append((a, row['distance']))
    queue = [(0, (origin,), origin)]
    final = {}
    while queue:
        distance, path, node = heappop(queue)
        if node in final:
            continue
        final[node] = (distance, path)
        for target, step in edges.get(node, []):
            if target not in final and distance + step <= max_walk:
                heappush(queue, (distance + step, (*path, target), target))
    return final


def fit(row, bag, gap):
    if bag.mass > row['max_g']:
        return None
    dims = bag.dimensions
    orders = [(0, 1, 2), (1, 0, 2)] if bag.upright else sorted(set(permutations((0, 1, 2))))
    for order in orders:
        rotation = [dims[axis] for axis in order]
        margins = [target - value - gap for target, value in zip(row['dimensions'], rotation)]
        if min(margins) >= 0:
            return {'axes': rotation, 'margin_mm': margins}
    return None


def bank_unavailable(bank, minute, freshness):
    if bank is None:
        return '柜组读数缺失'
    if bank['state'] != 'normal':
        return '柜组暂停自助'
    if not 0 <= minute - bank['last_tick'] <= freshness:
        return '柜机读数过期'
    return None


def validate_policy(policy):
    ranges = {'normal_failures': (1, 8), 'probe_successes': (1, 5), 'cooldown_minutes': (1, 120),
              'probe_minutes': (1, 60), 'telemetry_minutes': (1, 120), 'hold_minutes': (1, 45),
              'gap_mm': (0, 30), 'max_walk_m': (0, 2000)}
    for name, (first, last) in ranges.items():
        integer(policy.get(name), name, first, last)
