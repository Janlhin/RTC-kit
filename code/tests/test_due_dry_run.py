#!/usr/bin/env python3
"""issue #170 聚焦回归：`due --dry-run` 预演判定，真实工作区零写入。

运行：
    python code/tests/test_due_dry_run.py
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "code"))

from test_rtc import ENV, RTC, RtcCase, base_routine  # noqa: E402

# 带简报标记的 AGENTS.md：真实 due 命中窗口后会重写这个区块，
# 预演必须连它一起不碰（否则模型下次读到的是「刚响过」的假行程）。
AGENTS_WITH_BRIEF = (
    "# AGENTS\n\n<!-- RTC:BRIEF:BEGIN 自动生成，勿手改本区块；改时刻表请用 rtc.py -->\n"
    "（空）\n<!-- RTC:BRIEF:END -->\n"
)


class TestDueDryRun(RtcCase):
    """`due --dry-run` 与生产写入完全隔离。"""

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
        (self.ws / "AGENTS.md").write_text(AGENTS_WITH_BRIEF, encoding="utf-8")

    def snapshot(self) -> dict[str, str]:
        """整棵工作区的文件摘要：任何一个字节变了都会被这条断言抓住。"""
        snap: dict[str, str] = {}
        for p in sorted(self.ws.rglob("*")):
            if p.is_file():
                rel = str(p.relative_to(self.ws))
                snap[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
        return snap

    def cli_in(self, ws: Path, *args, now=None):
        cmd = [sys.executable, str(RTC), "--workspace", str(ws)] + list(args)
        if now:
            cmd += ["--now", now]
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=ENV)
        return p.returncode, p.stdout, p.stderr

    def test_dry_run_stdout_matches_real_due(self):
        """同一份起始账本：真实 due 与预演的 stdout 逐字节相同。"""
        rc, _, err = self.cli("plan", now="2026-11-10T06:00:00+08:00")
        self.assertEqual(rc, 0, err)
        clone = Path(tempfile.mkdtemp(prefix="rtc-dryrun-clone-"))
        self.addCleanup(shutil.rmtree, clone, True)
        shutil.copytree(self.ws, clone, dirs_exist_ok=True)

        rc_real, out_real, err_real = self.cli("due", now="2026-11-10T07:00:00+08:00")
        rc_dry, out_dry, err_dry = self.cli_in(clone, "due", "--dry-run", now="2026-11-10T07:00:00+08:00")
        self.assertEqual(rc_real, 0, err_real)
        self.assertEqual(rc_dry, 0, err_dry)
        self.assertEqual(out_real, out_dry, "预演的投递文案与真实 due 不一致")

    def test_dry_run_hit_prints_but_writes_nothing(self):
        """命中一个窗口：stdout 照常有文案，真实账本 / 历史 / 审计 / 心跳 / AGENTS.md 全不变。"""
        rc, _, err = self.cli("plan", now="2026-11-10T06:00:00+08:00")
        self.assertEqual(rc, 0, err)
        before = self.snapshot()

        rc, out, err = self.cli("due", "--dry-run", now="2026-11-10T07:00:00+08:00")
        self.assertEqual(rc, 0, err)
        self.assertIn("起床", out, "预演也要照常产出投递文案")
        self.assertEqual(self.snapshot(), before, "dry-run 改了真实工作区的文件")
        self.assertEqual(self.window("wake")["state"], "pending")
        self.assertEqual(self.window("wake")["fireCount"], 0)
        self.assertFalse((self.ws / "state" / "heartbeat.json").exists(), "心跳被真实写入了")

    def test_dry_run_previews_missed_without_archiving(self):
        """过期窗口：只预览 missed，不把真实账本标成 missed。"""
        rc, _, err = self.cli("plan", now="2026-11-10T06:00:00+08:00")
        self.assertEqual(rc, 0, err)
        before = self.snapshot()

        rc, out, err = self.cli("due", "--dry-run", now="2026-11-10T08:30:00+08:00")
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, "", "过期窗口不产生投递文案")
        self.assertIn("missed", err, "预演要把「会标 missed」这件事说在 stderr")
        self.assertEqual(self.window("wake")["state"], "pending", "预演把真实账本标成 missed 了")
        self.assertEqual(self.snapshot(), before)

    def test_dry_run_rebuilds_stale_plan_only_in_temp(self):
        """账本缺失（跨日第一轮）：临时快照里补建今天的 plan，真实目录一份也不落。"""
        before = self.snapshot()
        rc, out, err = self.cli("due", "--dry-run", now="2026-11-10T07:00:00+08:00")
        self.assertEqual(rc, 0, err)
        self.assertIn("起床", out, "预演的补建 plan 之后仍要照常判命中")
        self.assertEqual(self.snapshot(), before, "预演补建的 plan 落到真实工作区了")
        self.assertEqual(self.state(), {})

    def test_dry_run_with_corrupt_ledger_still_writes_nothing(self):
        """账本损坏时预演照样不写，且诊断里不出现临时目录。"""
        bad = self.ws / "state" / "alarms.json"
        bad.write_text("{ 这不是 JSON", encoding="utf-8")
        before = self.snapshot()

        rc, out, err = self.cli("due", "--dry-run", now="2026-11-10T07:00:00+08:00")
        self.assertEqual(rc, 3, err)
        self.assertEqual(out, "")
        self.assertIn("校验失败", err)
        self.assertIn("alarms.json", err, "诊断要指向真实账本文件")
        self.assertNotIn("rtc-dryrun-", err, "诊断里出现了临时目录")
        self.assertEqual(self.snapshot(), before, "账本坏掉时预演仍写了真实文件")

    def test_due_without_dry_run_still_writes(self):
        """对照组：不带 --dry-run 的 `due --now` 行为一字不变。"""
        rc, _, err = self.cli("plan", now="2026-11-10T06:00:00+08:00")
        self.assertEqual(rc, 0, err)
        rev_before = self.state()["rev"]

        rc, out, err = self.cli("due", now="2026-11-10T07:00:00+08:00")
        self.assertEqual(rc, 0, err)
        self.assertIn("起床", out)
        self.assertEqual(self.window("wake")["state"], "ringing")
        self.assertEqual(self.window("wake")["fireCount"], 1)
        self.assertGreater(self.state()["rev"], rev_before)
        self.assertTrue((self.ws / "state" / "heartbeat.json").exists(), "真实 due 必须写心跳")


if __name__ == "__main__":
    unittest.main(verbosity=2)
