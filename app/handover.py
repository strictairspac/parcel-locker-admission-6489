"""新桥站转介版本成效与交班对照。

业务约定（新桥站交班情景）：

* 甲版 ``A`` 与乙版 ``B`` 是两版转介；``found`` 登记“查到去向”的转介
  次数，即完成率分母；``received`` 登记确认收件次数，即分子。
* 完成率必须按整数分数比较（交叉相乘）。``round(1/2000, 6)`` 与
  ``round(1/2001, 6)`` 都会得到 ``0.0005``，百分比保留两位也都是
  ``0.05``，粗粒度展示会把实际上更低的乙版报成“持平”。
* 发布下一版转介即交班：``create_handover`` 在同一个写事务里读取两版
  同一刻的计数，冻结成新班“对照栏”。晚到回执只改最新成效，不改写
  交班快照；快照里的次数与完成率来自同一份统计。
* 回执按 ``(edition, referral_id, kind)`` 自然去重，重试不重复计件。
"""

from app.errors import BusinessError, Conflict, Missing
from app.jsoncodec import dump, integer, load, object_value, text

STATION_BRIDGE = "bridge"

EDITION_A = "A"
EDITION_B = "B"
EDITIONS = (EDITION_A, EDITION_B)
EDITION_TITLES = {EDITION_A: "甲版", EDITION_B: "乙版"}

KIND_FOUND = "found"
KIND_SELECTED = "selected"
KIND_RECEIVED = "received"
KIND_REJECTED = "rejected"
EVENT_KINDS = (KIND_FOUND, KIND_SELECTED, KIND_RECEIVED, KIND_REJECTED)
TERMINAL_KINDS = (KIND_RECEIVED, KIND_REJECTED)

DIRECTION_UP = "up"
DIRECTION_DOWN = "down"
DIRECTION_FLAT = "flat"

MAX_EVENTS = 20_000
MAX_MINUTE = 10_000_000

EDITION_ALIASES = {
    "a": EDITION_A, "甲": EDITION_A, "甲版": EDITION_A, "jia": EDITION_A,
    "version_a": EDITION_A, "edition_a": EDITION_A, "edition-a": EDITION_A,
    "v_a": EDITION_A, "a版": EDITION_A, "版a": EDITION_A,
    "1": EDITION_A,
    "b": EDITION_B, "乙": EDITION_B, "乙版": EDITION_B, "yi": EDITION_B,
    "version_b": EDITION_B, "edition_b": EDITION_B, "edition-b": EDITION_B,
    "v_b": EDITION_B, "b版": EDITION_B, "版b": EDITION_B,
    "2": EDITION_B,
}

KIND_ALIASES = {
    KIND_FOUND: KIND_FOUND,
    "destination": KIND_FOUND,
    "dest_found": KIND_FOUND,
    "found_destination": KIND_FOUND,
    "traced": KIND_FOUND,
    "routed": KIND_FOUND,
    "dispatched": KIND_FOUND,
    "查到去向": KIND_FOUND,
    "查到去向次数": KIND_FOUND,
    "找到去向": KIND_FOUND,
    "有去向": KIND_FOUND,
    "转介成功": KIND_FOUND,
    KIND_SELECTED: KIND_SELECTED,
    "slot_selected": KIND_SELECTED,
    "selected_slot": KIND_SELECTED,
    "hold": KIND_SELECTED,
    "held": KIND_SELECTED,
    "reserve": KIND_SELECTED,
    "已选格": KIND_SELECTED,
    "已选格口": KIND_SELECTED,
    "选格": KIND_SELECTED,
    "选择格口": KIND_SELECTED,
    "锁定格口": KIND_SELECTED,
    KIND_RECEIVED: KIND_RECEIVED,
    "receipt": KIND_RECEIVED,
    "received_receipt": KIND_RECEIVED,
    "confirmed": KIND_RECEIVED,
    "confirmed_receipt": KIND_RECEIVED,
    "completed": KIND_RECEIVED,
    "complete": KIND_RECEIVED,
    "accepted": KIND_RECEIVED,
    "delivered": KIND_RECEIVED,
    "收件": KIND_RECEIVED,
    "确认收件": KIND_RECEIVED,
    "已收件": KIND_RECEIVED,
    "收到": KIND_RECEIVED,
    "已收到": KIND_RECEIVED,
    "完成收件": KIND_RECEIVED,
    "收件成功": KIND_RECEIVED,
    KIND_REJECTED: KIND_REJECTED,
    "reject": KIND_REJECTED,
    "rejected_receipt": KIND_REJECTED,
    "refused": KIND_REJECTED,
    "denied": KIND_REJECTED,
    "拒收": KIND_REJECTED,
    "拒绝收件": KIND_REJECTED,
    "拒收回执": KIND_REJECTED,
    "未收件": KIND_REJECTED,
}

