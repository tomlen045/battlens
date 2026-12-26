# Changelog

## 0.1.1 — 2026-12-26

修复: `--baseline 文件 report`（选项在子命令前）被 argparse 子 parser 的
default 静默覆盖, 阈值覆盖从不生效——优雅降级把 bug 藏了一天。
父/子双层选项改 `argparse.SUPPRESS`, 下游 `getattr` 兜底; 新增回归不变量
I-18, selftest 17/17 → 18/18。

## 0.1.0 — 2026-12-25

首发。

- 六层只读盘点: system_profiler 标准面 / ioreg 深度面 / pmset 实时面 /
  assertions 钉子户面 / pmset log 日志面 / top 功耗面
- 14 类判决 (BL-01~BL-14) + 100 分制卫生分
- 官方健康度 vs ioreg 手算口径背离检测 (BL-03)
- assertions 持有时长解析 (HMS → 小时), 钉子户/前台常驻分层
- pmset log 解析: 入睡/暗醒/唤醒/AC-电池切换/低电入睡, 窗口可调 (--days)
- 序列号自动掩码 (report/status/json 全通道)
- 17 项离线不变量自测; 偏态演示 (3% 异常植入全部点名)
- --baseline 阈值覆盖 (文件缺失/损坏自动回退默认值)
