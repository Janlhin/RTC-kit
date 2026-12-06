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


def _routine_with_policy(policy: str | None) -> dict:
    r = base_routine()
    if policy is not None:
        r["alarmWindows"][0]["ackPolicy"] = policy
    return r


class TestAckPolicyNone(RtcCase):
    """#171：none 是播报型——开火即完成，永不记 missed，不进漏响 / 欠着口径。"""

    def test_none_fire_is_delivered_without_ack(self):
        self.write_routine(_routine_with_policy("none"))
        self.assertEqual(self.cli("plan", now=PLAN_NOW)[0], 0)
        rc, out, err = self.cli("due", now="2026-11-10T07:05:00+08:00")
        self.assertEqual(rc, 0, err)
        w = self.window("wake")
        self.assertEqual(w["state"], "delivered")
        self.assertEqual(w["fireCount"], 1)
        self.assertIsNone(w.get("ackedAt"))
        # 播报型不教用户回话：文案里不该出现「回复…就不响了」。
        self.assertNotIn("就不响了", out)

    def test_none_never_fired_expires_to_skipped_not_missed(self):
        self.write_routine(_routine_with_policy("none"))
        self.assertEqual(self.cli("plan", now=PLAN_NOW)[0], 0)
        rc, _, err = self.cli("due", now="2026-11-10T08:00:00+08:00")
        self.assertEqual(rc, 0, err)
        w = self.window("wake")
        self.assertNotEqual(w["state"], "missed")
        self.assertIsNone(w.get("missedReason"))

    def test_none_fired_then_expired_stays_delivered(self):
        self.write_routine(_routine_with_policy("none"))
        self.assertEqual(self.cli("plan", now=PLAN_NOW)[0], 0)
        self.assertEqual(self.cli("due", now="2026-11-10T07:05:00+08:00")[0], 0)
        rc, _, err = self.cli("due", now="2026-11-10T08:00:00+08:00")
        self.assertEqual(rc, 0, err)
        w = self.window("wake")
        self.assertEqual(w["state"], "delivered")
        self.assertIsNone(w.get("missedReason"))

    def test_none_excluded_from_brief_unsettled_and_missed(self):
        self.write_routine(_routine_with_policy("none"))
        self.assertEqual(self.cli("plan", now=PLAN_NOW)[0], 0)
        self.assertEqual(self.cli("due", now="2026-11-10T08:00:00+08:00")[0], 0)
        rc, out, err = self.cli("brief")
        self.assertEqual(rc, 0, err)
        self.assertNotIn("欠着的", out)
        self.assertIn("漏 0 条", out)

    def test_none_rollover_not_archived_as_missed(self):
        self.write_routine(_routine_with_policy("none"))
        self.assertEqual(self.cli("plan", now=PLAN_NOW)[0], 0)
        # 跨日第一轮 due 触发日切归档；播报型没回话也不能记 missed。
        rc, _, err = self.cli("due", now="2026-11-11T06:05:00+08:00")
        self.assertEqual(rc, 0, err)
        history = self.state().get("history", [])
        old = [h for h in history if h.get("id") == "wake" and h.get("date") == "2026-11-10"]
        self.assertTrue(old, "旧窗口应进历史归档")
        self.assertNotEqual(old[-1]["state"], "missed")
        self.assertIsNone(old[-1].get("missedReason"))

    def test_required_expired_still_missed(self):
        # 对照：缺省 required 路径行为逐字节不变（回归护栏）。
        self.write_routine(_routine_with_policy(None))
        self.assertEqual(self.cli("plan", now=PLAN_NOW)[0], 0)
        rc, _, err = self.cli("due", now="2026-11-10T08:00:00+08:00")
        self.assertEqual(rc, 0, err)
        w = self.window("wake")
        self.assertEqual(w["state"], "missed")
        self.assertEqual(w["missedReason"], "window_expired")


class TestAckPolicyOptional(RtcCase):
    """#171：optional 确认可选——未 ack 不记 missed，简报标「未确认」但不进漏响。"""

    def test_optional_fire_stays_ringing(self):
        self.write_routine(_routine_with_policy("optional"))
        self.assertEqual(self.cli("plan", now=PLAN_NOW)[0], 0)
        rc, _, err = self.cli("due", now="2026-11-10T07:05:00+08:00")
        self.assertEqual(rc, 0, err)
        w = self.window("wake")
        self.assertEqual(w["state"], "ringing")
        self.assertEqual(w["fireCount"], 1)
        self.assertIsNone(w.get("missedReason"))

    def test_optional_expired_unacked_not_missed(self):
        self.write_routine(_routine_with_policy("optional"))
        self.assertEqual(self.cli("plan", now=PLAN_NOW)[0], 0)
        self.assertEqual(self.cli("due", now="2026-11-10T07:05:00+08:00")[0], 0)
        rc, _, err = self.cli("due", now="2026-11-10T08:00:00+08:00")
        self.assertEqual(rc, 0, err)
        w = self.window("wake")
        self.assertNotEqual(w["state"], "missed")
        self.assertIsNone(w.get("missedReason"))

    def test_optional_never_fired_expires_to_skipped(self):
        self.write_routine(_routine_with_policy("optional"))
        self.assertEqual(self.cli("plan", now=PLAN_NOW)[0], 0)
        rc, _, err = self.cli("due", now="2026-11-10T08:00:00+08:00")
        self.assertEqual(rc, 0, err)
        w = self.window("wake")
        self.assertEqual(w["state"], "skipped")
        self.assertIsNone(w.get("missedReason"))

    def test_optional_shown_unconfirmed_not_in_unsettled_or_missed(self):
        self.write_routine(_routine_with_policy("optional"))
        self.assertEqual(self.cli("plan", now=PLAN_NOW)[0], 0)
        self.assertEqual(self.cli("due", now="2026-11-10T07:05:00+08:00")[0], 0)
        rc, out, err = self.cli("brief")
        self.assertEqual(rc, 0, err)
        self.assertIn("未确认", out)
        self.assertNotIn("欠着的", out)
        self.assertIn("漏 0 条", out)

    def test_optional_ack_still_works(self):
        self.write_routine(_routine_with_policy("optional"))
        self.assertEqual(self.cli("plan", now=PLAN_NOW)[0], 0)
        self.assertEqual(self.cli("due", now="2026-11-10T07:05:00+08:00")[0], 0)
        rc, _, err = self.cli("ack", "--text", "起了", now="2026-11-10T07:06:00+08:00")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.window("wake")["state"], "acked")

    def test_optional_rollover_not_archived_as_missed(self):
        self.write_routine(_routine_with_policy("optional"))
        self.assertEqual(self.cli("plan", now=PLAN_NOW)[0], 0)
        rc, _, err = self.cli("due", now="2026-11-11T06:05:00+08:00")
        self.assertEqual(rc, 0, err)
        history = self.state().get("history", [])
        old = [h for h in history if h.get("id") == "wake" and h.get("date") == "2026-11-10"]
        self.assertTrue(old)
        self.assertNotEqual(old[-1]["state"], "missed")
        self.assertIsNone(old[-1].get("missedReason"))


if __name__ == "__main__":
    unittest.main()
