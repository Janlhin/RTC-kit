#!/usr/bin/env python3
"""install.py 的接地契约。

装出来的技能文本必须是「可直接照着跑」的：

- 路径类占位符（`{{CODE_DIR}}` / `{{WORKSPACE_DIR}}` / `{{STATE_DIR}}` / `{{RULES_DIR}}`）全部填死；
- Windows 上不留混斜线路径（`C:\\x\\scripts/rtc.py` 这类）；
- 仓库里的技能**全部**装上（只装一个等于让模型手上只有一份能用的说明书）；
- 用户填的占位符（`{{DATE_COMPACT}}` 之类）安装器不猜，只提示。
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from argparse import Namespace
from datetime import datetime
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
import install  # noqa: E402


class TestSubstituteSkill(unittest.TestCase):
    def setUp(self):
        base = Path(tempfile.mkdtemp(prefix="rtc-ins-"))
        self.code = base / "scripts"
        self.ws = base / "ws"

    def test_path_placeholders_all_filled(self):
        for key in ("{{CODE_DIR}}", "{{WORKSPACE_DIR}}", "{{STATE_DIR}}", "{{RULES_DIR}}"):
            out = install.substitute_skill(key, self.code, self.ws)
            self.assertEqual(install.remaining_placeholders(out), [], f"{key} 未被填死")

    def test_no_mixed_separators(self):
        out = install.substitute_skill(
            "python {{CODE_DIR}}/rtc.py --workspace {{WORKSPACE_DIR}} ack", self.code, self.ws
        )
        # 「混斜线」= 出现了非本平台分隔符；POSIX 上 / 本来就是对的，不能反过来断言
        wrong = "/" if os.sep == "\\" else "\\"
        self.assertNotIn(str(self.code) + wrong, out, "拼出了混斜线路径")
        self.assertNotIn(str(self.ws) + wrong, out)
        self.assertIn(str(self.code) + os.sep + "rtc.py", out)

    def test_user_fill_placeholders_are_only_reported(self):
        out = install.substitute_skill("td-{{DATE_COMPACT}}-a", self.code, self.ws)
        self.assertEqual(
            install.remaining_placeholders(out), ["{{DATE_COMPACT}}"], "安装器不该替用户猜日期这类值"
        )


class TestInstallRun(unittest.TestCase):
    def setUp(self):
        # 安装器默认会挑 D:/E: 当备份盘；单测里必须隔离，不能往真实盘写。
        self._drive_patch = mock.patch.object(install, "backup_targets_for", return_value=[])
        self._drive_patch.start()
        self.addCleanup(self._drive_patch.stop)

    def test_rejects_bad_tz_offset(self):
        """--tz-offset 必须形如 ±HH:MM 且在 ±14:00 内，坏值在写任何文件前拒绝。"""
        base = Path(tempfile.mkdtemp(prefix="rtc-badtz-"))
        for bad in ("8:00", "+8:00", "+15:00", "+14:30", "+08:60", "0800"):
            with self.subTest(bad=bad):
                args = Namespace(
                    workspace=str(base / "ws"),
                    harness_scripts_dir=str(base / "scripts"),
                    harness_skills_dir=str(base / "skills"),
                    code_src=None,
                    tz_offset=bad,
                    dry_run=False,
                    setup_cron=False,
                )
                err = io.StringIO()
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                    rc = install.run(args)
                self.assertEqual(rc, 3, bad)
                self.assertIn("tz-offset", err.getvalue())
        self.assertFalse((base / "ws").exists(), "坏参数不该留下半装的工作区")

    def test_installs_every_skill(self):
        base = Path(tempfile.mkdtemp(prefix="rtc-run-"))
        args = Namespace(
            workspace=str(base / "ws"),
            harness_scripts_dir=str(base / "scripts"),
            harness_skills_dir=str(base / "skills"),
            code_src=None,
            tz_offset="+08:00",
            dry_run=False,
            setup_cron=False,
            no_ics=False,
            no_git=False,
        )
        with contextlib.redirect_stdout(io.StringIO()):
            rc = install.run(args)
        self.assertEqual(rc, 0)

        expected = sorted(p.parent.name for p in (REPO / "skills").glob("*/SKILL.md"))
        written = sorted(p.parent.name for p in (base / "skills" / "rtc").glob("*/SKILL.md"))
        self.assertEqual(written, expected, "仓库里的技能应当全部装上")

        alarm = (base / "skills" / "rtc" / "alarm-clock" / "SKILL.md").read_text(encoding="utf-8")
        self.assertEqual(install.remaining_placeholders(alarm), [], "alarm-clock 不该留任何占位符")
        wrong = "/" if os.sep == "\\" else "\\"
        self.assertNotIn(str(base / "scripts") + wrong, alarm, "装出来的技能里不该有混斜线路径")

        routine = base / "ws" / "rules" / "routines.json"
        self.assertTrue(routine.is_file(), "工作区应当有可运行的初始 routines.json")

    def test_copies_every_code_module(self):
        """拷贝清单不能手写：新增模块必须自动跟上。

        `rtc_ics.py` 就漏过一次——仓库里有、测试里过、装到宿主却没有，
        宿主的 `ics` 命令直接不存在。清单改成按 `code/*.py` 枚举之后，
        这个断言就是那次的回归测试。
        """
        base = Path(tempfile.mkdtemp(prefix="rtc-mod-"))
        args = Namespace(
            workspace=str(base / "ws"),
            harness_scripts_dir=str(base / "scripts"),
            harness_skills_dir=str(base / "skills"),
            code_src=None,
            tz_offset="+08:00",
            dry_run=False,
            setup_cron=False,
            no_ics=False,
            no_git=False,
        )
        with contextlib.redirect_stdout(io.StringIO()):
            rc = install.run(args)
        self.assertEqual(rc, 0)

        expected = sorted([p.name for p in (REPO / "code").glob("*.py")] + ["metrics.mjs"])
        landed = sorted(p.name for p in (base / "scripts").glob("*") if p.is_file())
        self.assertEqual(landed, expected, "code/ 下的每个模块都该进宿主的 scripts 目录")

    def test_skills_are_nested_under_category(self):
        """D-01：宿主按父目录识别技能；平铺写等于装上了却看不见。"""
        base = Path(tempfile.mkdtemp(prefix="rtc-cat-"))
        args = Namespace(
            workspace=str(base / "ws"),
            harness_scripts_dir=str(base / "scripts"),
            harness_skills_dir=str(base / "skills"),
            code_src=None,
            tz_offset="+08:00",
            dry_run=False,
            setup_cron=False,
            no_ics=False,
            no_git=False,
        )
        with contextlib.redirect_stdout(io.StringIO()):
            install.run(args)
        self.assertTrue(
            (base / "skills" / "rtc" / "alarm-clock" / "SKILL.md").is_file(),
            "技能必须落在 skills/<类别>/<技能>/ 下",
        )
        self.assertFalse((base / "skills" / "alarm-clock").exists(), "不该再平铺一份到 skills/<技能>/")

    def test_guard_covers_timetable_not_just_ledger(self):
        """#81：守则只封 alarms.json，等于门卫只拦后门、前门大敞。

        事故形态：模型看到「禁止手改 alarms.json」，反推出 routines.json 可以手改，
        于是把日期拼进 `--start`，三条提醒静默失效。部署版文本必须两扇门都封。
        """
        base = Path(tempfile.mkdtemp(prefix="rtc-guard-"))
        args = Namespace(
            workspace=str(base / "ws"),
            harness_scripts_dir=str(base / "scripts"),
            harness_skills_dir=str(base / "skills"),
            code_src=None,
            tz_offset="+08:00",
            dry_run=False,
            setup_cron=False,
            no_ics=False,
            no_git=False,
        )
        with contextlib.redirect_stdout(io.StringIO()):
            rc = install.run(args)
        self.assertEqual(rc, 0)

        alarm = (base / "skills" / "rtc" / "alarm-clock" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("rules/routines.json", alarm, "部署版技能必须封住时刻表")
        self.assertIn("不要自己拼 JSON", alarm, "命令表达不了时要停下来问，不是自己补文件")

        agents = (base / "ws" / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("rules/routines.json", agents, "AGENTS.md 红线也要封时刻表")
        self.assertIn("命令覆盖不到", agents, "缺参数的正向规则要装到工作区里")

    def test_flat_layout_is_opt_in(self):
        base = Path(tempfile.mkdtemp(prefix="rtc-flat-"))
        args = Namespace(
            workspace=str(base / "ws"),
            harness_scripts_dir=str(base / "scripts"),
            harness_skills_dir=str(base / "skills"),
            code_src=None,
            tz_offset="+08:00",
            dry_run=False,
            setup_cron=False,
            skills_category="",
        )
        with contextlib.redirect_stdout(io.StringIO()):
            install.run(args)
        self.assertTrue(
            (base / "skills" / "alarm-clock" / "SKILL.md").is_file(),
            "skills_category 为空时应当平铺（给非 Hermes 宿主留的路）",
        )


class TestTimezoneInit(unittest.TestCase):
    """#177：初始化时探测本机时区、请用户确认、校验 tzdata。

    口径：探测是建议、确认是权力；探测失败不静默套 +08:00；非交互安装不能挂住
    CI / 宿主；落盘只写 IANA 名（`tzOffset` 只作旧格式兼容）。
    """

    def setUp(self):
        # 安装器默认会挑 D:/E: 当备份盘；单测里必须隔离，不能往真实盘写。
        self._drive_patch = mock.patch.object(install, "backup_targets_for", return_value=[])
        self._drive_patch.start()
        self.addCleanup(self._drive_patch.stop)

    def _choose(self, **kw):
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            result, error = install.choose_timezone(**kw)
        return result, error, out.getvalue() + err.getvalue()

    def test_detect_prefers_tz_env(self):
        with mock.patch.dict(os.environ, {"TZ": "America/New_York"}):
            name, source = install.detect_timezone()
        self.assertEqual(name, "America/New_York")
        self.assertIn("TZ", source)

    def test_detect_failure_returns_no_name_and_says_so(self):
        """容器 / 读不到系统时区时：不猜 IANA 名，说明里带当前偏移供人判断。"""
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TZ", None)
            with mock.patch.object(install, "_iana_from_system", return_value=(None, "")):
                name, note = install.detect_timezone()
        self.assertIsNone(name, "探测不到时不能假装知道 IANA 名")
        self.assertIn("偏移", note)

    def test_enter_accepts_detected_value(self):
        result, error, out = self._choose(
            detected=("Asia/Tokyo", "测试来源"), allow_prompt=True, prompt=lambda _: ""
        )
        self.assertIsNone(error, error)
        assert result is not None
        self.assertEqual(result["timezone"], "Asia/Tokyo")
        self.assertEqual(result["source"], "detected")
        self.assertIn("Asia/Tokyo", out, "确认提示里必须打印探测值")

    def test_user_choice_overrides_detection_and_is_marked_manual(self):
        result, error, _ = self._choose(
            detected=("Asia/Tokyo", "测试来源"), allow_prompt=True, prompt=lambda _: "America/New_York"
        )
        self.assertIsNone(error, error)
        assert result is not None
        self.assertEqual(result["timezone"], "America/New_York")
        self.assertEqual(result["source"], "manual", "用户选择与探测不同的必须标手动设定")
        self.assertEqual(result["tzOffset"], "-05:00", "tzOffset 要按所选时区算，供旧格式回退")

    def test_non_interactive_uses_detected_without_asking(self):
        def boom(_prompt: str) -> str:
            raise AssertionError("非交互安装不许提问——会把 CI / 宿主挂住")

        result, error, _ = self._choose(detected=("Asia/Tokyo", "测试来源"), allow_prompt=False, prompt=boom)
        self.assertIsNone(error, error)
        assert result is not None
        self.assertEqual(result["timezone"], "Asia/Tokyo")
        self.assertEqual(result["source"], "detected")

    def test_non_interactive_without_detection_uses_default_but_flags_it(self):
        result, error, _ = self._choose(detected=(None, "读不到"), allow_prompt=False)
        self.assertIsNone(error, error)
        assert result is not None
        self.assertEqual(result["timezone"], install.DEFAULT_TZ)
        self.assertEqual(result["source"], "default")
        self.assertEqual(result["note"], "读不到")

    def test_explicit_timezone_wins(self):
        result, error, _ = self._choose(
            explicit="America/New_York", detected=("Asia/Shanghai", "测试来源"), allow_prompt=True
        )
        self.assertIsNone(error, error)
        assert result is not None
        self.assertEqual(result["timezone"], "America/New_York")
        self.assertEqual(result["source"], "manual")

    def _run(self, base: Path, **over):
        fields = {
            "workspace": str(base / "ws"),
            "harness_scripts_dir": str(base / "scripts"),
            "harness_skills_dir": str(base / "skills"),
            "code_src": None,
            "tz_offset": None,
            "dry_run": False,
            "setup_cron": False,
            "no_ics": True,
            "no_git": True,
        }
        fields.update(over)
        args = Namespace(**fields)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = install.run(args)
        return rc, out.getvalue() + err.getvalue()

    def test_run_writes_iana_name_and_source(self):
        base = Path(tempfile.mkdtemp(prefix="rtc-tzinit-"))
        rc, out = self._run(base, timezone="America/New_York", yes=True)
        self.assertEqual(rc, 0, out)
        data = json.loads((base / "ws" / "rules" / "routines.json").read_text(encoding="utf-8"))
        self.assertEqual(data["timezone"], "America/New_York")
        self.assertEqual(data["timezoneSource"], "manual")
        self.assertRegex(data["tzOffset"], r"^[+-]\d{2}:\d{2}$", "旧格式字段要继续写，便于回退")

    def test_run_rejects_unknown_iana_before_writing(self):
        base = Path(tempfile.mkdtemp(prefix="rtc-tzbad-"))
        rc, out = self._run(base, timezone="Mars/Olympus", yes=True)
        self.assertEqual(rc, 4, out)
        self.assertIn("Mars/Olympus", out)
        self.assertFalse((base / "ws").exists(), "非法时区不该留下半装的工作区")

    def test_missing_tzdata_refuses_to_install(self):
        """缺 tzdata 时宁可装不上：带病安装等于全程静默走固定偏移（#177 核心）。"""
        base = Path(tempfile.mkdtemp(prefix="rtc-notz-"))

        def no_zone(_name: str) -> object:
            raise install.ZoneInfoNotFoundError("no tzdata")

        with mock.patch.object(install, "ZoneInfo", side_effect=no_zone):
            rc, out = self._run(base, yes=True)
        self.assertNotEqual(rc, 0, "缺 tzdata 必须拒绝继续")
        self.assertIn("pip install tzdata", out)
        self.assertFalse((base / "ws").exists(), "拒绝继续时不该写工作区")

    def test_dry_run_does_not_write(self):
        base = Path(tempfile.mkdtemp(prefix="rtc-tzdry-"))
        rc, out = self._run(base, dry_run=True)
        self.assertEqual(rc, 0, out)
        self.assertFalse((base / "ws").exists(), "--dry-run 不该写任何文件")
        self.assertIn("时区", out, "--dry-run 也要把选定/探测到的时区打出来")


