# 变更记录

本项目所有值得记录的变更都在此登记。格式遵循
[Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循
[语义化版本](https://semver.org/lang/zh-CN/)。

## [Unreleased]

### Added

- 2026-11-26：引入本仓治理骨架（安全政策、变更记录、文档索引、PR 模板与 Dependabot 配置）；既有 `tests` 工作流与校验脚本保持不变。

### Fixed

- 2026-11-29：RRULE 展开修正两处边界：省略 `window_to` 时 `UNTIL` 端点不再被半开查询上界丢掉；`WEEKLY` 候选按相对 `WKST` 的顺序排序，`WKST=SU` 不再出现周日/周一次序颠倒。
