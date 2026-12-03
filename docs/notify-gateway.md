# 通知送达网关（gateway）

审查大名单 §2.11.7 的结论：通知渠道不该让每个调用方各自实现一遍。统一一层
gateway，把「一条消息 + 目标渠道列表」交给渠道 adapter，汇总每路结果，逐路留账。

借鉴 Heimdallr（国内渠道聚合网关）与 ntfy（topic 即地址、极简 HTTP 推送，支持
优先级 / 动作按钮 / 附件），但**当前实现不接任何真实外部服务**：内置 adapter 只有
dry-run 与本地文件。渠道优先级、ntfy topic / Heimdallr 凭据等由用户决定后再接。

## 1. 三态口径

与技能 §6.2.1 / `docs/troubleshooting.md` §2.2 一致：**回执是「用户真的收到了」的唯一证据**。

| 状态 | 含义 | 证据 | 落 `delivery.log` 的 `result` |
|---|---|---|---|
| `sent` | 已发出：宿主/渠道接受，但没有回执 | adapter 返回 accepted | `fail`，error 标注 `no receipt` |
| `delivered` | 已送达 | 回执 `ok` | `ok` |
| `undelivered` | 未送达 | adapter 失败，或回执 `fail` | `fail` |

关键：**gateway 不把「发出去」写成「已送达」**。dry-run / file adapter 接受消息只说明
宿主收下了，没有回执就在账上记未送达——`delivery` / `status` 不会把它算成成功。三态在
`ChannelResult.status` 里保留，所以调用方仍能区分「收下了但没确认」与「根本没发出去」；
账本本身是二值的（ok / fail），这正是它该有的样子。

## 2. 与 delivery-record / channel adapter 的关系

```
调用方
  │  一条消息 + 渠道列表
  ▼
rtc_gateway.dispatch()
  ├─ 每个渠道 → adapter.send()      # 只管把消息交给宿主，不管回执
  ├─ 汇总每路 status（sent/delivered/undelivered）
  └─ 每路 → rtc_core.record_delivery()   # 复用现有 delivery-record，写 state/delivery.log
                                   ▲
                          宿主投递成功后补的回执（ok/fail）
                          由调用方通过 receipts 传入
```

- **不改 `rtc_core.py`**：判定链路、CLI 命令面（`delivery` / `delivery-record`）原样保留。
  gateway 只是复用 `record_delivery()` 和 `delivery_log()` 这两块已有的账本能力。
- **adapter 只负责投递**：返回 `accepted` + 一句说明；三态由 gateway 结合回执判定。
  后续接 ntfy / Heimdallr / 微信 / 钉钉 / 飞书 / QQ，只需新增 adapter，不动汇总与落账。
- **回执仍由宿主产生**：gateway 不伪造回执。`receipts` 参数是 `(window, channel) -> "ok"|"fail"`
  的映射，由调用方在拿到宿主回执后提供；没提供就是「无回执」。

**接入外部渠道 adapter 的注意点**：`adapters` 参数按名字注入，签名需是
`send(message, channel, config, at) -> AdapterOutcome(accepted, detail)`。渠道层若已有自己的
adapter 协议，可用薄桥接适配，**不必改 gateway**。因为 `adapter_name()` 缺省返回
`dry-run`，真实渠道必须在 `adapter_for` 里**显式映射**（如 `{"weixin": "weixin-ilink"}`），
否则永远走 dry-run。禁用或未接入的渠道应返回 `accepted=False`，由三态逻辑统一写 fail 账。

## 3. 配置

配置文件：`<workspace>/state/gateway.json`（不存在 = 全关默认）。由 `load_config()` 读取。

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `channels` | string[] | `[]` | 目标渠道列表；空 = 不投递 |
| `adapter_for` | object | `{}` | 渠道 → adapter 名；缺省 `dry-run` |
| `retry_on_failure` | bool | `false` | adapter 失败是否重试 |
| `max_retries` | int | `1` | 重试次数（总尝试 = 1 + 本值） |
| `failure_channel` | string/null | `null` | 第二渠道，对应 `--failure-deliver` |

示例（仍只是本地可验证，不接真实服务）：

```json
{
  "channels": ["weixin", "dingtalk", "feishu"],
  "adapter_for": {"weixin": "dry-run", "dingtalk": "dry-run", "feishu": "file"},
  "retry_on_failure": false,
  "max_retries": 1,
  "failure_channel": null
}
```

第二渠道：`failure_channel` 启用后，任一主渠道**硬失败**（`undelivered`）时向它补一条
`[投递失败]` 通知，并同样落一行账（`window` 加 `:failure` 后缀）。「已发出但无回执」
不触发第二渠道，避免 dry-run 默认把备用渠道也刷一遍。

Python 用法：

```python
import rtc_core, rtc_gateway as gw

cfg = gw.GatewayConfig(channels=["weixin", "dingtalk"])
summary = gw.dispatch("早报正文", "brief-morning", config=cfg)
print(summary.to_dict())          # sent / delivered / undelivered 三组渠道
print(rtc_core.delivery_summary("2026-11-17"))
```

## 4. 用户还需要决定什么

1. **渠道优先级**：主渠道 / 第二渠道分别是什么（微信 / 钉钉 / 飞书 / QQ / 邮件？）。
   这决定 `channels` 与 `failure_channel`，也决定要不要保留多播。
2. **是否接真实服务**：接 ntfy（自建 topic）还是 Heimdallr（国内聚合）？凭据放哪、
   是否允许出站 HTTP？决定新增哪个 adapter。
3. **回执来源**：谁能回报 `ok`/`fail`？宿主 cron 包装脚本、Heimdallr 的回调，还是手动
   `delivery-record`？决定 `receipts` 从哪来。
4. **重试与兜底策略**：失败重试次数、第二渠道触发条件（当前只在硬失败时触发）。
5. **是否把 gateway 接入 `due` 命令**：当前**没有**接，判定链路与定时投递保持原样。

在这些决定做出之前，默认配置全关、全部本地 dry-run，不会向任何外部地址发消息。

## 5. 测试

```bash
python code/tests/test_gateway.py -v
python -m unittest discover -s code/tests -p "test_gateway.py" -v
```

覆盖：dry-run 多渠道汇总、某路失败其他路继续、逐路回执落盘、无回执不冒充送达、
回执 ok/fail、file adapter 落本地 outbox、失败重试开关、第二渠道触发条件、配置校验。
