from app import deltas, feedback, handover, inventory, journal, observability, policies, release_checks, releases
from app.access import Actor
from app.db import Store
from app.domain.contracts import COMMANDS, DEMOS, OTHER_POLICY, POLICY, PROFILE, RECORDS
from app.errors import BusinessError
from app.jsoncodec import integer, object_value
import platform
from app.mutations import operate
from app.search import live_search


class CatalogService:
    def __init__(self, database):
        self.store = Store(database)
        self.store.initialize()

    def seed(self):
        with self.store.transaction(write=True) as db:
            current = releases.active(db)
            if current is not None:
                return {"created": False, **current}
            inventory.ingest(db, [{"id": row["id"], "sequence": 1, "record": row} for row in RECORDS])
            revision = policies.stage(db, POLICY, "seed")["revision"]
            alternate = policies.stage(db, OTHER_POLICY, "seed")["revision"]
            release = releases.publish(db, revision, 0, "seed", "seed")
            journal.append(db, "seed", "seed", release["generation"], {"alternate_revision": alternate})
            return {"created": True, **release}

    def profile(self):
        return {**PROFILE, "operations": COMMANDS, "sample_queries": [item[0] for item in DEMOS]}

    def status(self):
        mode = self.store.check()
        with self.store.transaction() as db:
            release = releases.active(db)
        return {"status": "ok", "python": platform.python_version(), "journal_mode": mode, "generation": release["generation"] if release else 0}

    def info(self, actor):
        actor.require("preview")
        with self.store.transaction() as db:
            return {"current": releases.active(db), "policies": policies.inventory(db),
                    "releases": releases.all_releases(db), "input_high_water": inventory.change_number(db)}

    def search(self, actor, query, observe=False):
        actor.require("search")
        if type(observe) is not bool:
            raise BusinessError("observe must be boolean")
        with self.store.transaction(write=observe) as db:
            result = live_search(db, query, actor)
            if observe:
                result["impression_id"] = feedback.expose(db, actor.name, result["generation"], result)
            return result

    def preview(self, actor, payload):
        actor.require("preview")
        with self.store.transaction() as db:
            return release_checks.preview(db, actor, payload)

    def deltas(self, actor, after=0, ceiling=None, limit=25):
        actor.require("preview")
        with self.store.transaction() as db:
            return deltas.changes_page(db, after, ceiling, limit)

    def events(self, actor, after=0):
        actor.require("audit")
        with self.store.transaction() as db:
            return journal.recent(db, after)

    def measurements(self, actor, generation):
        actor.require("audit")
        with self.store.transaction() as db:
            return observability.measurements(db, generation)

    def referral_stats(self, actor):
        actor.require("search")
        with self.store.transaction() as db:
            return handover.live_view(db)

    def handover_view(self, actor, handover_no=None):
        actor.require("search")
        with self.store.transaction() as db:
            return handover.handover_view(db, handover_no)

    # 领域命名别名：对照读取 / 交班发布 / 回执登记。
    def handover_comparison(self, actor, handover_no=None):
        return self.handover_view(actor, handover_no)

    def comparison(self, actor, handover_no=None):
        return self.handover_view(actor, handover_no)

    def publish_handover(self, actor, payload=None, key=None):
        return self.create_handover(actor, payload, key)

    def record_receipt(self, actor, payload, key=None):
        return self.record_referral_receipt(actor, payload, key)

    def record_referral_events(self, actor, payload, key=None):
        actor.require("edit")
        body = object_value(payload)
        with self.store.transaction(write=True) as db:
            def apply():
                return handover.record_events(db, actor.name, body.get("events"))
            if key:
                return journal.once(db, actor.name, key, "referral-events", body, apply)
            return apply()

    def record_referral_receipt(self, actor, payload, key=None):
        actor.require("feedback")
        body = object_value(payload)
        with self.store.transaction(write=True) as db:
            def apply():
                return handover.record_receipt(db, actor.name, body)
            if key:
                return journal.once(db, actor.name, key, "referral-receipt", body, apply)
            return apply()

    def create_handover(self, actor, payload=None, key=None):
        actor.require("publish")
        body = object_value(payload or {})
        with self.store.transaction(write=True) as db:
            def apply():
                result = handover.create_handover(db, actor.name, body)
                journal.append(db, actor.name, "handover", None, {
                    "handover_no": result["handover_no"],
                    "direction": result["direction"],
                    "staff_edition": result["staff_edition"],
                    "b_received_at_handover": result["column"]["b_received_at_handover"],
                })
                return result
            if key:
                return journal.once(db, actor.name, key, "handover", body, apply)
            return apply()

    def load_bridge_scenario(self, actor_name="scenario-loader"):
        with self.store.transaction(write=True) as db:
            return handover.load_canonical_scenario(db, actor_name)

    def resolve_bridge_pending(self, actor, outcome="received"):
        actor.require("feedback")
        if outcome not in ("received", "rejected"):
            raise BusinessError("情景回执结果只能是 received 或 rejected")
        with self.store.transaction(write=True) as db:
            return handover.resolve_pending_receipt(db, actor.name, outcome)

    def bridge_scenario(self, actor, outcome="received"):
        """重演新桥站交班：灌入 2000/2001 → 发布交班快照 → 一分钟后回执 → 回读。"""
        actor.require("publish")
        setup = self.load_bridge_scenario(actor.name)
        snapshot = self.create_handover(actor, {
            "station": handover.STATION_BRIDGE,
            "minute": handover.CANONICAL_HANDOVER_MINUTE,
            "note": "新桥站发布下一版转介，发布即交班",
        })
        resolution = self.resolve_bridge_pending(actor, outcome)
        view = self.handover_view(actor)
        readback = view["readback"]
        return {
            "scenario": "xinqiao-bridge-handover",
            "outcome": outcome,
            "setup": {"events_planned": setup["events_planned"],
                      "inserted": setup["inserted"], "duplicates": setup["duplicates"]},
            "handover_no": snapshot["handover_no"],
            "handover_direction": snapshot["direction"],
            "verdict": snapshot["verdict"],
            "staff_edition": snapshot["staff_edition"],
            "staff_label": snapshot["staff_label"],
            "column": snapshot["column"],
            "comparison_at_handover": snapshot["comparison"],
            "resolution": resolution,
            "readback": readback,
            "latest": view["latest"],
            "checks": {
                "exact_rates_distinct":
                    snapshot["comparison"]["a"]["completion_rate"]
                    != snapshot["comparison"]["b"]["completion_rate"],
                "handover_b_lower_than_a": snapshot["direction"] == handover.DIRECTION_DOWN,
                "coarse_rounding_reports_tie":
                    snapshot["comparison"]["reported_tie_under_coarse_rounding"],
                "column_keeps_b_receipts":
                    snapshot["column"]["b_received_at_handover"] == handover.CANONICAL_RECEIVED,
                "receipt_retry_counted_once": resolution["retry"]["recorded"] is False,
                "latest_direction": readback["latest_direction"],
                "expected_latest_direction":
                    handover.DIRECTION_UP if outcome == "received" else handover.DIRECTION_DOWN,
            },
            "passed": (
                snapshot["direction"] == handover.DIRECTION_DOWN
                and snapshot["staff_edition"] == handover.EDITION_A
                and snapshot["column"]["b_received_at_handover"] == 1
                and resolution["first"]["recorded"] is True
                and resolution["retry"]["recorded"] is False
                and readback["latest_direction"] == (
                    handover.DIRECTION_UP if outcome == "received" else handover.DIRECTION_DOWN)
            ),
        }

    def add_feedback(self, actor, payload):
        actor.require("feedback")
        with self.store.transaction(write=True) as db:
            return feedback.record(db, actor.name, payload)

    def edit(self, actor, action, body, key):
        actor.require("publish" if action in {"publish", "rollback"} else
                      "workflow" if action == "operate" else "edit")
        body = object_value(body)
        with self.store.transaction(write=True) as db:
            def apply():
                if action == "ingest":
                    output = inventory.ingest(db, body.get("events"))
                elif action == "stage":
                    output = policies.stage(db, body.get("policy"), actor.name)
                elif action == "publish":
                    output = release_checks.publish(db, actor, body)
                elif action == "rollback":
                    current = releases.require_generation(db, body.get("expected_generation"))
                    if current is None:
                        raise BusinessError("No publication to roll back")
                    output = releases.publish(db, current["revision"], current["generation"], actor.name,
                                              "rollback", integer(body.get("target_generation"), "target_generation", 1))
                elif action == "operate":
                    output = operate(db, actor, body.get("command"), body.get("payload", {}),
                                     body.get("expected_generation"))
                else:
                    raise BusinessError("Unknown change operation")
                if action == "publish" and body.get("handover"):
                    # 发布下一版转介即交班：与发布同一事务冻结对照栏，
                    # 保证对照栏次数/完成率与这次发布属于同一刻。
                    options = body.get("handover")
                    handover_body = dict(options) if isinstance(options, dict) else {}
                    handover_body["generation"] = output["generation"]
                    output["handover"] = handover.create_handover(
                        db, actor.name, handover_body)
                current = releases.active(db)
                journal.append(db, actor.name, action, current["generation"] if current else None,
                               {"result": {name: item for name, item in output.items() if name != "response"}})
                return output
            return journal.once(db, actor.name, key, action, body, apply)

    def demo(self):
        self.seed()
        actor = Actor("demo-viewer", "viewer")
        examples = []
        for query, expected in DEMOS:
            result = self.search(actor, query)
            actual = result["items"][0]["id"] if result["items"] else None
            examples.append({"query": query, "expected": expected, "actual": actual,
                             "pass": actual == expected, "generation": result["generation"]})
        return {"project": PROFILE["title"], "examples": examples,
                "passed": sum(example["pass"] for example in examples)}
