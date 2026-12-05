# 组提醒（联播窗口）与 ack 自动挑选

对应 issue #154 方案 A：把「连续响 N 次的一组提醒」建成**一个窗口**，而不是 N 条
各自独立的一次性窗口；用户回复一次确认，整组停止。

## 什么时候用

场景：午睡起床、喝水提醒这类「隔几分钟催一次，直到我回应」的诉求。旧做法是建
N 条独立一次性窗口，回应一条后剩下 N-1 条还得逐条取消。组提醒把这 N 次收进一个
窗口：

- 时刻表（`rules/routines.json`）里只存这一条窗口；
- `due` 按 `--interval` 给的间隔响 `--repeat` 给的次数；
- `ack` 一次把窗口置为 `acked`，剩余次数当天不再触发。

## 用法

```
python rtc.py --workspace {{WORKSPACE_DIR}} add-window --id nap --label 午睡起床 \
    --start 17:00 --end 17:55 --interval 5 --repeat 12
```

- `--repeat N`：显式响铃次数（≥1 的整数），落库为 `expectFires = N`。
- `--interval M`：两次响铃之间的间隔分钟数（≥1 的正整数），落库为 `intervalMin = M`。
- 窗口 `start`/`end` 是当天的有效区间；校验要求 `(N - 1) × M` 分钟排得进这个跨度，
  排不下会被 `add-window` 拒绝（退出码 3）。

落库后的窗口形状（节选）：

```json
{
  "id": "nap",
  "label": "午睡起床",
  "start": "17:00",
  "end": "17:55",
  "intervalMin": 5,
  "expectFires": 12,
  "repeatGroup": true,
  "ackHints": ["知道了"]
}
```

## 行为口径

- **触发**：`due` 在 `[start, end]` 区间内按间隔触发，响满 `expectFires` 次后静默；
  未到间隔的 tick 不重响。
- **停止**：`ack`（或 `check` 打勾完清单）一次后置 `acked`，之后的 tick 不再触发。
- **旧行为不变**：不带 `--repeat` 的普通周期窗口，`expectFires` 仍按
  `(end - start) / intervalMin + 1` 的跨度算术计算；一次性、倒计时、旧清单窗口的
  既有语义一律不动。

## 边界与不支持项

- `--repeat` 暂不支持清单窗口（#147 的 `--checklist` / `--checklist-repeat` 分支），
  也不能配 `--oneoff` 或 `--date`；组合使用会被拒绝（退出码 3）。需要清单逐项打勾
  请走清单窗口，需要只响一次请走 `--oneoff`。
- 方案 B（`--group <id>` 把多条既有窗口绑成一组、任一确认则整组标 `skipped`）
  本期未实现；方案 A 已覆盖「一组联播提醒」的主诉求。
- 组提醒是**当天内**的联播节奏；跨天重复仍由普通周期窗口的有效期机制负责。

## ack 自动挑选规则（省略 `--window` 时）

不带 `--window` 调用 `ack` 时，命令在候选窗口里自动挑一个确认。挑选优先级：

1. **正在响的优先**：`state == "ringing"` 的窗口；多个 ringing 取 `lastFiredAt`
   最近的一条（`lastFiredAt` 缺失时按 `start` 最近）。
2. **其次取最近触发过的**：没有 ringing 时，在其余候选里取 `lastFiredAt` 最近的；
   从未触发过的按 `start` 最近。
3. **都没有可操作对象**：退出码 4，stderr 报「现在没有在响的提醒」。

旧实现按 `start` 最早挑，会把几小时前就错过的 `missed` 窗口压过刚响过的那条；
新规则不再让旧 `missed` 压过刚触发的窗口。显式带 `--window` / `--date` /
`--event-id` / `--source external` / `--snooze` 的语义、幂等守卫与退出码
（3 参数错、4 无可操作对象）保持不变。