REFERRAL_FIELDS = ("referral_id", "bag_id", "claim", "referral", "order_id", "ticket")
OUTCOME_FIELDS = ("outcome", "event", "result", "kind", "status")


# ---------------------------------------------------------------------------
# 精确完成率：任何展示舍入都不能参与胜负判断
# ---------------------------------------------------------------------------

def compare_fractions(numerator, denominator, other_numerator, other_denominator):
    """返回 sign(n/d - p/q)：1 表示前者高，-1 表示低，0 表示相等。"""
    if type(numerator) is not int or type(denominator) is not int:
        raise BusinessError("完成率分子分母必须是整数")
    if denominator <= 0 or other_denominator <= 0:
        raise BusinessError("完成率分母（查到去向次数）必须为正")
    left = numerator * other_denominator
    right = other_numerator * denominator
    if left > right:
        return 1
    if left < right:
        return -1
    return 0


def direction_for(sign):
    return {1: DIRECTION_UP, -1: DIRECTION_DOWN, 0: DIRECTION_FLAT}[sign]


def safe_compare(numerator, denominator, other_numerator, other_denominator):
    """分母缺失（尚无查到去向）时返回 None，而不是抛出或伪造成持平。"""
    if denominator <= 0 or other_denominator <= 0:
        return None
    return compare_fractions(numerator, denominator, other_numerator, other_denominator)


def rate_float(numerator, denominator, digits=9):
    if not denominator:
        return None
    return round(numerator / denominator, digits)


def percent_float(numerator, denominator, digits=6):
    if not denominator:
        return None
    return round(100.0 * numerator / denominator, digits)


def coarse_percent_text(numerator, denominator, digits=2):
    if not denominator:
        return None
    return f"{100.0 * numerator / denominator:.{digits}f}"


def normalize_edition(value):
    if isinstance(value, bool):
        raise BusinessError("转介版本编号无效")
    if isinstance(value, int):
        mapped = {1: EDITION_A, 2: EDITION_B}.get(value)
        if mapped is None:
            raise BusinessError(f"未知转介版本：{value}")
        return mapped
    if not isinstance(value, str):
        raise BusinessError("转介版本必须是甲版 A 或乙版 B")
    key = value.strip().lower()
    mapped = EDITION_ALIASES.get(key)
    if mapped is None:
        raise BusinessError(f"未知转介版本：{value!r}（只支持甲版 A 与乙版 B）")
    return mapped


def normalize_kind(value):
    if not isinstance(value, str):
        raise BusinessError("转介记录类型无效")
    key = value.strip().lower()
    kind = KIND_ALIASES.get(key) or KIND_ALIASES.get(value.strip())
    if kind is None:
        raise BusinessError(f"未知转介记录类型：{value!r}")
    return kind


def _optional_text(raw, names, label, maximum):
    for name in names:
        if name in raw and raw[name] is not None:
            return text(raw[name], label, maximum)
    return None


