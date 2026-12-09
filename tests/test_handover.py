import http.client
import json
import math
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Thread

from app import handover
from app.access import Actor
from app.domain.contracts import POLICY
from app.errors import Conflict, Forbidden
from app.http_api import create_server
from tests.support import CatalogCase, PUBLISHER, VIEWER

VIEW_TOKEN = "handover-viewer-token-0001-abcdef"
EDIT_TOKEN = "handover-editor-token-0002-abcdef"
PUBLISH_TOKEN = "handover-publisher-token-0003-abcdef"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class HandoverScenarioTests(CatalogCase):
    def load_scenario(self):
        return self.catalog.load_bridge_scenario(PUBLISHER.name)

    def test_canonical_counts_match_the_story(self):
        setup = self.load_scenario()
        self.assertEqual(setup["a_found"], 2000)
        self.assertEqual(setup["b_found"], 2001)
        self.assertEqual(setup["a_received"], 1)
        self.assertEqual(setup["b_received_at_handover"], 1)
        stats = self.catalog.referral_stats(VIEWER)["stats"]
        self.assertEqual(stats["A"]["found"], 2000)
        self.assertEqual(stats["A"]["received"], 1)
        self.assertEqual(stats["B"]["found"], 2001)
        self.assertEqual(stats["B"]["received"], 1)
        self.assertEqual(stats["B"]["pending"], 1)
        self.assertEqual(stats["A"]["pending"], 0)

    def test_exact_rates_show_b_is_lower_not_tied_and_a_gets_staffed(self):
        self.load_scenario()
        snapshot = self.catalog.create_handover(PUBLISHER, {"minute": 535})
        comparison = snapshot["comparison"]
        a, b = comparison["a"], comparison["b"]

        # 故事中的数字：1/2000 与 1/2001。
        self.assertEqual((a["numerator"], a["denominator"]), (1, 2000))
        self.assertEqual((b["numerator"], b["denominator"]), (1, 2001))
        self.assertLess(b["completion_rate"], a["completion_rate"])
        self.assertEqual(comparison["direction"], "down")
        self.assertEqual(comparison["verdict"], "a_higher")
        self.assertEqual(comparison["staff_edition"], "A")
        self.assertEqual(snapshot["staff_label"], "甲版")

        # 粗粒度舍入正是“报持平”的来源：六位小数与两位百分比都塌成相同值。
        self.assertEqual(a["rounded_rate_6dp"], b["rounded_rate_6dp"])
        self.assertEqual(a["rounded_percent_2dp"], b["rounded_percent_2dp"], "0.05")
        self.assertTrue(comparison["reported_tie_under_coarse_rounding"])
        # 交叉相乘证据：1*2001 > 1*2000，乙版确实更低。
        self.assertEqual(comparison["cross_check"]["b_numerator_times_a_denominator"], 2000)
        self.assertEqual(comparison["cross_check"]["a_numerator_times_b_denominator"], 2001)

    def test_comparison_column_freezes_b_receipt_count_at_handover(self):
        self.load_scenario()
        snapshot = self.catalog.create_handover(PUBLISHER, {"note": "交班"})
        column = snapshot["column"]
        self.assertTrue(column["immutable"])
        self.assertEqual(column["b_received_at_handover"], 1)
        self.assertEqual(column["b_receipts_at_handover"], 1)
        self.assertEqual(column["b_found_at_handover"], 2001)
        self.assertEqual(column["a_received_at_handover"], 1)
        # 晚到回执之后，对照栏仍是交班那一刻的次数。
        self.catalog.record_referral_receipt(VIEWER, {
            "edition": "B", "referral_id": handover.CANONICAL_PENDING_REF,
            "outcome": "received", "minute": 536})
        again = self.catalog.handover_view(VIEWER, snapshot["handover_no"])
        self.assertEqual(again["handover"]["column"]["b_received_at_handover"], 1)
        self.assertEqual(again["handover"]["comparison"]["b"]["received"], 1)

    def test_pending_bag_received_flips_latest_readback_to_up(self):
        self.load_scenario()
        self.catalog.create_handover(PUBLISHER, {"minute": 535})
        first = self.catalog.record_referral_receipt(VIEWER, {
            "edition": "乙版", "referral_id": "B-R2001", "outcome": "收件", "minute": 536})
        self.assertTrue(first["recorded"])
        view = self.catalog.handover_view(VIEWER)
        readback = view["readback"]
        self.assertEqual(readback["handover_direction"], "down")
        self.assertEqual(readback["latest_direction"], "up")
        self.assertTrue(readback["rose_vs_a"])
        self.assertFalse(readback["fell_vs_a"])
        self.assertEqual(view["latest"]["editions"]["B"]["fraction"], "2/2001")
        self.assertEqual(readback["b_change"]["received"],
                         {"at_handover": 1, "latest": 2, "delta": 1})
        self.assertIn("升", readback["message"])

    def test_pending_bag_rejected_keeps_latest_readback_down(self):
        self.load_scenario()
        self.catalog.create_handover(PUBLISHER, {})
        result = self.catalog.record_referral_receipt(VIEWER, {
            "edition": "B", "referral_id": "B-R2001", "outcome": "rejected", "minute": 536})
        self.assertTrue(result["recorded"])
        view = self.catalog.handover_view(VIEWER)
        self.assertEqual(view["readback"]["latest_direction"], "down")
        self.assertTrue(view["readback"]["fell_vs_a"])
        self.assertEqual(view["latest"]["editions"]["B"]["received"], 1)
        self.assertEqual(view["latest"]["editions"]["B"]["rejected"], 1)
        self.assertEqual(view["latest"]["editions"]["B"]["pending"], 0)

    def test_identical_receipt_retry_is_not_counted_twice(self):
        self.load_scenario()
        self.catalog.create_handover(PUBLISHER, {})
        payload = {"edition": "B", "referral_id": "B-R2001",
                   "outcome": "received", "minute": 536}
        first = self.catalog.record_referral_receipt(VIEWER, payload)
        retry = self.catalog.record_referral_receipt(VIEWER, dict(payload))
        self.assertTrue(first["recorded"])
        self.assertFalse(retry["recorded"])
        self.assertTrue(retry["duplicate"])
        stats = self.catalog.referral_stats(VIEWER)["stats"]
        self.assertEqual(stats["B"]["received"], 2)

    def test_idempotency_key_replays_response_and_rejects_different_content(self):
        self.load_scenario()
        payload = {"edition": "B", "referral_id": "B-R2001",
                   "outcome": "received", "minute": 536}
        first = self.catalog.record_referral_receipt(VIEWER, payload, "receipt-key-1")
        replay = self.catalog.record_referral_receipt(VIEWER, dict(payload), "receipt-key-1")
        self.assertEqual(replay, first)
        with self.assertRaises(Conflict):
            self.catalog.record_referral_receipt(
                VIEWER, {**payload, "minute": 537}, "receipt-key-1")
        self.assertEqual(self.catalog.referral_stats(VIEWER)["stats"]["B"]["received"], 2)

    def test_concurrent_identical_receipt_retries_count_once(self):
        self.load_scenario()
        self.catalog.create_handover(PUBLISHER, {})
        payload = {"edition": "B", "referral_id": "B-R2001", "outcome": "received"}
        workers = 4
        gate = Barrier(workers)

        def post(_):
            gate.wait(timeout=5)
            return self.catalog.record_referral_receipt(VIEWER, payload)

        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(post, range(workers)))
        self.assertEqual(sum(1 for result in results if result["recorded"]), 1)
        self.assertEqual(self.catalog.referral_stats(VIEWER)["stats"]["B"]["received"], 2)

    def test_late_records_colliding_with_handover_keep_each_snapshot_coherent(self):
        self.load_scenario()
        # 额外 20 袋晚到回执，与交班快照并发相撞。
        extra = [{"edition": "B", "referral_id": f"B-LATE-{index:03d}",
                  "kind": "found", "minute": 536} for index in range(20)]
        self.catalog.record_referral_events(PUBLISHER, {"events": extra})

        receipt_ids = [f"B-LATE-{index:03d}" for index in range(20)]
        gate = Barrier(8)
        errors = []

        def post_receipts(chunk):
            try:
                gate.wait(timeout=10)
                for referral_id in chunk:
                    self.catalog.record_referral_receipt(VIEWER, {
                        "edition": "B", "referral_id": referral_id, "outcome": "received"})
            except BaseException as error:  # noqa: BLE001 - record and fail the test
                errors.append(error)

        def take_snapshots(_):
            try:
                gate.wait(timeout=10)
                for _ in range(5):
                    self.catalog.create_handover(PUBLISHER, {"minute": 540})
            except BaseException as error:  # noqa: BLE001
                errors.append(error)

        threads = [Thread(target=post_receipts,
                          args=(receipt_ids[index::4],)) for index in range(4)]
        threads += [Thread(target=take_snapshots, args=(index,)) for index in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertEqual(errors, [])

        with self.catalog.store.transaction() as db:
            rows = db.execute("SELECT * FROM handovers ORDER BY handover_no").fetchall()
            snapshots = [handover.handover_dict(row) for row in rows]
        self.assertGreaterEqual(len(snapshots), 20)
        for snapshot in snapshots:
            column, comparison = snapshot["column"], snapshot["comparison"]
            # 对照栏的次数与完成率必须来自同一刻：列值与冻结 JSON 完全一致。
            self.assertEqual(column["a_found_at_handover"], comparison["a"]["found"])
            self.assertEqual(column["a_received_at_handover"], comparison["a"]["received"])
            self.assertEqual(column["b_found_at_handover"], comparison["b"]["found"])
            self.assertEqual(column["b_received_at_handover"], comparison["b"]["received"])
            sign = handover.compare_fractions(
                comparison["b"]["numerator"], comparison["b"]["denominator"],
                comparison["a"]["numerator"], comparison["a"]["denominator"])
            self.assertEqual(comparison["direction"], handover.direction_for(sign))
            expected_staff = "B" if sign > 0 else "A" if sign < 0 else snapshot["staff_edition"]
            if sign != 0:
                self.assertEqual(snapshot["staff_edition"], expected_staff)
        # 甲版 1 + 乙版既有 1（B-R0001）+ 20 张晚到回执；B-R2001 仍挂起。
        stats = self.catalog.referral_stats(VIEWER)["stats"]
        self.assertEqual(stats["A"]["received"], 1)
        self.assertEqual(stats["B"]["received"], 21)
        self.assertEqual(stats["B"]["pending"], 1)

    def test_four_concurrent_readers_p95_within_450ms(self):
        self.load_scenario()
        self.catalog.create_handover(PUBLISHER, {})
        for _ in range(5):
            self.catalog.handover_view(VIEWER)

        workers, calls = 4, 25

        def read(_):
            samples = []
            for _ in range(calls):
                started = time.perf_counter()
                view = self.catalog.handover_view(VIEWER)
                self.assertIsNotNone(view["handover"])
                samples.append((time.perf_counter() - started) * 1000)
            return samples

        with ThreadPoolExecutor(max_workers=workers) as pool:
            latencies = [sample for samples in pool.map(read, range(workers)) for sample in samples]
        latencies.sort()
        p95 = latencies[math.ceil(0.95 * len(latencies)) - 1]
        self.assertLessEqual(p95, 450.0, f"p95={p95:.2f}ms exceeds 450ms")

    def test_validation_and_lifecycle_rules(self):
        self.load_scenario()
        with self.assertRaisesRegex(Exception, "未知转介版本"):
            self.catalog.record_referral_events(PUBLISHER, {"events": [
                {"edition": "C", "referral_id": "X-1", "kind": "found"}]})
        with self.assertRaises(Exception):
            self.catalog.record_referral_events(PUBLISHER, {"events": []})
        # 未登记查到去向不能直接选格/回执。
        with self.assertRaises(Exception):
            self.catalog.record_referral_events(PUBLISHER, {"events": [
                {"edition": "A", "referral_id": "A-GHOST", "kind": "selected"}]})
        # 同一单先收件后拒收必须冲突，整批回滚。
        with self.assertRaises(Conflict):
            self.catalog.record_referral_events(PUBLISHER, {"events": [
                {"edition": "A", "referral_id": "A-2000", "kind": "found"},
                {"edition": "A", "referral_id": "A-2000", "kind": "received"},
                {"edition": "A", "referral_id": "A-2000", "kind": "rejected"}]})
        # 回滚后 A-2000 不留记录；中文别名对情景中已存在的 A-R1999 拒收可用。
        self.assertEqual(self.catalog.referral_stats(VIEWER)["stats"]["A"]["found"], 2000)
        result = self.catalog.record_referral_receipt(VIEWER, {
            "edition": "甲版", "referral_id": "A-R1999", "outcome": "拒收"})
        self.assertTrue(result["recorded"])
        self.assertEqual(result["edition"], "A")

    def test_handover_requires_publisher_permission(self):
        self.load_scenario()
        with self.assertRaises(Forbidden):
            self.catalog.create_handover(VIEWER, {})
        with self.assertRaises(Forbidden):
            self.catalog.create_handover(Actor("http-editor", "editor"), {})

    def test_handover_history_can_be_read_by_number(self):
        self.load_scenario()
        first = self.catalog.create_handover(PUBLISHER, {"minute": 535})
        second = self.catalog.create_handover(PUBLISHER, {"minute": 540})
        self.assertGreater(second["handover_no"], first["handover_no"])
        latest = self.catalog.handover_view(VIEWER)
        self.assertEqual(latest["handover"]["handover_no"], second["handover_no"])
        specific = self.catalog.handover_view(VIEWER, first["handover_no"])
        self.assertEqual(specific["handover"]["handover_no"], first["handover_no"])

    def test_publish_with_handover_flag_freezes_column_in_release_transaction(self):
        generation = self.seed()
        self.load_scenario()
        staged = self.edit("stage", {"policy": {**POLICY, "handover_integration": True}},
                            "stage-handover")
        published = self.edit("publish", {
            "revision": staged["revision"],
            "expected_generation": generation,
            "handover": {"minute": 535, "note": "发布下一版转介即交班"},
        }, "publish-handover")
        snapshot = published["handover"]
        self.assertEqual(snapshot["generation"], published["generation"])
        self.assertEqual(snapshot["direction"], "down")
        self.assertEqual(snapshot["staff_edition"], "A")
        self.assertEqual(snapshot["column"]["b_received_at_handover"], 1)
        options = snapshot["comparison"]["staffing_options"]
        self.assertEqual(options["handover_now"]["staff_edition"], "A")
        self.assertEqual(options["wait_for_receipt"]["if_received"]["staff_edition"], "B")
        self.assertEqual(options["wait_for_receipt"]["if_rejected"]["staff_edition"], "A")
        view = self.catalog.handover_view(VIEWER)
        self.assertEqual(view["handover"]["handover_no"], snapshot["handover_no"])

    def test_publish_without_handover_flag_does_not_create_column(self):
        generation = self.seed()
        staged = self.edit("stage", {"policy": {**POLICY, "plain_publish": True}}, "stage-plain")
        published = self.edit("publish", {
            "revision": staged["revision"], "expected_generation": generation}, "publish-plain")
        self.assertNotIn("handover", published)
        self.assertIsNone(self.catalog.handover_view(VIEWER)["handover"])


class HttpHandoverTests(CatalogCase):
    def setUp(self):
        super().setUp()
        tokens = {VIEW_TOKEN: VIEWER, EDIT_TOKEN: Actor("http-editor", "editor"),
                  PUBLISH_TOKEN: Actor("http-publisher", "publisher")}
        self.server = create_server(("127.0.0.1", 0), self.catalog, tokens)
        self.thread = Thread(target=self.server.serve_forever,
                             kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)
        self.catalog.load_bridge_scenario(PUBLISHER.name)
        self.catalog.create_handover(PUBLISHER, {"minute": 535})

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)

    def request(self, verb, path, token=None, body=None):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        if body is not None:
            headers["Content-Type"] = "application/json"
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            connection.request(verb, path, json.dumps(body) if body is not None else None, headers)
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def test_http_comparison_auth_and_routing(self):
        status, body = self.request("GET", "/v1/handover", VIEW_TOKEN)
        self.assertEqual(status, 200)
        self.assertEqual(body["handover"]["direction"], "down")
        self.assertEqual(body["column"]["b_received_at_handover"], 1)
        status, body_alias = self.request("GET", "/v1/referral/comparison", VIEW_TOKEN)
        self.assertEqual(status, 200)
        self.assertEqual(body_alias["handover"]["handover_no"],
                         body["handover"]["handover_no"])
        self.assertEqual(self.request("GET", "/v1/handover")[0], 401)
        self.assertEqual(self.request("POST", "/v1/handover", VIEW_TOKEN, {})[0], 403)
        status, receipt = self.request("POST", "/v1/referral/receipt", VIEW_TOKEN, {
            "edition": "B", "referral_id": "B-R2001", "outcome": "received"})
        self.assertEqual(status, 200)
        self.assertTrue(receipt["recorded"])
        status, view = self.request("GET", "/v1/handover", VIEW_TOKEN)
        self.assertEqual(view["readback"]["latest_direction"], "up")

    def test_http_four_concurrent_readers_p95_within_450ms(self):
        gate = Barrier(4)

        def reader(_):
            gate.wait(timeout=5)
            samples = []
            for _ in range(20):
                started = time.perf_counter()
                status, _ = self.request("GET", "/v1/handover", VIEW_TOKEN)
                self.assertEqual(status, 200)
                samples.append((time.perf_counter() - started) * 1000)
            return samples

        with ThreadPoolExecutor(max_workers=4) as pool:
            latencies = [sample for samples in pool.map(reader, range(4)) for sample in samples]
        latencies.sort()
        p95 = latencies[math.ceil(0.95 * len(latencies)) - 1]
        self.assertLessEqual(p95, 450.0, f"HTTP p95={p95:.2f}ms exceeds 450ms")


class CliHandoverScenarioTests(CatalogCase):
    def run_scenario_cli(self, outcome, database):
        return subprocess.run(
            [sys.executable, "-m", "app", "--db", str(database),
             "scenario", "--outcome", outcome],
            cwd=ROOT, capture_output=True, text=True, timeout=30)

    def test_cli_scenario_received_and_rejected(self):
        for outcome, expected in (("received", "up"), ("rejected", "down")):
            database = self.database.parent / f"cli-scenario-{outcome}.sqlite3"
            result = self.run_scenario_cli(outcome, database)
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout)
            self.assertTrue(report["passed"], report)
            self.assertEqual(report["handover_direction"], "down")
            self.assertEqual(report["staff_edition"], "A")
            self.assertEqual(report["readback"]["latest_direction"], expected)
            self.assertTrue(report["checks"]["receipt_retry_counted_once"])
