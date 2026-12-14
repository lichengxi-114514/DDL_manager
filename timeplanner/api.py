"""HTTP 路由与请求处理（标准库 http.server，无第三方依赖）。

路由：
- GET  /                     index.html（静态白名单）
- GET  /style.css /app.js    静态资源
- GET  /api/state            读取当前输入（无数据返回空骨架）
- PUT  /api/state            全量保存输入（严格校验，400 带字段级错误）
- GET  /api/example          示例数据（前端"载入示例"）
- POST /api/plan             生成三档计划，入参 {start_date, days=7}
"""
from __future__ import annotations

import json
import os
import traceback
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from .models import ValidationError, parse_state
from .storage import Storage
from .tiers import plan_week

CONTENT_TYPES = {
    "index.html": "text/html; charset=utf-8",
    "style.css": "text/css; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
}


class PlannerHandler(BaseHTTPRequestHandler):
    storage: Storage
    web_dir: str
    example_path: str

    def log_message(self, fmt, *args):  # 访问日志写 stderr，保持默认行为
        super().log_message(fmt, *args)

    # ---- 基础设施 ----

    def _send_json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _fail(self, status: int, code: str, message: str, fields: list | None = None) -> None:
        error = {"code": code, "message": message}
        if fields:
            error["fields"] = fields
        self._send_json({"ok": False, "error": error}, status)

    def _json_body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ValueError("Content-Length 非法")
        if length <= 0:
            raise ValueError("请求体为空")
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"请求体不是合法 JSON：{exc}") from exc

    def _serve_static(self, name: str) -> None:
        path = os.path.join(self.web_dir, name)
        if name not in CONTENT_TYPES or not os.path.isfile(path):
            return self._fail(404, "not_found", f"资源不存在：/{name}")
        with open(path, "rb") as handle:
            body = handle.read()
        self.send_response(200)
        self.send_header("Content-Type", CONTENT_TYPES[name])
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _run(self, dispatch) -> None:
        try:
            dispatch()
        except Exception:  # noqa: BLE001 — 统一兜底 500，并记录到 stderr
            traceback.print_exc()
            try:
                self._fail(500, "internal_error", "服务器内部错误，详见服务端日志")
            except Exception:  # noqa: BLE001
                pass

    # ---- 路由 ----

    def do_GET(self) -> None:
        self._run(self._get)

    def do_PUT(self) -> None:
        self._run(self._put)

    def do_POST(self) -> None:
        self._run(self._post)

    def _get(self) -> None:
        path = urlsplit(self.path).path
        if path == "/":
            return self._serve_static("index.html")
        name = path.lstrip("/")
        if name in CONTENT_TYPES:
            return self._serve_static(name)
        if path == "/api/state":
            return self._send_json({"ok": True, "state": self.storage.load()})
        if path == "/api/example":
            try:
                with open(self.example_path, encoding="utf-8") as handle:
                    state = json.load(handle)
            except (OSError, json.JSONDecodeError) as exc:
                return self._fail(500, "internal_error", f"示例数据读取失败：{exc}")
            return self._send_json({"ok": True, "state": state})
        return self._fail(404, "not_found", f"未知路径：{path}")

    def _put(self) -> None:
        path = urlsplit(self.path).path
        if path != "/api/state":
            return self._fail(404, "not_found", f"未知路径：{path}")
        try:
            raw = self._json_body()
        except ValueError as exc:
            return self._fail(400, "invalid_request", str(exc))
        try:
            parse_state(raw)
        except ValidationError as exc:
            return self._fail(400, "validation_error", "输入校验失败", exc.fields)
        self.storage.save(raw)
        return self._send_json({"ok": True})

    def _post(self) -> None:
        path = urlsplit(self.path).path
        if path != "/api/plan":
            return self._fail(404, "not_found", f"未知路径：{path}")
        try:
            payload = self._json_body()
        except ValueError as exc:
            return self._fail(400, "invalid_request", str(exc))
        if not isinstance(payload, dict):
            return self._fail(400, "invalid_request", "请求体必须是 JSON 对象")
        raw_date = payload.get("start_date")
        try:
            start_date = datetime.strptime(raw_date, "%Y-%m-%d").date() if isinstance(raw_date, str) else None
        except ValueError:
            start_date = None
        if start_date is None:
            return self._fail(400, "invalid_request", "start_date 须为 'YYYY-MM-DD'")
        days = payload.get("days", 7)
        if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 14:
            return self._fail(400, "invalid_request", "days 须为 1–14 的整数")
        try:
            state = parse_state(self.storage.load())
        except ValidationError as exc:
            return self._fail(
                400, "state_invalid",
                "已保存的输入无法通过校验，请先修正后再生成计划",
                exc.fields,
            )
        return self._send_json({"ok": True, "plan": plan_week(state, start_date, days=days)})


def create_server(port: int = 8000, storage_path=None, root=None) -> ThreadingHTTPServer:
    root_dir = Path(root) if root is not None else Path(__file__).resolve().parent.parent
    storage = Storage(storage_path if storage_path is not None else root_dir / "data" / "state.json")
    bound = type(
        "BoundPlannerHandler",
        (PlannerHandler,),
        {
            "storage": storage,
            "web_dir": str(root_dir / "web"),
            "example_path": str(root_dir / "examples" / "sample_week.json"),
        },
    )
    return ThreadingHTTPServer(("127.0.0.1", port), bound)