def parse_event(raw, index=0):
    if not isinstance(raw, dict):
        raise BusinessError(f"第 {index + 1} 条转介记录必须是对象")
    edition = normalize_edition(raw.get("edition"))
    kind_value = next((raw[name] for name in OUTCOME_FIELDS if name in raw), None)
    kind = normalize_kind(kind_value)
    referral = _optional_text(raw, REFERRAL_FIELDS, "转介单编号", 120)
    if referral is None:
        raise BusinessError(f"第 {index + 1} 条记录缺少转介单编号（referral_id）")
    minute = raw.get("minute")
    if minute is not None:
        minute = integer(minute, "记录分钟", 0, MAX_MINUTE)
    bag_id = _optional_text(raw, ("bag_id", "bag", "bag_code"), "寄袋编号", 120)
    slot_id = _optional_text(raw, ("slot_id", "slot", "grid", "cell"), "格口编号", 80)
    retry_key = _optional_text(raw, ("retry_key", "receipt_key", "idempotency_key", "key"),
                               "回执重试键", 96)
    detail = raw.get("detail")
    if detail is not None and not isinstance(detail, dict):
        raise BusinessError("转介记录 detail 必须是对象")
    return {
        "edition": edition, "referral_id": referral, "kind": kind,
        "bag_id": bag_id, "slot_id": slot_id, "minute": minute,
        "retry_key": retry_key, "detail": detail or {},
    }


# ---------------------------------------------------------------------------
# 计数与对照视图
# ---------------------------------------------------------------------------

def edition_stats(db, edition):
    edition = normalize_edition(edition)
    row = db.execute(
        "SELECT "
        "SUM(CASE WHEN kind='found' THEN 1 ELSE 0 END) AS found, "
        "SUM(CASE WHEN kind='received' THEN 1 ELSE 0 END) AS received, "
        "SUM(CASE WHEN kind='rejected' THEN 1 ELSE 0 END) AS rejected, "
        "SUM(CASE WHEN kind='selected' THEN 1 ELSE 0 END) AS selected "
        "FROM referral_events WHERE edition=?", (edition,),
    ).fetchone()
    found = int(row["found"] or 0)
    received = int(row["received"] or 0)
    rejected = int(row["rejected"] or 0)
    selected = int(row["selected"] or 0)
    pending = db.execute(
        "SELECT COUNT(*) FROM referral_events AS s "
        "WHERE s.edition=? AND s.kind='selected' "
        "AND NOT EXISTS (SELECT 1 FROM referral_events AS t "
        "WHERE t.edition=s.edition AND t.referral_id=s.referral_id "
        "AND t.kind IN ('received','rejected'))",
        (edition,),
    ).fetchone()[0]
    return {
        "edition": edition,
        "label": EDITION_TITLES[edition],
        "found": found,
        "received": received,
        "rejected": rejected,
        "selected": selected,
        "pending": int(pending),
    }


def metric_view(stats):
    found = stats["found"]
    received = stats["received"]
    return {
        **stats,
        "numerator": received,
        "denominator": found,
        "completion_rate": rate_float(received, found),
        "rate": rate_float(received, found),
        "completion_rate_percent": percent_float(received, found),
        "rate_percent": percent_float(received, found),
        "fraction": f"{received}/{found}" if found else None,
        "rounded_rate_6dp": rate_float(received, found, 6),
        "rounded_percent_2dp": coarse_percent_text(received, found, 2),
    }


def _staff_for_sign(sign, tie_edition=EDITION_B):
    if sign is None:
        return DIRECTION_FLAT, normalize_edition(tie_edition)
    if sign > 0:
        return DIRECTION_UP, EDITION_B
    if sign < 0:
        return DIRECTION_DOWN, EDITION_A
    return DIRECTION_FLAT, normalize_edition(tie_edition)