class TestScaffoldWorkspace(unittest.TestCase):
    """装完就得是一个「能跑」的工作区，而不是让用户面对空白模板。"""

    def setUp(self):
        # 单测跑在开发者真实机器上：绝不因为「默认备份」往 D:/E: 写测试文件。
        # 需要第二块盘的用例自己再 patch 一个假目标。
        self._drive_patch = mock.patch.object(install, "backup_targets_for", return_value=[])
        self._drive_patch.start()
        self.addCleanup(self._drive_patch.stop)

    def _base(self):
        base = Path(tempfile.mkdtemp(prefix="rtc-scaf-"))
        self.base = base
        return Namespace(
            workspace=str(base / "ws"),
            harness_scripts_dir=str(base / "scripts"),
            harness_skills_dir=str(base / "skills"),
            code_src=None,
            tz_offset="+08:00",
            dry_run=False,
            setup_cron=False,
            no_ics=False,
            no_git=False,
        )

    def _run(self, args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = install.run(args)
        self.assertEqual(rc, 0)
        return out.getvalue()

    def test_creates_a_runnable_workspace(self):
        args = self._base()
        self._run(args)
        ws = Path(args.workspace)

        routine = ws / "rules" / "routines.json"
        data = json.loads(routine.read_text(encoding="utf-8"))
        self.assertEqual(len(data["alarmWindows"]), 4, "开箱默认时刻表要有内容，不是空白示例")

        backup = ws / "rules" / "backup.json"
        self.assertTrue(backup.is_file(), "备份配置要装好，否则每日备份永远不跑")
        cfg = json.loads(backup.read_text(encoding="utf-8"))
        self.assertEqual(cfg["keep"], 30)
        self.assertEqual(cfg["zipEveryDays"], 7, "默认应每周打一份完整 zip 冷备")
        self.assertIsInstance(cfg["targets"], list)
        # 目标里不能出现源盘自己的盘符（同盘不算备份）
        src = ws.drive.upper()
        for t in cfg["targets"]:
            self.assertNotEqual(Path(t).drive.upper(), src, f"{t} 落在源盘上，不算多盘备份")

        for rel in ("AGENTS.md", "tasks.md", "errors.md"):
            path = ws / rel
            self.assertTrue(path.is_file(), f"工作区缺 {rel}")
            self.assertTrue(path.read_text(encoding="utf-8").strip(), f"{rel} 是空的")
        agents = (ws / "AGENTS.md").read_text(encoding="utf-8")
        self.assertEqual(install.remaining_placeholders(agents), [], "AGENTS.md 里的路径占位符应当被填死")

        # 默认数据层：ICS 必须在安装时就迁好，不是等用户再记一条命令。
        ics_files = list((ws / "calendar").glob("*.ics"))
        self.assertTrue(ics_files, "默认安装没有生成 calendar/*.ics")
        self.assertTrue((ws / "state" / "events.json").is_file(), "迁移后没有影子账本")

    def test_default_git_mirror_is_configured(self):
        """有第二块盘时，默认就写本地 Git 镜像；没有远端也不该假装 push。"""
        args = self._base()
        fake_target = str(Path(args.workspace).parent / "D-drive" / "RTC-Backup")
        with mock.patch.object(install, "backup_targets_for", return_value=[fake_target]):
            self._run(args)
        cfg = json.loads((Path(args.workspace) / "rules" / "backup.json").read_text(encoding="utf-8"))
        git = cfg["git"]
        self.assertTrue(git["dir"].endswith("Hermes_RTC_Backup"), git)
        self.assertEqual(git["remotes"], [], "默认只做本地镜像，不能假装有异地远端")

    def test_no_ics_and_no_git_are_opt_out(self):
        args = self._base()
        args.no_ics = True
        args.no_git = True
        self._run(args)
        ws = Path(args.workspace)
        self.assertFalse((ws / "calendar").exists(), "--no-ics 仍生成了 calendar/")
        cfg = json.loads((ws / "rules" / "backup.json").read_text(encoding="utf-8"))
        self.assertNotIn("git", cfg, "--no-git 仍写了 git 段")

    def test_old_backup_config_gets_git_backfilled(self):
        """老安装器的 backup.json 没有 git 段，重装时要补上，但不能动用户已有值。"""
        base = Path(self._base().workspace).parent
        ws = base / "ws"
        (ws / "rules").mkdir(parents=True)
        old = {"targets": [str(base / "E-drive" / "RTC-Backup")], "keep": 7, "cloud": None}
        (ws / "rules" / "backup.json").write_text(json.dumps(old), encoding="utf-8")
        with mock.patch.object(install, "backup_targets_for", return_value=old["targets"]):
            added = install.ensure_backup_defaults(ws, dry_run=False, no_git=False)
        cfg = json.loads((ws / "rules" / "backup.json").read_text(encoding="utf-8"))
        self.assertIn("git", added)
        self.assertEqual(cfg["keep"], 7, "补默认层不能改用户已有的 keep")
        self.assertEqual(cfg["targets"], old["targets"], "补默认层不能改用户已有的 targets")
        self.assertEqual(cfg["zipEveryDays"], 7, "老配置要补上 zip 冷备间隔")
        self.assertTrue(cfg["git"]["dir"].endswith("Hermes_RTC_Backup"), cfg)

    def test_default_routine_actually_plans(self):
        args = self._base()
        self._run(args)
        ws = Path(args.workspace)
        proc = subprocess.run(
            [sys.executable, str(self.base / "scripts" / "rtc.py"), "--workspace", str(ws), "plan"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        self.assertEqual(proc.returncode, 0, f"plan 失败：{proc.stderr[-400:]}")
        alarms = json.loads((ws / "state" / "alarms.json").read_text(encoding="utf-8"))
        self.assertEqual(len(alarms["windows"]), 4, "默认时刻表应能生成 4 个今天的窗口")

    def test_rerun_keeps_user_data(self):
        args = self._base()
        self._run(args)
        ws = Path(args.workspace)
        routine = ws / "rules" / "routines.json"
        mine = json.loads(routine.read_text(encoding="utf-8"))
        mine["alarmWindows"][0]["start"] = "07:30"
        routine.write_text(json.dumps(mine, ensure_ascii=False), encoding="utf-8")
        tasks = ws / "tasks.md"
        tasks.write_text(tasks.read_text(encoding="utf-8") + "\n- [ ] 我的任务\n", encoding="utf-8")

        out = self._run(Namespace(**vars(args)))
        self.assertIn("已存在，跳过", out)
        self.assertEqual(
            json.loads(routine.read_text(encoding="utf-8"))["alarmWindows"][0]["start"],
            "07:30",
            "重装把用户改过的时刻表覆盖了",
        )
        self.assertIn("我的任务", tasks.read_text(encoding="utf-8"), "重装把用户的任务清掉了")

    def test_force_overwrites_on_purpose(self):
        args = self._base()
        self._run(args)
        routine = Path(args.workspace) / "rules" / "routines.json"
        mine = json.loads(routine.read_text(encoding="utf-8"))
        mine["alarmWindows"][0]["start"] = "07:30"
        routine.write_text(json.dumps(mine, ensure_ascii=False), encoding="utf-8")

        args.force = True
        self._run(args)
        self.assertEqual(
            json.loads(routine.read_text(encoding="utf-8"))["alarmWindows"][0]["start"],
            install.default_routine()["alarmWindows"][0]["start"],
            "--force 应当明确地重建默认时刻表",
        )

    def test_dry_run_touches_nothing(self):
        args = self._base()
        args.dry_run = True
        self._run(args)
        self.assertFalse(
            (Path(args.workspace) / "rules" / "routines.json").exists(), "--dry-run 不该写任何文件"
        )


class TestSmoke(unittest.TestCase):
    def test_target_is_two_minutes_later(self):
        now = datetime(2026, 11, 16, 23, 58)
        self.assertEqual(install.smoke_target(now), "00:00", "跨零点也要算对")
        self.assertEqual(install.smoke_target(datetime(2026, 11, 16, 9, 3)), "09:05")

    def test_window_is_wide_enough_for_a_tick(self):
        # 每 5 分钟一跳，窗口只要 >= 4 分钟就必然盖住至少一跳
        self.assertGreaterEqual(install.SMOKE_WINDOW_MIN, 4)

    def test_smoke_without_scripts_fails_loudly(self):
        base = Path(tempfile.mkdtemp(prefix="rtc-smoke-"))
        rc = install.run_smoke(base / "nope", base / "ws", wait_sec=1)
        self.assertEqual(rc, 2, "脚本缺失时应当明确失败，而不是假装通过")


class TestConsoleEncoding(unittest.TestCase):
    """CI 的 Windows runner 控制台是 cp1252：打印中文不能把安装器打死。"""

    def test_dry_run_survives_non_utf8_console(self):
        env = dict(os.environ, PYTHONIOENCODING="cp1252")
        proc = subprocess.run(
            [
                sys.executable,
                str(REPO / "install.py"),
                "--workspace",
                str(Path(tempfile.mkdtemp(prefix="rtc-enc-"))) + os.sep + "ws",
                "--dry-run",
            ],
            env=env,
            capture_output=True,
            text=True,
            errors="replace",
        )
        self.assertEqual(proc.returncode, 0, f"cp1252 控制台下安装器崩了：{(proc.stderr or '')[-400:]}")


class TestSmokeTimetableGate(unittest.TestCase):
    """表里没有日常窗口时，install --smoke 必须判失败，而不是给一个绿灯。

    实机上出现过：时刻表被清成只剩一次性提醒，用户装完跑自检，一条提醒
    顺利到手，于是以为「好了」——第二天什么都没响。
    """

    def _ws(self, windows):
        base = Path(tempfile.mkdtemp(prefix="rtc-gate-"))
        ws = base / "ws"
        (ws / "rules").mkdir(parents=True)
        (ws / "rules" / "routines.json").write_text(
            json.dumps({"alarmWindows": windows}, ensure_ascii=False), encoding="utf-8"
        )
        return ws

    def test_summary_counts(self):
        routine = {
            "alarmWindows": [
                {"id": "wake", "label": "起床", "start": "07:00", "end": "07:24"},
                {"id": "once-1300", "label": "出门", "start": "13:00", "end": "13:04", "oneOff": True},
            ]
        }
        self.assertEqual(install.timetable_summary(routine), {"total": 2, "recurring": 1, "oneOff": 1})

    def test_blocks_when_only_one_off(self):
        ws = self._ws(
            [{"id": "once-1300", "label": "出门", "start": "13:00", "end": "13:04", "oneOff": True}]
        )
        self.assertIn("没有日常窗口", install.smoke_blocked_reason(ws) or "")

    def test_passes_when_recurring_present(self):
        ws = self._ws([{"id": "wake", "label": "起床", "start": "07:00", "end": "07:04"}])
        self.assertIsNone(install.smoke_blocked_reason(ws))

    def test_blocks_when_routine_missing(self):
        ws = Path(tempfile.mkdtemp(prefix="rtc-gate2-"))
        self.assertIn("找不到", install.smoke_blocked_reason(ws) or "")


if __name__ == "__main__":
    unittest.main()
