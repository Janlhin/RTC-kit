#!/usr/bin/env python3
"""备份冗余回归测试：cloud/nas 可选异地层。

运行：
    python code/tests/test_backup_layers.py
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "code"))
import rtc_archive as archive  # noqa: E402
import rtc_core as core  # noqa: E402


class BackupLayerCase(unittest.TestCase):
    def setUp(self):
        self.ws = Path(tempfile.mkdtemp(prefix="rtc-bkl-"))
        (self.ws / "rules").mkdir()
        (self.ws / "state").mkdir()
        self.old_ws = getattr(core, "WORKSPACE", None)
        core.WORKSPACE = self.ws

    def tearDown(self):
        if self.old_ws is not None:
            core.WORKSPACE = self.old_ws
        shutil.rmtree(self.ws, ignore_errors=True)

    def write_cfg(self, data):
        (self.ws / "rules" / "backup.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def test_legacy_targets_only(self):
        """老格式 targets 数组照常工作。"""
        self.write_cfg({"targets": ["D:/bk", "E:/bk"], "keep": 30})
        targets, keep = archive.backup_config()
        self.assertEqual(targets, [Path("D:/bk"), Path("E:/bk")])
        self.assertEqual(keep, 30)

    def test_cloud_and_nas_added(self):
        """cloud/nas 填了就加入目标列表。"""
        self.write_cfg(
            {
                "targets": ["D:/bk"],
                "cloud": "C:/Users/me/OneDrive/RTC",
                "nas": "//nas/share/RTC",
                "keep": 30,
            }
        )
        targets, _ = archive.backup_config()
        self.assertIn(Path("D:/bk"), targets)
        self.assertIn(Path("C:/Users/me/OneDrive/RTC"), targets)
        self.assertTrue(any("nas" in str(p).lower() for p in targets))

    def test_empty_layers_skipped(self):
        """cloud/nas 为 null 或空串时跳过，不报错。"""
        self.write_cfg({"targets": ["D:/bk"], "cloud": None, "nas": "", "keep": 30})
        targets, _ = archive.backup_config()
        self.assertEqual(targets, [Path("D:/bk")])

    def test_no_duplicate_path(self):
        """同一路径在 targets 和 cloud 都写了，只保留一份。"""
        self.write_cfg({"targets": ["D:/bk"], "cloud": "D:/bk", "keep": 30})
        targets, _ = archive.backup_config()
        self.assertEqual(len(targets), 1)

    def test_no_config_returns_empty(self):
        """没配置文件返回空，不猜盘。"""
        targets, keep = archive.backup_config()
        self.assertEqual(targets, [])
        self.assertGreater(keep, 0)

    def test_archive_includes_l2_truth_and_audit(self):
        """L2 的 .ics / history.db / audit.jsonl / events.json 必须进同一个 zip。

        实机缺口：备份白名单停在旧账本，calendar/ 与 L2 数据一直没被收走；
        本用例把「哪些是真相」钉死在回归里，避免下次再漏。
        """
        calendar = self.ws / "calendar"
        calendar.mkdir()
        (calendar / "2026.ics").write_bytes(b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n")
        (self.ws / "state" / "audit.jsonl").write_text('{"action":"plan","target":"-"}\n', encoding="utf-8")
        (self.ws / "state" / "events.json").write_text('{"events":[]}\n', encoding="utf-8")

        history = self.ws / "state" / "history.db"
        con = sqlite3.connect(history)
        self.addCleanup(con.close)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA wal_autocheckpoint=0")
        con.execute("CREATE TABLE probe (value TEXT)")
        con.execute("INSERT INTO probe VALUES ('wal-only')")
        con.commit()
        self.assertTrue(Path(str(history) + "-wal").exists(), "测试前提：WAL 里必须还有未 checkpoint 的数据")

        target = Path(tempfile.mkdtemp(prefix="rtc-bk-"))
        self.addCleanup(shutil.rmtree, target, True)
        written, existing, errors = archive.backup_now([target], 30, "2026-12-05")
        self.assertEqual(errors, [])
        self.assertEqual(len(written), 1)
        self.assertEqual(existing, [])

        with zipfile.ZipFile(written[0]) as z:
            names = set(z.namelist())
            for rel in (
                "calendar/2026.ics",
                "state/history.db",
                "state/audit.jsonl",
                "state/events.json",
            ):
                self.assertIn(rel, names, f"{rel} 不在备份里")
            snapshot = target / "history.snapshot.db"
            snapshot.write_bytes(z.read("state/history.db"))

        # 不是只把主文件塞进去：WAL 里那条也要在快照里读得到。
        restored = sqlite3.connect(snapshot)
        try:
            value = restored.execute("SELECT value FROM probe").fetchone()[0]
        finally:
            restored.close()
        self.assertEqual(value, "wal-only")


if __name__ == "__main__":
    unittest.main()