def staffing_options(a_stats, b_stats, current):
    """交班配人决策：立即交班与等一分钟回执两种选择的精确结论。"""
    options = {
        "rule": "交班时完成率（整数分数精确比较）高的一版配人",
        "handover_window_minutes": 2,
        "pending_receipt_wait_minutes": 1,
        "handover_now": {
            "direction_b_vs_a": current["direction"],
            "staff_edition": current["staff_edition"],
            "staff_label": EDITION_TITLES[current["staff_edition"]],
        },
    }
    pending = int(b_stats.get("pending", 0))
    if pending > 0 and a_stats["found"] > 0 and b_stats["found"] > 0:
        sign_received = compare_fractions(
            b_stats["received"] + pending, b_stats["found"],
            a_stats["received"], a_stats["found"])
        direction_received, staff_received = _staff_for_sign(sign_received)
        sign_rejected = compare_fractions(
            b_stats["received"], b_stats["found"],
            a_stats["received"], a_stats["found"])
        direction_rejected, staff_rejected = _staff_for_sign(sign_rejected)
        options["pending_bag_count"] = pending
        options["wait_for_receipt"] = {
            "wait_minutes": 1,
            "if_received": {"direction_b_vs_a": direction_received,
                            "staff_edition": staff_received,
                            "staff_label": EDITION_TITLES[staff_received]},
            "if_rejected": {"direction_b_vs_a": direction_rejected,
                            "staff_edition": staff_rejected,
                            "staff_label": EDITION_TITLES[staff_rejected]},
        }
    return options


def build_comparison(a_stats, b_stats, tie_edition=EDITION_B):
    """同一刻两版统计 → 精确对照结论与配人建议。"""
    a = metric_view(a_stats)
    b = metric_view(b_stats)
    sign = safe_compare(b["numerator"], b["denominator"],
                        a["numerator"], a["denominator"])
    direction, staff = _staff_for_sign(sign, tie_edition)
    if sign is None:
        verdict, reason = "equal", "denominator_missing"
    elif sign > 0:
        verdict, reason = "b_higher", "exact_completion_rate_higher"
    elif sign < 0:
        verdict, reason = "a_higher", "exact_completion_rate_higher"
    else:
        verdict, reason = "equal", "exact_completion_rate_tie"
    coarse = {
        "rate_round_digits": 6,
        "a_rate_rounded_6": a["rounded_rate_6dp"],
        "b_rate_rounded_6": b["rounded_rate_6dp"],
        "rate_tie_after_rounding": a["rounded_rate_6dp"] == b["rounded_rate_6dp"],
        "percent_round_digits": 2,
        "a_percent_rounded_2": a["rounded_percent_2dp"],
        "b_percent_rounded_2": b["rounded_percent_2dp"],
        "percent_tie_after_rounding": a["rounded_percent_2dp"] == b["rounded_percent_2dp"],
    }
    comparison = {
        "basis": "integer_fraction_cross_multiplication",
        "comparable": sign is not None,
        "a": a,
        "b": b,
        "direction": direction,
        "verdict": verdict,
        "staff_edition": staff,
        "staff_label": EDITION_TITLES[staff],
        "staff_reason": reason,
        "cross_check": {
            "b_numerator_times_a_denominator": b["numerator"] * a["denominator"],
            "a_numerator_times_b_denominator": a["numerator"] * b["denominator"],
            "sign_b_minus_a": sign,
        },
        "coarse_rounding": coarse,
        "reported_tie_under_coarse_rounding": bool(
            sign is not None
            and (coarse["rate_tie_after_rounding"] or coarse["percent_tie_after_rounding"])),
        "staffing_window_minutes": 2,
        "pending_receipt_wait_minutes": 1,
    }
    comparison["staffing_options"] = staffing_options(a_stats, b_stats, comparison)
    return comparison


def stats_overview(db):
    return {edition: edition_stats(db, edition) for edition in EDITIONS}


def live_view(db):
    stats = stats_overview(db)
    return {
        "editions": {edition: metric_view(stats[edition]) for edition in EDITIONS},
        "stats": stats,
        "comparison": build_comparison(stats[EDITION_A], stats[EDITION_B]),
    }


# ---------------------------------------------------------------------------
# 事件登记（幂等台账）
# ---------------------------------------------------------------------------

