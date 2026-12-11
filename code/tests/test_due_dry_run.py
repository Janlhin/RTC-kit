#!/usr/bin/env python3
"""#170 回归：``due --dry-run`` 完整跑判定，但真实工作区一个字节都不落盘。

覆盖两条分支：

- 开火命中：推演本应把窗口置 ringing / fireCount+1，真实账本保持 pending；
- 过期未确认：推演本应记 missed / window_expired，真实账本不写 missedReason、rev 不动。

断言用 SHA256 前后比对整份工作区，不只看「没抛异常」。

运行：
    python code/tests/test_due_dry_run.py
"""

from __future__ import annotations

import hashlib
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "code"))

from test_rtc import RtcCase, base_routine  # noqa: E402


def _snapshot(ws: Path) -> dict[str, str | None]:
    """工作区每个文件的相对路径 → SHA256；目录不存在时返回空表。"""
    snap: dict[str, str | None] = {}
    if not ws.exists():
        return snap
    for p in sorted(ws.rglob("*")):
        if p.is_file():
            snap[str(p.relative_to(ws))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return snap


def _changed(before: dict[str, str | None], after: dict[str, str | None]) -> list[str]:
    names = set(before) | set(after)
    return sorted(n for n in names if before.get(n) != after.get(n))


class TestDueDryRun(RtcCase):
    def setUp(self):
        super().setUp()
        r = base_routine()
        r["alarmWindows"] = [
            {
                "id": "wake",
                "label": "起床",
                "start": "07:00",
                "end": "07:25",
                "intervalMin": 5,
                "expectFires": 6,
                "ackHints": ["起了"],
            }
        ]
        self.write_routine(r)
        # 先 plan 出今天账本：这是真实写入一次，作为 dry-run 的推演基线。
        rc, _, err = self.cli("plan", now="2026-11-10T06:00:00+08:00")
        self.assertEqual(rc, 0, err)

    def test_dry_run_fire_writes_nothing(self):
        before = _snapshot(self.ws)
        rc, out, err = self.cli("due", "--dry-run", now="2026-11-10T07:05:00+08:00")
        self.assertEqual(rc, 0, err)
        after = _snapshot(self.ws)
        self.assertEqual(_changed(before, after), [], f"dry-run 改了真实文件：{_changed(before, after)}")

        # 推演结论仍要从 stdout 说出来：本来会响哪条、本来会写什么。
        self.assertIn("起床", out)
        self.assertIn("[dry-run]", out)
        self.assertIn("本来会开火", out)

        # 真实账本没被推演改掉：仍是 pending、fireCount 0、rev 不动。
        w = self.window("wake")
        self.assertEqual(w["state"], "pending")
        self.assertEqual(w["fireCount"], 0)
        self.assertIsNone(w.get("missedReason"))
        self.assertEqual(self.state()["rev"], 1)

    def test_dry_run_expired_writes_nothing(self):
        before = _snapshot(self.ws)
        rc, out, err = self.cli("due", "--dry-run", now="2026-11-10T08:00:00+08:00")
        self.assertEqual(rc, 0, err)
        after = _snapshot(self.ws)
        self.assertEqual(_changed(before, after), [], f"dry-run 改了真实文件：{_changed(before, after)}")

        self.assertIn("本来会记为 missed", out)
        w = self.window("wake")
        self.assertEqual(w["state"], "pending")
        self.assertIsNone(w.get("missedReason"))
        self.assertEqual(self.state()["rev"], 1)

    def test_real_due_still_writes(self):
        # 对照：不带 --dry-run 的 due 仍是可写路径（cron 与回溯需要），语义不变。
        rc, out, err = self.cli("due", now="2026-11-10T07:05:00+08:00")
        self.assertEqual(rc, 0, err)
        w = self.window("wake")
        self.assertIn(w["state"], {"ringing", "delivered"})
        self.assertEqual(w["fireCount"], 1)
        self.assertEqual(self.state()["rev"], 2)


if __name__ == "__main__":
    unittest.main()
