#!/usr/bin/env python3
"""issue #104 回归：重启唤醒素材命令（rtc_wake.py）。

覆盖：健康运行静默；停摆后出素材；同一停摆幂等；bootstrap 接力身份；对账分支；
损坏标记按空处理。

运行：
    python -m unittest discover -s code/tests -p "test_boot_wake.py"
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "code"))

import rtc_wake as wake_mod  # noqa: E402
from test_rtc import RtcCase, base_routine  # noqa: E402

WAKE = REPO / "code" / "rtc_wake.py"
ENV = dict(os.environ, PYTHONIOENCODING="utf-8")


def run_wake(ws: Path, now: str | None = None) -> tuple[int, str, str]:
    cmd = [sys.executable, str(WAKE), "--workspace", str(ws)]
    if now:
        cmd += ["--now", now]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=ENV)
    return p.returncode, p.stdout, p.stderr


class TestWakeMaterial(RtcCase):
    def setUp(self):
        super().setUp()
        self.write_routine(base_routine())

    def write_hb(self, attempt: str) -> None:
        (self.ws / "state" / "heartbeat.json").write_text(
            json.dumps({"attemptAt": attempt, "lastOkAt": attempt, "at": attempt}),
            encoding="utf-8",
        )

    def test_health_is_silent(self):
        self.cli("plan", now="2026-11-16T06:00:00+08:00")
        self.cli("due", now="2026-11-16T06:05:00+08:00")
        rc, out, err = run_wake(self.ws, now="2026-11-16T06:10:00+08:00")
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.strip(), "", "健康运行（心跳新鲜、账本当天）不该出唤醒素材")
        self.assertFalse((self.ws / "state" / ".wake-material.json").exists())

    def test_outage_emits_material_then_idempotent(self):
        self.cli("plan", now="2026-11-09T06:00:00+08:00")
        self.write_hb("2026-11-09T12:40:00+08:00")
        (self.ws / "errors.md").write_text(
            "# errors.md\n\n2026-11-09 12:30 闹钟没响 → 错过喝水 → 先查调度器\n",
            encoding="utf-8",
        )
        (self.ws / "tasks.md").write_text("## Today\n\n- [ ] 补交昨天的复盘\n", encoding="utf-8")

        rc, out, err = run_wake(self.ws, now="2026-11-11T09:00:00+08:00")
        self.assertEqual(rc, 0, err)
        self.assertIn("闹钟没响", out, "素材要带 errors.md 待复盘条目")
        self.assertIn("补交昨天的复盘", out, "素材要带未完成主动汇报")
        self.assertIn("积压 missed", out)
        marker = json.loads((self.ws / "state" / ".wake-material.json").read_text(encoding="utf-8"))
        self.assertEqual(marker["identity"], "2026-11-09T12:40:00+08:00")

        rc, out2, err2 = run_wake(self.ws, now="2026-11-11T09:05:00+08:00")
        self.assertEqual(rc, 0, err2)
        self.assertEqual(out2.strip(), "", "同一停摆第二次不该重复出素材")

    def test_post_bootstrap_handoff_emits_once(self):
        self.cli("plan", now="2026-11-09T06:00:00+08:00")
        self.write_hb("2026-11-09T12:40:00+08:00")
        # 钩子第一步：确定性 bootstrap 修账本并记 recovery 事件（#103）
        rc, _, err = self.cli("due", "--bootstrap", now="2026-11-11T09:00:00+08:00")
        self.assertEqual(rc, 0, err)
        # 钩子第二步：wake 按同一 recovery 身份接出素材
        rc, out, err = run_wake(self.ws, now="2026-11-11T09:01:00+08:00")
        self.assertEqual(rc, 0, err)
        self.assertIn("重启唤醒素材", out)
        rc, out2, _ = run_wake(self.ws, now="2026-11-11T09:02:00+08:00")
        self.assertEqual(out2.strip(), "", "bootstrap 接力路径同样只出一次")

    def test_ledger_reconciliation_lists_missed_and_missing(self):
        now = datetime.fromisoformat("2026-11-11T09:00:00+08:00")
        state = {
            "windows": [
                {"id": "w1", "label": "喝水", "state": "missed", "missedReason": "host_outage"},
                {"id": "w2", "label": "散步", "state": "pending"},
            ]
        }
        missed, missing = wake_mod._ledger_reconciliation(base_routine(), state, now)
        self.assertTrue(any("喝水" in m for m in missed), "积压 missed 要列出来")
        self.assertIn("wake", "\n".join(missing), "时刻表有、账本缺的窗口要列出来")

    def test_corrupt_marker_treated_as_empty(self):
        self.cli("plan", now="2026-11-09T06:00:00+08:00")
        self.write_hb("2026-11-09T12:40:00+08:00")
        (self.ws / "state" / ".wake-material.json").write_text("{not json", encoding="utf-8")
        rc, out, err = run_wake(self.ws, now="2026-11-11T09:00:00+08:00")
        self.assertEqual(rc, 0, err)
        self.assertIn("重启唤醒素材", out, "损坏标记按空处理，不该把素材吞掉")


if __name__ == "__main__":
    unittest.main()