def record_events(db, actor, events):
    """批量登记转介记录；重复自然键只计一次，冲突终态整批拒绝。"""
    if not isinstance(events, list) or not 1 <= len(events) <= MAX_EVENTS:
        raise BusinessError(f"一次登记需包含 1 至 {MAX_EVENTS} 条转介记录")
    parsed = [parse_event(raw, index) for index, raw in enumerate(events)]

    known = {}
    for row in db.execute("SELECT edition, referral_id, kind FROM referral_events"):
        known.setdefault((row["edition"], row["referral_id"]), set()).add(row["kind"])

    inserted = 0
    duplicates = []
    for event in parsed:
        key = (event["edition"], event["referral_id"])
        kinds = known.setdefault(key, set())
        kind = event["kind"]
        if kind in kinds:
            duplicates.append(event["referral_id"])
            continue
        if kind != KIND_FOUND and KIND_FOUND not in kinds:
            raise BusinessError(
                f"转介单 {event['referral_id']} 尚未登记查到去向，不能登记{_kind_label(kind)}")
        if kind in TERMINAL_KINDS:
            opposite = KIND_REJECTED if kind == KIND_RECEIVED else KIND_RECEIVED
            if opposite in kinds:
                raise Conflict(
                    f"转介单 {event['referral_id']} 已有相反回执，同一袋不能既收件又拒收")
        cursor = db.execute(
            "INSERT INTO referral_events(edition,referral_id,kind,bag_id,slot_id,"
            "minute,actor,retry_key,detail) VALUES (?,?,?,?,?,?,?,?,?)",
            (event["edition"], event["referral_id"], kind, event["bag_id"],
             event["slot_id"], event["minute"], str(actor)[:80], event["retry_key"],
             dump(event["detail"])),
        )
        if cursor.rowcount == 1:
            inserted += 1
        kinds.add(kind)
    return {
        "received_events": len(parsed),
        "inserted": inserted,
        "duplicates": len(duplicates),
        "duplicate_ids": list(dict.fromkeys(duplicates))[:50],
        "stats": stats_overview(db),
    }


def _kind_label(kind):
    return {KIND_SELECTED: "已选格", KIND_RECEIVED: "收件回执",
            KIND_REJECTED: "拒收回执"}.get(kind, kind)


def record_receipt(db, actor, payload):
    """登记一单收件/拒收回执；相同回执重试返回 recorded=False 且不重复计件。"""
    body = object_value(payload, "receipt")
    kind_value = next((body[name] for name in OUTCOME_FIELDS if name in body), None)
    kind = normalize_kind(kind_value)
    if kind not in TERMINAL_KINDS:
        raise BusinessError("回执结果必须是 received（收件）或 rejected（拒收）")
    referral = _optional_text(body, REFERRAL_FIELDS, "转介单编号", 120)
    if referral is None:
        raise BusinessError("回执缺少转介单编号（referral_id / bag_id / claim）")
    edition = normalize_edition(body.get("edition", EDITION_B))
    event = {
        "edition": edition,
        "referral_id": referral,
        "kind": kind,
        "minute": body.get("minute"),
        "bag_id": body.get("bag_id") if isinstance(body.get("bag_id"), str) else referral,
        "slot_id": body.get("slot_id") or body.get("slot"),
        "retry_key": body.get("idempotency_key") or body.get("receipt_key") or body.get("retry_key"),
        "detail": {key: value for key, value in body.items()
                   if key not in ("edition", *REFERRAL_FIELDS, *OUTCOME_FIELDS,
                                  "minute", "bag_id", "bag", "slot_id", "slot",
                                  "idempotency_key", "receipt_key", "retry_key")},
    }
    result = record_events(db, actor, [event])
    recorded = result["inserted"] == 1
    return {
        "edition": edition,
        "edition_label": EDITION_TITLES[edition],
        "referral_id": referral,
        "event": kind,
        "outcome": kind,
        "recorded": recorded,
        "duplicate": not recorded,
        "stats": result["stats"],
    }


