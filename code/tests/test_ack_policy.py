#!/usr/bin/env python3
"""#171 回归：窗口确认策略 `ackPolicy` 的契约与判定口径。

分两层：

- 契约层（本文件前两个用例）：枚举只认 required | none | optional；字段省略
  与非法值的兜底都必须保持旧行为；旧 routines.json 不迁移也能直接读。
- 判定层：none / optional 的 missed 口径见后续用例。

运行：
    python code/tests/test_ack_policy.py
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "code"))

from test_rtc import RtcCase, base_routine  # noqa: E402

PLAN_NOW = "2026-11-10T06:00:00+08:00"


class TestAckPolicyContract(RtcCase):
    def test_missing_field_is_required(self):
        # 缺字段 = required：既有 fixtures 不带 ackPolicy，plan 照常通过。
        r = base_routine()
        self.write_routine(r)
        rc, _, err = self.cli("plan", now=PLAN_NOW)
        self.assertEqual(rc, 0, err)

    def test_valid_policies_accepted(self):
        for policy in ("required", "none", "optional"):
            with self.subTest(policy=policy):
                r = base_routine()
                r["alarmWindows"][0]["ackPolicy"] = policy
                self.write_routine(r)
                rc, _, err = self.cli("plan", now=PLAN_NOW)
                self.assertEqual(rc, 0, err)

    def test_unknown_policy_rejected(self):
        r = base_routine()
        r["alarmWindows"][0]["ackPolicy"] = "maybe"
        self.write_routine(r)
        rc, _, err = self.cli("plan", now=PLAN_NOW)
        self.assertEqual(rc, 3)
        self.assertIn("ackPolicy", err)

    def test_add_window_writes_policy(self):
        self.write_routine(base_routine())
        rc, _, err = self.cli(
            "add-window",
            "--id",
            "noon-brief",
            "--label",
            "午间一句",
            "--start",
            "12:30",
            "--end",
            "12:34",
            "--interval",
            "5",
            "--ack-policy",
            "none",
        )
        self.assertEqual(rc, 0, err)
        routine = json.loads((self.ws / "rules" / "routines.json").read_text(encoding="utf-8"))
        win = next(w for w in routine["alarmWindows"] if w["id"] == "noon-brief")
        self.assertEqual(win["ackPolicy"], "none")


if __name__ == "__main__":
    unittest.main()
