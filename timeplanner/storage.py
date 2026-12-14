"""data/state.json 的状态读写。

文件不存在或已损坏时回退到空骨架，保证平台总能启动；
损坏的原文件会被移动为 .bak 以便排查。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from .models import empty_state


class Storage:
    def __init__(self, path: str | Path):
        self.path = Path(path)

    def load(self) -> dict:
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return empty_state()
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            self._backup()
            return empty_state()
        if not isinstance(data, dict):
            self._backup()
            return empty_state()
        return data

    def save(self, data: dict) -> None:
        """原子写：先写临时文件再替换，避免留下半写状态。"""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(str(self.path) + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)

    def _backup(self) -> None:
        backup = Path(str(self.path) + ".bak")
        try:
            os.replace(self.path, backup)
        except OSError:
            pass