# ---------------------------------------------------------------------------
# 交班对照栏（发布即交班，同一刻冻结）
# ---------------------------------------------------------------------------

def handover_dict(row):
    data = dict(row)
    snapshot = load(data["payload"])
    comparison = snapshot["comparison"]
    column = {
        "station": data["station"],
        "handover_no": data["handover_no"],
        "frozen_at": data["snapshot_at"],
        "watermark": data["watermark"],
        "a_found_at_handover": data["a_found"],
        "a_received_at_handover": data["a_received"],
        "a_receipts_at_handover": data["a_received"],
        "b_found_at_handover": data["b_found"],
        "b_received_at_handover": data["b_received"],
        "b_receipts_at_handover": data["b_received"],
        "b_received_count": data["b_received"],
        "a_pending_at_handover": data["a_pending"],
        "b_pending_at_handover": data["b_pending"],
        "direction_b_vs_a": data["direction"],
        "verdict": data["verdict"],
        "staff_edition": data["staff_edition"],
        "staff_label": EDITION_TITLES[data["staff_edition"]],
        "immutable": True,
    }
    return {
        "handover_no": data["handover_no"],
        "station": data["station"],
        "actor": data["actor"],
        "minute": data["minute"],
        "generation": data["generation"],
        "created": data["snapshot_at"],
        "watermark": data["watermark"],
        "note": data["note"],
        "direction": data["direction"],
        "verdict": data["verdict"],
        "staff_edition": data["staff_edition"],
        "staff_label": EDITION_TITLES[data["staff_edition"]],
        "comparison": comparison,
        "column": column,
    }


def create_handover(db, actor, payload=None):
    """冻结两版当前同一刻的次数与精确完成率，写入新班对照栏。"""
    body = object_value(payload or {}, "handover request")
    station = body.get("station", STATION_BRIDGE)
    if not isinstance(station, str) or not station.strip():
        raise BusinessError("交班站点 station 必须是非空字符串")
    station = station.strip()[:80]
    minute = body.get("minute")
    if minute is not None:
        minute = integer(minute, "交班分钟", 0, MAX_MINUTE)
    generation = body.get("generation")
    if generation is not None:
        generation = integer(generation, "generation", 1)
        if db.execute("SELECT 1 FROM releases WHERE generation=?", (generation,)).fetchone() is None:
            raise Missing("发布代次不存在，无法绑定交班")
    note = body.get("note", "")
    if not isinstance(note, str) or len(note) > 300:
        raise BusinessError("交班备注 note 最多 300 字")
    tie_edition = normalize_edition(body["tie_edition"]) if body.get("tie_edition") else EDITION_B

    a_stats = edition_stats(db, EDITION_A)
    b_stats = edition_stats(db, EDITION_B)
    if a_stats["found"] <= 0 or b_stats["found"] <= 0:
        raise BusinessError("甲版与乙版都至少需要一条查到去向记录，才能计算完成率并交班")
    comparison = build_comparison(a_stats, b_stats, tie_edition)
    watermark = db.execute("SELECT COALESCE(MAX(event_id), 0) FROM referral_events").fetchone()[0]
    snapshot = {
        "station": station, "minute": minute, "generation": generation,
        "note": note, "actor": str(actor)[:80], "watermark": watermark,
        "comparison": comparison,
    }
    cursor = db.execute(
        "INSERT INTO handovers(station,actor,minute,generation,watermark,"
        "a_found,a_received,a_rejected,a_pending,"
        "b_found,b_received,b_rejected,b_pending,"
        "direction,verdict,staff_edition,tie_edition,note,payload) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (station, str(actor)[:80], minute, generation, watermark,
         a_stats["found"], a_stats["received"], a_stats["rejected"], a_stats["pending"],
         b_stats["found"], b_stats["received"], b_stats["rejected"], b_stats["pending"],
         comparison["direction"], comparison["verdict"], comparison["staff_edition"],
         tie_edition if comparison["verdict"] == "equal" else None,
         note, dump(snapshot)),
    )
    row = db.execute("SELECT * FROM handovers WHERE handover_no=?", (cursor.lastrowid,)).fetchone()
    return handover_dict(row)


