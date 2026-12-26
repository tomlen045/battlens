# battlens — macOS 电池病历镜（透镜套件新件）

**你以为「电池健康」就是设置里那个 97%：其实你的 Mac 一直攥着六层病历不肯一次给你看**
——循环数和官方健康度只给一个整数；满充容量藏在 ioreg 里（它和官方口径经常对不上）；
谁在阻止你睡觉、已经钉了 814 小时，写在 `pmset -g assertions` 里；
一周 263 次暗醒、54 次电源切换，埋在 26,000 行 pmset 日志里。系统从不汇总，battlens 替你汇总。

battlens 一次只读盘点六层（标准面 / 深度面 / 实时面 / 钉子户面 / 日志面 / 功耗面），
给 **14 类判决**（BL-01~BL-14）+ 100 分制卫生分。全程零联网、零写入、纯只读——
电池/充电器序列号在一切人类可读输出里自动掩码，病历截图可以直接外发。

单文件，零依赖（纯 Python 3.8+ 标准库），拷走就能跑。macOS 为主；
Linux / 命令缺失 / 权限受限时对应采集面自动跳过，报告器照常工作。

```bash
curl -fsSL https://gcore.jsdelivr.net/gh/tomlen045/battlens@main/battlens.py -o battlens.py
python3 battlens.py selftest   # 18/18 PASS 再用
python3 battlens.py report     # 全量病历
```

## 为什么

macOS 电池焦虑的经典剧本：

| 你看到的 | 实际发生的 |
|---|---|
| 设置里「健康度 97%」 | ioreg 里满充/设计容量手算只有 91~92%——两个口径都真实，差值是充放电策略干预的痕迹 |
| 「我的电池怎么掉这么快」 | 某个工具持有防睡眠断言已经 800+ 小时，合盖也在耗 |
| 「明明睡了 8 小时」 | pmset 日志里一夜几十次 DarkWake，睡了个寂寞 |
| 「插拔充电器无所谓吧」 | 一周 54 次 AC/电池切换，日志里全记着 |
| Apple 诊断只报「正常」 | 「正常」= 没坏到要换，不等于没病 |

## 它查什么（14 类判决）

| 编号 | 级别 | 判决 | 一句话 |
|---|---|---|---|
| BL-01 | P1/P2 | 循环寿命 | 循环数 / 设计循环占比（默认 500 黄线 / 800 红线） |
| BL-02 | P1/P2 | 健康度 | 官方最大容量 <85% 黄线 |
| BL-03 | P2 | 口径背离 | 官方健康度 vs ioreg 手算差 >4 个百分点 |
| BL-04 | P2 | 防睡眠/常亮钉子户 | Prevent* 断言持有 ≥24h |
| BL-05 | P3 | 前台常驻 | UserIsActive 等软断言 ≥1h |
| BL-06 | P2 | 暗醒风暴 | 窗口内 DarkWake ≥40 次 |
| BL-07 | P2 | 睡眠碎片化 | 入睡 <60 秒的短睡 ≥30 次 |
| BL-08 | P2 | 电源高频切换 | 窗口内 AC/电池切换 ≥20 次 |
| BL-09 | P3 | 低电量入睡 | 电量 ≤20% 直接入睡 |
| BL-10 | INFO | 充电器 | 在场/功率/瞬时瓦数 |
| BL-11 | P2 | 热警告 | pmset 记录过热性能限制 |
| BL-12 | P3 | 休眠模式非标 | hibernatemode 不在 0/3/25 |
| BL-13 | P3 | 前台功耗大户 | top 瞬时样本（仅参考证据） |
| BL-14 | INFO | 隐私 | 序列号自动掩码确认 |

## 快速开始

```bash
python3 battlens.py status            # 30 秒快照: 循环/健康/口径差/当前钉子户
python3 battlens.py report            # 全量病历 + 14 类判决 + 卫生分
python3 battlens.py history --days 7  # 睡眠/暗醒/切换时间线
python3 battlens.py hogs              # 前台功耗样本 top 8
python3 battlens.py json              # 机器可读全量输出 (序列号同样掩码)
python3 battlens.py selftest          # 18/18 离线不变量自测
python3 battlens.py demo              # 偏态演示: 220 条正常记录里藏 3 类异常, 全部点名
```

退出码：`0` 无 P1/P2 判决，`2` 有判决（可接 cron 告警），`1` 参数错误。

## 阈值调整

所有阈值可用 `--baseline` 覆盖（文件缺失/损坏自动回退默认值）：

```json
{"cycle_warn": 400, "assertion_hours": 12, "darkwake_n": 30, "days": 14}
```

| 键 | 默认 | 含义 |
|---|---|---|
| cycle_warn / cycle_crit | 500 / 800 | 循环数黄/红线 |
| health_warn | 85 | 官方健康度黄线 % |
| divergence_pp | 4.0 | 官方 vs 手算容忍差（百分点） |
| assertion_hours | 24 | 钉子户判定时长 |
| darkwake_n | 40 | 窗口内暗醒次数阈值 |
| short_sleep_secs / short_sleep_n | 60 / 30 | 短睡判定 |
| switch_n | 20 | 电源切换次数阈值 |
| low_batt_pct | 20 | 低电量入睡线 |
| days | 7 | pmset 日志窗口 |

## 卫生分（100 分制）

循环寿命 25 / 容量健康 30 / 口径吻合 10 / 无钉子户 15 / 睡眠轨迹 15。
本机实测参考：循环 97/1000（10%）、官方 97%、手算 91.3%——口径背离 5.7 点 + 两个 24 小时+ 钉子户 + 暗醒风暴，**60 分**。电池本身很健康，病历上的分全被「睡着也在干活」扣掉了。

## 隐私

- 电池/充电器序列号在 `report`/`status`/`json` 一切输出里自动掩码（保留前 4 位）
- 工具零联网、零遥测；唯一写盘动作是 `--save-baseline`（预留）与 stdout 重定向
- 判决建议只打印，不做任何系统修改

## 套件咬合

sleeplens（睡眠审计镜）管「睡得好不好」，battlens（电池病历镜）管「电去哪了」——
前者发现暗醒风暴时，后者已经把 7 天暗醒次数和责任断言列成判决。
再往上游是 cronguard（盯定时任务别装死），往下游是 debugkit（立案修复）。

## License

MIT
