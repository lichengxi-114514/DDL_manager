"""HTTP 层端到端测试：真实起服务、走 urllib 请求。"""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from timeplanner.api import create_server
from timeplanner.models import parse_state

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "examples" / "sample_week.json"


class ApiTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.storage_path = Path(self._tmp.name) / "state.json"
        self.server = create_server(0, storage_path=self.storage_path, root=ROOT)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self._tmp.cleanup()

    def request(self, method: str, path: str, body=None):
        url = f"http://127.0.0.1:{self.port}{path}"
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, resp.read().decode("utf-8"), resp.headers
        except urllib.error.HTTPError as err:
            return err.code, err.read().decode("utf-8"), err.headers

    def request_json(self, method: str, path: str, body=None):
        status, text, _ = self.request(method, path, body)
        return status, json.loads(text)

    def sample_state(self) -> dict:
        return json.loads(SAMPLE.read_text(encoding="utf-8"))


class EndToEndPlanTest(ApiTestCase):
    def test_example_then_plan_roundtrip(self):
        status, put = self.request_json("PUT", "/api/state", self.sample_state())
        self.assertEqual(status, 200)
        self.assertEqual(put, {"ok": True})

        status, stored = self.request_json("GET", "/api/state")
        self.assertEqual(status, 200)
        self.assertTrue(stored["ok"])
        self.assertEqual(len(stored["state"]["tasks"]), 7)

        status, plan_resp = self.request_json(
            "POST", "/api/plan", {"start_date": "2026-12-14"}
        )
        self.assertEqual(status, 200)
        self.assertTrue(plan_resp["ok"])
        plan = plan_resp["plan"]
        self.assertEqual(plan["start_date"], "2026-12-14")
        self.assertEqual(plan["horizon_days"], 7)
        self.assertEqual([t["name"] for t in plan["tiers"]], ["轻松", "标准", "冲刺"])
        for tier in plan["tiers"]:
            self.assertEqual(len(tier["days"]), 7)
            self.assertEqual(len(tier["tasks"]), 7)
            self.assertIn("completion_rate", tier["metrics"])
            self.assertIn("feasibility", tier)
            for day in tier["days"]:
                self.assertIn("blocks", day)
                self.assertLessEqual(day["window"]["start_min"], day["window"]["end_min"])

    def test_plan_days_param(self):
        self.request_json("PUT", "/api/state", self.sample_state())
        status, plan_resp = self.request_json(
            "POST", "/api/plan", {"start_date": "2026-12-14", "days": 3}
        )
        self.assertEqual(status, 200)
        self.assertEqual(plan_resp["plan"]["horizon_days"], 3)
        self.assertEqual(len(plan_resp["plan"]["tiers"][0]["days"]), 3)

    def test_flexible_meals_roundtrip(self):
        state = self.sample_state()
        state["habits"]["flexible_meals"] = True
        state["events"].append(
            {"id": "lunch-clash", "title": "午间组会", "weekdays": [0], "start": "12:00", "end": "12:45"}
        )
        status, put = self.request_json("PUT", "/api/state", state)
        self.assertEqual(status, 200)
        self.assertEqual(put, {"ok": True})

        status, plan_resp = self.request_json("POST", "/api/plan", {"start_date": "2026-12-14"})
        self.assertEqual(status, 200)
        tier = plan_resp["plan"]["tiers"][1]
        self.assertTrue(tier["params"]["flexible_meals"])
        lunch = next(b for b in tier["days"][0]["blocks"] if b["kind"] == "meal" and b["title"] == "午餐")
        self.assertEqual((lunch["start_min"], lunch["end_min"], lunch["note"]), (765, 825, "推后 45 分钟"))

        bad = self.sample_state()
        bad["habits"]["flexible_meals"] = "on"
        status, resp = self.request_json("PUT", "/api/state", bad)
        self.assertEqual(status, 400)
        fields = {f["field"] for f in resp["error"]["fields"]}
        self.assertIn("habits.flexible_meals", fields)


class ValidationTest(ApiTestCase):
    def test_invalid_state_rejected(self):
        bad = self.sample_state()
        bad["tasks"][0]["duration_min"] = -5
        bad["events"][0]["start"], bad["events"][0]["end"] = "06:00", "07:00"  # 与睡眠相交
        status, resp = self.request_json("PUT", "/api/state", bad)
        self.assertEqual(status, 400)
        self.assertFalse(resp["ok"])
        self.assertEqual(resp["error"]["code"], "validation_error")
        fields = {f["field"] for f in resp["error"]["fields"]}
        self.assertIn("tasks[0].duration_min", fields)
        self.assertIn("events[0]", fields)

    def test_invalid_json_body(self):
        url = f"http://127.0.0.1:{self.port}/api/state"
        req = urllib.request.Request(
            url, data=b"{oops", headers={"Content-Type": "application/json"}, method="PUT"
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=10)
        self.assertEqual(ctx.exception.code, 400)
        body = json.loads(ctx.exception.read().decode("utf-8"))
        self.assertEqual(body["error"]["code"], "invalid_request")

    def test_plan_requires_valid_start_date(self):
        self.request_json("PUT", "/api/state", self.sample_state())
        status, resp = self.request_json("POST", "/api/plan", {"start_date": "2026/12/14"})
        self.assertEqual(status, 400)
        self.assertEqual(resp["error"]["code"], "invalid_request")

    def test_plan_requires_ok_days_range(self):
        self.request_json("PUT", "/api/state", self.sample_state())
        status, resp = self.request_json(
            "POST", "/api/plan", {"start_date": "2026-12-14", "days": 30}
        )
        self.assertEqual(status, 400)
        self.assertEqual(resp["error"]["code"], "invalid_request")

    def test_plan_with_invalid_saved_state(self):
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        self.storage_path.write_text(
            json.dumps({"habits": "broken", "events": [], "tasks": []}), encoding="utf-8"
        )
        status, resp = self.request_json("POST", "/api/plan", {"start_date": "2026-12-14"})
        self.assertEqual(status, 400)
        self.assertEqual(resp["error"]["code"], "state_invalid")


class StaticFileTest(ApiTestCase):
    def test_index_served(self):
        status, text, headers = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("DDL_manager", text)
        self.assertIn("text/html", headers["Content-Type"])

    def test_whitelisted_assets_served(self):
        for name, ctype in [("/style.css", "text/css"), ("/app.js", "javascript")]:
            status, _, headers = self.request("GET", name)
            self.assertEqual(status, 200, name)
            self.assertIn(ctype, headers["Content-Type"], name)

    def test_path_traversal_blocked(self):
        for path in ["/../server.py", "/timeplanner/models.py", "/%2e%2e/server.py", "/data/state.json"]:
            status, _, _ = self.request("GET", path)
            self.assertEqual(status, 404, path)

    def test_api_example_matches_schema(self):
        status, resp = self.request_json("GET", "/api/example")
        self.assertEqual(status, 200)
        self.assertTrue(resp["ok"])
        state = parse_state(resp["state"])  # 示例必须能通过校验
        self.assertGreaterEqual(len(state.events), 3)
        self.assertGreaterEqual(len(state.tasks), 3)


if __name__ == "__main__":
    unittest.main()