def get_handover(db, handover_no=None):
    if handover_no is None:
        row = db.execute("SELECT * FROM handovers ORDER BY handover_no DESC LIMIT 1").fetchone()
    else:
        handover_no = integer(handover_no, "handover_no", 1)
        row = db.execute("SELECT * FROM handovers WHERE handover_no=?", (handover_no,)).fetchone()
        if row is None:
            raise Missing("交班对照栏记录不存在")
    return handover_dict(row) if row is not None else None


def _change(live, frozen, fields):
    return {field: {"at_handover": frozen[field], "latest": live[field],
                    "delta": live[field] - frozen[field]} for field in fields}


def _readback_message(snap, latest_b, direction):
    ca = snap["comparison"]["a"]
    cb = snap["comparison"]["b"]
    if direction == DIRECTION_UP:
        return (f"交班时乙版 {cb['fraction']} 低于甲版 {ca['fraction']}，"
                f"对照栏留存乙版收件 {snap['column']['b_received_at_handover']} 次；"
                f"最新乙版 {latest_b['fraction']} 已高于甲版 {ca['fraction']}，较甲版升")
    if direction == DIRECTION_DOWN:
        return (f"交班时乙版 {cb['fraction']} 与最新乙版 {latest_b['fraction']} 均低于"
                f"甲版 {ca['fraction']}，最新完成率较甲版降；对照栏仍留存交班时乙版收件 "
                f"{snap['column']['b_received_at_handover']} 次")
    return (f"最新乙版 {latest_b['fraction']} 与交班时甲版 {ca['fraction']} 精确持平")


def handover_view(db, handover_no=None):
    """对照栏（冻结快照）+ 乙版最新成效回读，方向一律用精确分数判定。"""
    snap = get_handover(db, handover_no)
    latest = live_view(db)
    readback = None
    if snap is not None:
        frozen_a = snap["comparison"]["a"]
        frozen_b = snap["comparison"]["b"]
        live_a = latest["editions"][EDITION_A]
        live_b = latest["editions"][EDITION_B]
        sign_vs_snapshot_a = compare_fractions(
            live_b["numerator"], live_b["denominator"],
            frozen_a["numerator"], frozen_a["denominator"])
        sign_vs_live_a = compare_fractions(
            live_b["numerator"], live_b["denominator"],
            live_a["numerator"], live_a["denominator"])
        latest_direction = direction_for(sign_vs_snapshot_a)
        readback = {
            "reference": "handover_snapshot:甲版",
            "handover_direction": snap["direction"],
            "latest_direction": latest_direction,
            "latest_direction_vs_live_a": direction_for(sign_vs_live_a),
            "rose_vs_a": latest_direction == DIRECTION_UP,
            "fell_vs_a": latest_direction == DIRECTION_DOWN,
            "flat_vs_a": latest_direction == DIRECTION_FLAT,
            "b_change": _change(live_b, frozen_b,
                               ("found", "received", "rejected", "pending")),
            "a_change": _change(live_a, frozen_a,
                                ("found", "received", "rejected", "pending")),
            "message": _readback_message(snap, live_b, latest_direction),
        }
    return {
        "handover": snap,
        "column": snap["column"] if snap is not None else None,
        "latest": latest,
        "readback": readback,
    }


# 语义别名，方便不同调用方按领域语言引用。
publish_handover = create_handover
snapshot_handover = create_handover
take_handover = create_handover
handover_report = handover_view
comparison_view = handover_view
get_comparison = handover_view
ingest_referral_events = record_events
register_referral_events = record_events
record_receipt_event = record_receipt
submit_receipt = record_receipt
compare_rates = compare_fractions


