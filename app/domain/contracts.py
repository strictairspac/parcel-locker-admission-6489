PROFILE = {
    'title': '驿口投袋·寄件柜健康转介',
    'summary': '驿口把封装后未称重超限的寄件袋分流到自助柜和附近人工交接台。4 名站务根据柜门反馈冻结故障柜，收件员会收到真实可投格口或附步行距离的替代去向。',
    'direction': '感知柜机健康和回查票据的在线可用性召回',
    'object': '封签寄件袋、可用柜格与关门复核回执',
    'outcome': '含柜格姿态、凭证留存时限或跨站步行路径的投递转介单',
    'workflow': [
        '08:25 核对新桥站柜组遥测时间和封签袋尺寸。',
        '08:30 推荐能按袋的可翻转姿态入格且仍空闲的格口。',
        '08:32 两次关门异常令柜组暂停受理，查找环站值班台。',
        '08:45 站务到点只开检修试格，回收带柜门版号的试投回执。',
        '08:50 两次试投均通过才恢复正常接单，过期探测不能误开柜组。',
        '08:55 收件员扫描已受理投袋单，空格立即变为在柜占用。',
    ],
}

POLICY = {'normal_failures': 2, 'probe_successes': 2, 'cooldown_minutes': 10, 'probe_minutes': 6,
          'telemetry_minutes': 20, 'hold_minutes': 8, 'gap_mm': 5, 'max_walk_m': 1000}
OTHER_POLICY = dict(POLICY, normal_failures=3, gap_mm=8)

RECORDS = [
    {'id': 'BANK-BRIDGE', 'kind': 'bank', 'station': 'bridge', 'title': '新桥站柜组', 'state': 'normal',
     'last_tick': 506, 'faults': 1, 'successes': 0, 'revision': 7, 'retry_after': 0, 'probe': None, 'gate_revision': 1},
    {'id': 'BANK-GROVE', 'kind': 'bank', 'station': 'grove', 'title': '梧桐辅站柜组', 'state': 'normal',
     'last_tick': 507, 'faults': 0, 'successes': 0, 'revision': 2, 'retry_after': 0, 'probe': None, 'gate_revision': 1},
    {'id': 'BR-A02', 'kind': 'slot', 'title': '新桥格 02', 'tags': ['bridge', 'new'], 'station': 'bridge',
     'bank': 'BANK-BRIDGE', 'dimensions': [400, 300, 180], 'max_g': 8500,
     'position': 2, 'occupied': False, 'slot_revision': 3},
    {'id': 'BR-A11', 'kind': 'slot', 'title': '新桥格 11', 'tags': ['bridge', 'new'], 'station': 'bridge',
     'bank': 'BANK-BRIDGE', 'dimensions': [550, 400, 290], 'max_g': 16000,
     'position': 11, 'occupied': False, 'slot_revision': 5},
    {'id': 'GR-B02', 'kind': 'slot', 'title': '梧桐辅站格 02', 'tags': ['grove'], 'station': 'grove',
     'bank': 'BANK-GROVE', 'dimensions': [550, 420, 280], 'max_g': 18000,
     'position': 2, 'occupied': False, 'slot_revision': 1},
    {'id': 'DESK-LOOP', 'kind': 'desk', 'title': '环站值班台', 'station': 'loop',
     'accept_from': 495, 'accept_until': 630, 'dimensions': [760, 560, 380], 'max_g': 24000, 'staffed': True},
    {'id': 'WALK-BL', 'kind': 'path', 'endpoints': ['bridge', 'loop'], 'distance': 160, 'open': True},
    {'id': 'WALK-BG', 'kind': 'path', 'endpoints': ['bridge', 'grove'], 'distance': 330, 'open': True},
    {'id': 'WALK-LG', 'kind': 'path', 'endpoints': ['loop', 'grove'], 'distance': 120, 'open': True},
]

BASE_QUERY = {'text': 'bridge', 'station': 'bridge', 'minute': 510, 'dimensions': [310, 230, 140],
              'mass_g': 7200, 'upright': True, 'allow_walk': True}
DEMOS = [(BASE_QUERY, 'BR-A02'),
         ({**BASE_QUERY, 'dimensions': [505, 280, 250], 'mass_g': 10000}, 'BR-A11'),
         ({**BASE_QUERY, 'dimensions': [650, 480, 350], 'mass_g': 20000}, 'DESK-LOOP'),
         ({**BASE_QUERY, 'minute': 640}, None)]
COMMANDS = {
    'observe_bank': '确认柜机心跳或关门异常，达到连续异常数后停止新投袋。',
    'open_probe': '按冷却时间打开仅供站务使用的试投凭证。',
    'observe_probe': '回录一次实际试投票，通过连续试投后恢复服务。',
    'hold_slot': '按推荐的柜格和柜机修订短时锁定投袋位置。',
    'complete_admission': '凭接收扫描结清投袋单，登记已占用格口。',
}
VIEWER_COMMANDS = {'hold_slot'}
PUBLISHER_COMMANDS = {'observe_bank', 'open_probe', 'observe_probe'}
