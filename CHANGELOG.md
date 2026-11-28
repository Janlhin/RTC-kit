# 变更记录

本项目所有值得记录的变更都在此登记。格式遵循
[Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，版本号遵循
[语义化版本](https://semver.org/lang/zh-CN/)。

## [Unreleased]

### Added

- 2026-11-26：引入本仓治理骨架（安全政策、变更记录、文档索引、PR 模板与 Dependabot 配置）；既有 `tests` 工作流与校验脚本保持不变。

### Fixed

- 2026-11-29：`create` 新建事件并入 `calendar/<YYYY>.ics` 源真相并刷新索引；`once` 事件由 occurrence 适配层投影进当天 plan，修复「落账了但永不调度」。