def compare_edition_rates(a_received, a_found, b_received, b_found, tie_edition=EDITION_B):
    """直接用甲乙两版的（收件数, 查到去向数）构造精确对照，便于情景与测试调用。"""
    a_stats = {"edition": EDITION_A, "label": EDITION_TITLES[EDITION_A],
               "found": a_found, "received": a_received, "rejected": 0,
               "selected": 0, "pending": 0}
    b_stats = {"edition": EDITION_B, "label": EDITION_TITLES[EDITION_B],
               "found": b_found, "received": b_received, "rejected": 0,
               "selected": 0, "pending": 0}
    return build_comparison(a_stats, b_stats, tie_edition)


# ---------------------------------------------------------------------------
# 新桥站标准情景：甲版 2000 查到去向/1 收件，乙版 2001/1，另有一袋已选格
# ---------------------------------------------------------------------------

CANONICAL_A_FOUND = 2000
CANONICAL_B_FOUND = 2001
CANONICAL_RECEIVED = 1
CANONICAL_PENDING_REF = "B-R2001"
CANONICAL_PENDING_BAG = "BAG-XQ-B2001"
CANONICAL_HANDOVER_MINUTE = 535   # 08:55
CANONICAL_RESOLVE_MINUTE = 536     # 一分钟后


def canonical_scenario_events():
    events = []
    for index in range(1, CANONICAL_A_FOUND + 1):
        events.append({"edition": EDITION_A, "referral_id": f"A-R{index:04d}",
                       "kind": KIND_FOUND, "minute": 505})
    events.append({"edition": EDITION_A, "referral_id": "A-R0001",
                  "kind": KIND_RECEIVED, "minute": CANONICAL_HANDOVER_MINUTE,
                  "bag_id": "BAG-XQ-A0001"})
    for index in range(1, CANONICAL_B_FOUND + 1):
        events.append({"edition": EDITION_B, "referral_id": f"B-R{index:04d}",
                       "kind": KIND_FOUND, "minute": 510})
    events.append({"edition": EDITION_B, "referral_id": "B-R0001",
                  "kind": KIND_RECEIVED, "minute": CANONICAL_HANDOVER_MINUTE,
                  "bag_id": "BAG-XQ-B0001"})
    # 乙版 2001 次中唯一一袋已选格，交班时仍在等收件/拒收回执。
    events.append({"edition": EDITION_B, "referral_id": CANONICAL_PENDING_REF,
                  "kind": KIND_SELECTED, "minute": CANONICAL_HANDOVER_MINUTE,
                  "bag_id": CANONICAL_PENDING_BAG, "slot_id": "BR-A02"})
    return events


def load_canonical_scenario(db, actor="scenario-loader"):
    events = canonical_scenario_events()
    result = record_events(db, actor, events)
    return {
        "scenario": "xinqiao-bridge-handover",
        "events_planned": len(events),
        "a_found": CANONICAL_A_FOUND,
        "b_found": CANONICAL_B_FOUND,
        "a_received": CANONICAL_RECEIVED,
        "b_received_at_handover": CANONICAL_RECEIVED,
        "b_pending_referral": CANONICAL_PENDING_REF,
        **result,
    }


def resolve_pending_receipt(db, actor, outcome=KIND_RECEIVED,
                            minute=CANONICAL_RESOLVE_MINUTE):
    """一分钟后把已选格那袋的结果登记进来，并原样重试一次验证幂等。"""
    if outcome not in TERMINAL_KINDS:
        raise BusinessError("情景回执结果只能是 received 或 rejected")
    payload = {
        "edition": EDITION_B,
        "referral_id": CANONICAL_PENDING_REF,
        "bag_id": CANONICAL_PENDING_BAG,
        "slot_id": "BR-A02",
        "outcome": outcome,
        "minute": minute,
        "receipt_key": f"rcpt-{CANONICAL_PENDING_REF}-{outcome}",
    }
    first = record_receipt(db, actor, payload)
    retry = record_receipt(db, actor, dict(payload))
    return {"outcome": outcome, "first": first, "retry": retry}
