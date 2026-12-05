#!/usr/bin/env python3
"""窗口配置校验：缺必填字段要报可读诊断，不许在排程里抛 KeyError 栈。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "code"))

from test_rtc import RtcCase, base_routine  # noqa: E402


class TestWindowValidation(RtcCase):
    def test_window_missing_id_fails_cleanly(self):
        routine = base_routine()
        del routine["alarmWindows"][0]["id"]
        self.write_routine(routine)
        rc, _, err = self.cli("plan", now="2026-11-16T08:00:00+08:00")
        self.assertEqual(rc, 3, f"配置不合法应当是退出码 3：{err[-300:]}")
        self.assertIn("id", err)
        self.assertNotIn("Traceback", err)

    def test_window_missing_start_fails_cleanly(self):
        routine = base_routine()
        del routine["alarmWindows"][0]["start"]
        self.write_routine(routine)
        rc, _, err = self.cli("plan", now="2026-11-16T08:00:00+08:00")
        self.assertEqual(rc, 3)
        self.assertIn("start", err)
        self.assertNotIn("Traceback", err)


if __name__ == "__main__":
    unittest.main(verbosity=2)
