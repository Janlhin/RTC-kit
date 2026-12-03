#!/usr/bin/env python3
"""渠道 adapter 聚焦测试：注册表、dry-run 落盘、禁用不调用、占位未接入。

只跑本文件：python -m unittest discover -s code/tests -p "test_channel.py" -v
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "code"))

import rtc_channel as channel  # noqa: E402


class SpyAdapter:
    """假 adapter：记录 send 调用，用来证明禁用时根本没调到。"""

    def __init__(self, name: str = "spy") -> None:
        self.name = name
        self.calls: list[tuple[str, str, str]] = []

    def send(self, message: str, target: str, *, window: str = "") -> channel.DeliveryResult:
        self.calls.append((message, target, window))
        return channel.DeliveryResult(ok=True, channel=self.name, target=target)

    def receive(self, *, since: str = "") -> list[dict[str, Any]]:
        return []

    def describe(self) -> channel.ChannelInfo:
        return channel.ChannelInfo(name=self.name, status="ready", note="测试用 spy")


class TestRegistry(unittest.TestCase):
    def test_register_get_and_describe_all_sorted(self):
        registry = channel.ChannelRegistry()
        registry.register(SpyAdapter("zeta"))
        registry.register(SpyAdapter("alpha"))
        self.assertIsInstance(registry.get("zeta"), SpyAdapter)
        self.assertEqual([info.name for info in registry.describe_all()], ["alpha", "zeta"])

    def test_disabled_channel_never_calls_adapter(self):
        spy = SpyAdapter("spy")
        registry = channel.ChannelRegistry({"spy": {"enabled": False, "target": "T"}})
        registry.register(spy)
        result = registry.dispatch("spy", "hi", window="w")
        self.assertTrue(result.skipped)
        self.assertFalse(result.ok)
        self.assertIn("未启用", result.detail)
        self.assertEqual(spy.calls, [])

    def test_enabled_channel_uses_configured_target(self):
        spy = SpyAdapter("spy")
        registry = channel.ChannelRegistry({"spy": {"enabled": True, "target": "T"}})
        registry.register(spy)
        result = registry.dispatch("spy", "hi", window="w")
        self.assertTrue(result.ok)
        self.assertFalse(result.skipped)
        self.assertEqual(spy.calls, [("hi", "T", "w")])

    def test_explicit_target_overrides_config(self):
        spy = SpyAdapter("spy")
        registry = channel.ChannelRegistry({"spy": {"enabled": True, "target": "T"}})
        registry.register(spy)
        registry.dispatch("spy", "hi", target="explicit")
        self.assertEqual(spy.calls, [("hi", "explicit", "")])

    def test_register_enabled_override(self):
        registry = channel.ChannelRegistry({"spy": {"enabled": False}})
        registry.register(SpyAdapter(), enabled=True)
        self.assertTrue(registry.is_enabled("spy"))

    def test_unknown_channel_raises_with_known_list(self):
        registry = channel.ChannelRegistry()
        registry.register(SpyAdapter("spy"))
        with self.assertRaises(KeyError) as caught:
            registry.get("nope")
        self.assertIn("未注册", str(caught.exception))
        self.assertIn("spy", str(caught.exception))


class TestDryRun(unittest.TestCase):
    def test_send_writes_local_outbox_and_never_claims_network(self):
        with tempfile.TemporaryDirectory(prefix="channel-dry-") as tmp:
            workspace = Path(tmp)
            adapter = channel.DryRunAdapter(workspace)
            result = adapter.send("提醒正文", "target-x", window="morning")
            self.assertTrue(result.ok)
            self.assertEqual(result.channel, "dry-run")
            self.assertIn("未外发", result.detail)
            outbox = workspace / "state" / "dry-run" / "outbox.jsonl"
            rows = [json.loads(line) for line in outbox.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["kind"], "outbound")
            self.assertEqual(rows[0]["message"], "提醒正文")
            self.assertEqual(rows[0]["target"], "target-x")
            self.assertEqual(rows[0]["window"], "morning")

    def test_receive_reads_only_inbound_after_since(self):
        with tempfile.TemporaryDirectory(prefix="channel-dry-") as tmp:
            adapter = channel.DryRunAdapter(Path(tmp))
            self.assertEqual(adapter.receive(), [])
            adapter.send("outbound", "t")
            adapter.record_inbound("in-1", sender="alice")
            adapter.record_inbound("in-2", sender="bob")
            self.assertEqual([row["message"] for row in adapter.receive()], ["in-1", "in-2"])
            self.assertEqual(adapter.receive(since="9999-01-01T00:00:00"), [])

    def test_describe_marks_dry_run_and_undecided_priority(self):
        info = channel.DryRunAdapter(Path(".")).describe()
        self.assertEqual(info.status, "dry-run")
        self.assertEqual(info.priority, "undecided")


class TestPlaceholders(unittest.TestCase):
    def _adapters(self) -> tuple[channel._PlaceholderAdapter, ...]:
        return (channel.DingTalkAdapter(), channel.FeishuAdapter(), channel.QQAdapter())

    def test_placeholders_refuse_send_and_receive(self):
        for adapter in self._adapters():
            with self.subTest(name=adapter.describe().name):
                with self.assertRaises(channel.NotConnectedError) as caught:
                    adapter.send("正文", "target")
                self.assertIn("未接入", str(caught.exception))
                self.assertIn("需", str(caught.exception))
                with self.assertRaises(channel.NotConnectedError):
                    adapter.receive()
                self.assertEqual(adapter.describe().status, "not-connected")

    def test_placeholders_declare_required_config_keys(self):
        expected = {
            "dingtalk": {"webhook", "secret"},
            "feishu": {"appId", "appSecret", "chatId"},
            "qq": {"appId", "appSecret", "openId"},
        }
        for adapter in self._adapters():
            name = adapter.describe().name
            with self.subTest(name=name):
                self.assertTrue(expected[name].issubset(set(adapter.describe().config_keys)))


class TestWeixinILink(unittest.TestCase):
    def test_send_goes_to_sink_only_and_describe_marks_ready(self):
        sink = StringIO()
        adapter = channel.WeixinILinkAdapter(sink=sink)
        result = adapter.send("正文", "wx-target")
        self.assertTrue(result.ok)
        self.assertEqual(sink.getvalue(), "正文\n")
        self.assertIn("stdout", result.detail)
        self.assertEqual(adapter.receive(), [])
        self.assertEqual(adapter.describe().status, "ready")


class TestEnabledParsing(unittest.TestCase):
    """nqble P2 回归：enabled 严格解析，格式错误一律 fail-closed，不启用投递。"""

    def _enabled(self, raw: Any) -> bool:
        with redirect_stderr(StringIO()):
            return channel.ChannelConfig.from_raw(raw).enabled

    def test_string_false_does_not_enable(self):
        # nqble 合成用例：非空字符串 "false" 曾因 bool("false") 为真而启用渠道。
        # "false" 现在是显式白名单值——合法，所以 disabled 且不告警。
        with redirect_stderr(StringIO()) as err:
            config = channel.ChannelConfig.from_raw({"enabled": "false"})
        self.assertIs(config.enabled, False)
        self.assertEqual(err.getvalue(), "")

    def test_real_bools_pass_through(self):
        self.assertIs(self._enabled({"enabled": True}), True)
        self.assertIs(self._enabled({"enabled": False}), False)

    def test_whitelisted_strings_case_insensitive(self):
        cases = (
            ("true", True),
            ("TRUE", True),
            ("Yes", True),
            (" 1 ", True),
            ("false", False),
            ("False", False),
            ("0", False),
            ("no", False),
            (" NO ", False),
        )
        for value, expected in cases:
            with self.subTest(value=value):
                self.assertIs(self._enabled({"enabled": value}), expected)

    def test_malformed_values_fail_closed(self):
        for value in (1, 0, -1, None, [], {}, "maybe", ["true"]):
            with self.subTest(value=value):
                self.assertIs(self._enabled({"enabled": value}), False)

    def test_missing_enabled_is_disabled_without_warning(self):
        with redirect_stderr(StringIO()) as err:
            self.assertIs(channel.ChannelConfig.from_raw({}).enabled, False)
        self.assertEqual(err.getvalue(), "")

    def test_warning_does_not_echo_sensitive_value(self):
        secret = "super-secret-token"
        with redirect_stderr(StringIO()) as err:
            self.assertIs(channel.ChannelConfig.from_raw({"enabled": secret}).enabled, False)
        text = err.getvalue()
        self.assertNotIn(secret, text)
        self.assertIn("str", text)  # 只留类型诊断

    def test_registry_stays_disabled_on_malformed_value(self):
        spy = SpyAdapter("spy")
        with redirect_stderr(StringIO()) as err:
            registry = channel.ChannelRegistry({"spy": {"enabled": "maybe", "target": "T"}})
        registry.register(spy)
        self.assertFalse(registry.is_enabled("spy"))
        self.assertTrue(registry.dispatch("spy", "hi").skipped)
        self.assertEqual(spy.calls, [])
        self.assertIn("channel[spy]", err.getvalue())

    def test_registry_stays_disabled_on_nqble_value(self):
        spy = SpyAdapter("spy")
        registry = channel.ChannelRegistry({"spy": {"enabled": "false", "target": "T"}})
        registry.register(spy)
        self.assertFalse(registry.is_enabled("spy"))
        self.assertTrue(registry.dispatch("spy", "hi").skipped)
        self.assertEqual(spy.calls, [])


class TestConfig(unittest.TestCase):
    def test_missing_config_uses_default_and_returns_isolated_copy(self):
        with tempfile.TemporaryDirectory(prefix="channel-cfg-") as tmp:
            config = channel.load_config(Path(tmp))
            self.assertTrue(config["channels"]["dry-run"]["enabled"])
            self.assertFalse(config["channels"]["qq"]["enabled"])
            config["channels"]["qq"]["enabled"] = True
            self.assertFalse(channel.DEFAULT_CONFIG["channels"]["qq"]["enabled"])

    def test_bad_config_shape_raises(self):
        with tempfile.TemporaryDirectory(prefix="channel-cfg-") as tmp:
            path = Path(tmp) / "rules" / "channels.json"
            path.parent.mkdir(parents=True)
            path.write_text('{"bad": 1}', encoding="utf-8")
            with self.assertRaises(ValueError):
                channel.load_config(Path(tmp))

    def test_build_registry_reads_workspace_config(self):
        with tempfile.TemporaryDirectory(prefix="channel-cfg-") as tmp:
            workspace = Path(tmp)
            path = workspace / "rules" / "channels.json"
            path.parent.mkdir(parents=True)
            path.write_text(
                json.dumps(
                    {
                        "channels": {
                            "dingtalk": {"enabled": True, "target": "group-1"},
                            "dry-run": {"enabled": False},
                        }
                    }
                ),
                encoding="utf-8",
            )
            registry = channel.build_registry(workspace)
            self.assertTrue(registry.is_enabled("dingtalk"))
            self.assertEqual(registry.target_for("dingtalk"), "group-1")
            self.assertFalse(registry.is_enabled("dry-run"))
            self.assertTrue(registry.dispatch("dry-run", "x").skipped)
            # 启用不等于接入：占位即便 enabled 仍必须拒绝，绝不静默当成已接通。
            with self.assertRaises(channel.NotConnectedError):
                registry.dispatch("dingtalk", "x")

    def test_explicit_config_takes_priority(self):
        with tempfile.TemporaryDirectory(prefix="channel-cfg-") as tmp:
            registry = channel.build_registry(Path(tmp), {"channels": {"qq": {"enabled": True}}})
            self.assertTrue(registry.is_enabled("qq"))


class TestGatewayBridge(unittest.TestCase):
    """薄桥接：对齐 rtc_gateway 的 send(message, channel, config, at) 调用约定。"""

    def test_bridge_covers_all_channels_and_accepts_dry_run(self):
        with tempfile.TemporaryDirectory(prefix="channel-gw-") as tmp:
            adapters = channel.gateway_adapters(channel.build_registry(Path(tmp)))
            self.assertEqual(list(adapters), ["dingtalk", "dry-run", "feishu", "qq", "weixin-ilink"])
            outcome = adapters["dry-run"].send("正文", "dry-run", None, None)
            self.assertTrue(outcome.accepted)
            self.assertIn("未外发", outcome.detail)

    def test_bridge_maps_not_connected_and_disabled_to_rejected(self):
        with tempfile.TemporaryDirectory(prefix="channel-gw-") as tmp:
            adapters = channel.gateway_adapters(channel.build_registry(Path(tmp)))
            outcome = adapters["dingtalk"].send("正文", "dingtalk", None, None)
            self.assertFalse(outcome.accepted)
            self.assertIn("未接入", outcome.detail)
            disabled = channel.gateway_adapters(
                channel.build_registry(Path(tmp), {"channels": {"dry-run": {"enabled": False}}})
            )["dry-run"].send("正文", "dry-run", None, None)
            self.assertFalse(disabled.accepted)
            self.assertIn("未启用", disabled.detail)


if __name__ == "__main__":
    unittest.main(verbosity=2)
