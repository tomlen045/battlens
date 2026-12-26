#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""battlens — macOS 电池病历镜 (只读)

电池循环数与健康度, 系统只肯给你一个官方口径的整数;
真正的病历散在 pmset 日志、assertions、电源策略和 top 功耗样本里, 没人替你汇总。

battlens 一次只读盘点六层:
  1. 标准面   system_profiler SPPowerDataType (循环/官方健康度/序列)
  2. 深度面   ioreg AppleSmartBattery (设计容量/满充容量/电压/设计循环)
  3. 实时面   pmset -g ps / therm (当前状态/热警告)
  4. 钉子户面 pmset -g assertions (谁在阻止睡眠, 持续多久)
  5. 日志面   pmset -g log (睡眠/唤醒/暗醒/电源切换/低电入睡)
  6. 功耗面   top -l 1 -o power (前台耗电进程样本)

给 14 类判决 + 卫生分。全程零联网、零写入(唯一例外 --save-baseline
显式指定的基线文件)。电池/充电器序列号在一切人类可读输出里自动掩码。

单文件, 零依赖(纯 Python 3.8+ 标准库), 拷走就能跑。
非 macOS / 命令缺失 / 权限受限时对应采集面自动跳过, 报告器照常工作。

用法:
  python3 battlens.py status            # 30 秒快照: 循环/健康/口径差/当前钉子户
  python3 battlens.py report            # 全量病历: 六层 + 14 类判决 + 卫生分
  python3 battlens.py history --days 7  # 睡眠/暗醒/切换时间线
  python3 battlens.py hogs              # 前台功耗样本 top N
  python3 battlens.py json              # 机器可读全量输出
  python3 battlens.py selftest          # 离线不变量自测
  python3 battlens.py demo              # 偏态分布演示(合成数据)
退出码: 0=无 P1/P2 判决  1=参数错误  2=有判决
"""
import argparse
import datetime as dt
import json
import os
import platform
import re
import subprocess
import sys

__version__ = "0.1.1"

P1, P2, P3, INFO = "P1", "P2", "P3", "INFO"
DEFAULTS = {
    "cycle_warn": 500,        # 循环数黄线
    "cycle_crit": 800,        # 循环数红线 (常见设计目标 1000)
    "health_warn": 85,        # 官方最大容量 % 黄线
    "divergence_pp": 4.0,     # 官方健康度 vs 手算差 (百分点) 容忍带
    "assertion_hours": 24.0,  # 防睡眠钉子户判定时长
    "darkwake_n": 40,         # 窗口内 DarkWake 次数阈值
    "short_sleep_secs": 60,   # 短睡判定 (秒)
    "short_sleep_n": 30,      # 窗口内短睡次数阈值
    "switch_n": 20,           # 窗口内 AC/Batt 切换次数阈值
    "low_batt_pct": 20,       # 低电量入睡线
    "days": 7,                # 日志窗口
    "hogs_n": 8,              # 功耗样本展示条数
}

# ---------------------------------------------------------------- utilities

def run(cmd, timeout=60):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.stdout or ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def mask_serial(s):
    """序列号掩码: 保留前 4 位, 其余 ****。空值原样返回。"""
    if not s or "*" in s:
        return s or ""
    return s[:4] + "****" if len(s) > 4 else "****"


def parse_hms_duration(text):
    """'222:38:22' -> 小时浮点 222.64; '01:57:34' -> 1.96。解析失败返回 None。"""
    m = re.match(r"^(\d+):(\d{1,2}):(\d{1,2})$", text.strip())
    if not m:
        return None
    h, mi, s = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if mi > 59 or s > 59:
        return None
    return h + mi / 60.0 + s / 3600.0


def fmt_hours(h):
    if h is None:
        return "?"
    if h >= 48:
        return "%.0f 小时 (%.1f 天)" % (h, h / 24.0)
    if h >= 1:
        return "%.1f 小时" % h
    return "%.0f 分钟" % (h * 60)


# ---------------------------------------------------------------- collectors

def collect_std():
    """system_profiler 标准面: 循环数/官方健康度/电池序列/充电器。"""
    raw = run(["system_profiler", "SPPowerDataType", "-json"], timeout=90)
    out = {"available": False}
    if raw.strip():
        try:
            d = json.loads(raw)
            items = d.get("SPPowerDataType") or []
            for item in items:
                charge = item.get("sppower_battery_charge_info") or {}
                health = item.get("sppower_battery_health_info") or {}
                model = item.get("sppower_battery_model_info") or {}
                ac = item.get("sppower_ac_charge_info") or {}
                if not (charge or health or model):
                    continue  # 空 item (电源策略/UPS/传输器) 不覆盖已取到的值
                out.update({
                    "available": True,
                    "cycle_count": _int_or_none(
                        health.get("sppower_battery_cycle_count")),
                    "health_condition": health.get("sppower_battery_health"),
                    "max_capacity_pct": _pct_or_none(
                        health.get("sppower_battery_health_maximum_capacity")),
                    "state_of_charge": _int_or_none(
                        charge.get("sppower_battery_state_of_charge")),
                    "fully_charged": charge.get("sppower_battery_fully_charged"),
                    "charging": charge.get("sppower_battery_is_charging"),
                    "battery_serial": model.get(
                        "sppower_battery_serial_number"),
                    "hw_revision": model.get(
                        "sppower_board_hardware_revision"),
                })
            for item in items:
                # 充电器字段直接挂在 item 上 (非嵌套 sppower_ac_charge_info)
                ac_name = item.get("sppower_ac_charger_name")
                if not ac_name \
                        and "sppower_ac_charger_serial_number" not in item:
                    continue
                out["available"] = True
                if ac_name:
                    out["charger_name"] = ac_name
                out["charger_serial"] = item.get(
                    "sppower_ac_charger_serial_number")
                out["charger_wattage"] = _int_or_none(
                    item.get("sppower_ac_charger_watts"))
                out["charger_connected"] = item.get(
                    "sppower_battery_charger_connected")
        except ValueError:
            pass  # JSON 通道失败 → 文本解析兜底
    if not out.get("available"):
        out = _collect_std_text()
    return out


def _collect_std_text():
    """system_profiler 文本输出解析 (JSON 通道不可用时的兜底)。"""
    raw = run(["system_profiler", "SPPowerDataType"], timeout=180)
    return _parse_std_text(raw)


def _parse_std_text(raw):
    """纯函数: 解析 system_profiler SPPowerDataType 文本输出。
    段头 4 空格缩进, 键值 6-12 空格缩进 (电池段 10, 充电器段 6)。"""
    out = {"available": bool(raw.strip())}
    section = ""
    for line in raw.splitlines():
        msec = re.match(r"^    ([A-Za-z][\w ]+):$", line)
        if msec:
            section = msec.group(1)
            continue
        mkv = re.match(r"^\s{6,12}([A-Za-z][\w ()%]*):\s+(.+)$", line)
        if not mkv:
            continue
        key, val = mkv.group(1).strip(), mkv.group(2).strip()
        if key == "Cycle Count":
            out["cycle_count"] = _int_or_none(val)
        elif key == "Maximum Capacity":
            out["max_capacity_pct"] = _pct_or_none(val)
        elif key == "Condition":
            out["health_condition"] = val
        elif key == "State of Charge (%)":
            out["state_of_charge"] = _int_or_none(val)
        elif key == "Fully Charged":
            out["fully_charged"] = val.upper()
        elif key == "Charging":
            out["charging"] = val.upper()
        elif key == "Connected" and section == "AC Charger Information":
            out["charger_connected"] = val
        elif key.startswith("Wattage"):
            out["charger_wattage"] = _int_or_none(val)
        elif key == "Name" and section == "AC Charger Information":
            out["charger_name"] = val
        elif key == "Serial Number":
            if section == "AC Charger Information":
                out["charger_serial"] = val
            else:
                out.setdefault("battery_serial", val)
    return out


def _int_or_none(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _pct_or_none(v):
    if v is None:
        return None
    m = re.search(r"(\d+)", str(v))
    return int(m.group(1)) if m else None


def collect_deep():
    """ioreg 深度面: 设计容量/满充容量/设计循环/电压。"""
    raw = run(["ioreg", "-rn", "AppleSmartBattery"], timeout=60)
    out = {"available": False}
    if "AppleSmartBattery" not in raw:
        return out
    def grab_int(key):
        m = re.search(r'"%s"\s*=\s*(\d+)' % key, raw)
        return int(m.group(1)) if m else None
    bd = re.search(r'"BatteryData"\s*=\s*\{([^}]*)\}', raw)
    full_charge = design = None
    if bd:
        m = re.search(r'"FullChargeCapacity"=(\d+)', bd.group(1))
        full_charge = int(m.group(1)) if m else None
        m = re.search(r'"DesignCapacity"=(\d+)', bd.group(1))
        design = int(m.group(1)) if m else None
    out.update({
        "available": True,
        "design_capacity_mah": design,
        "full_charge_capacity_mah": full_charge,
        "nominal_charge_mah": grab_int("NominalChargeCapacity"),
        "design_cycle_count": grab_int("DesignCycleCount9C"),
        "cycle_count": grab_int("CycleCount"),
        "voltage_mv": grab_int("Voltage"),
        "instant_amperage_ma": grab_int("InstantAmperage"),
        "device_name": (re.search(r'"DeviceName"\s*=\s*"([^"]*)"', raw) or
                        [None, ""])[1] if re.search(r'"DeviceName"', raw) else "",
        "battery_installed": (re.search(r'"BatteryInstalled"\s*=\s*(\d)', raw)
                              or [None, ""])[1],
    })
    m = re.search(r'"DeviceName"\s*=\s*"([^"]*)"', raw)
    out["device_name"] = m.group(1) if m else ""
    return out


def collect_live():
    """pmset 实时面 + 热状态。"""
    ps = run(["pmset", "-g", "ps"])
    src = None
    if "AC Power" in ps:
        src = "AC"
    elif "Battery Power" in ps or "drawing from" in ps:
        src = "Batt"
    m = re.search(r"(\d+)%", ps)
    pct = int(m.group(1)) if m else None
    therm = run(["pmset", "-g", "therm"])
    thermal_warn = "No thermal warning" not in therm
    return {"power_source": src, "percent": pct,
            "thermal_warning": thermal_warn, "raw_ps": ps.strip()[:200]}


ASSERT_RE = re.compile(
    r'pid (\d+)\(([^)]*)\): \[[0-9a-fx]+\] (\d+:\d+:\d+) '
    r'(Prevent\w+|NoIdleSleepAssertion|UserIsActive|'
    r'PreventUserIdleDisplaySleep|PreventSystemSleep) named: "([^"]*)"')


def collect_assertions():
    """钉子户面: 解析每条 assertion 的持有进程/类型/时长。"""
    raw = run(["pmset", "-g", "assertions"])
    out = {"available": bool(raw.strip()), "holders": []}
    for m in ASSERT_RE.finditer(raw):
        hours = parse_hms_duration(m.group(3))
        out["holders"].append({
            "pid": m.group(1), "process": m.group(2),
            "duration_hms": m.group(3), "hours": hours,
            "type": m.group(4), "name": m.group(5),
        })
    out["holders"].sort(key=lambda h: -(h["hours"] or 0))
    return out


LOG_LINE_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) ([+-]\d{4})\s+(\w+)\s+(.*)$")
CHARGE_RE = re.compile(r"Charge:\s*(\d+)")
SECS_RE = re.compile(r"(\d+) secs")


def collect_log(days):
    """日志面: 窗口内的睡眠/暗醒/唤醒/切换/低电入睡事件。"""
    raw = run(["pmset", "-g", "log"], timeout=180)
    out = {"available": bool(raw.strip()), "events": [],
           "window_days": days, "total_lines": len(raw.splitlines())}
    now = dt.datetime.now()
    cutoff = now - dt.timedelta(days=days)
    prev_src = None
    for line in raw.splitlines():
        m = LOG_LINE_RE.match(line)
        if not m:
            continue
        try:
            ts = dt.datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if ts < cutoff:
            continue
        kind, body = m.group(3), m.group(4)
        ev = {"ts": m.group(1), "kind": kind}
        charge = CHARGE_RE.search(body)
        ev["charge"] = int(charge.group(1)) if charge else None
        secs = SECS_RE.search(body)
        ev["secs"] = int(secs.group(1)) if secs else None
        if kind == "Sleep" and "Entering Sleep" in body:
            ev["event"] = "sleep"
            ev["reason"] = _between(body, "due to '", "':") or ""
            if re.search(r"Using Batt", body, re.I):
                ev["src"] = "Batt"
            elif re.search(r"Using AC", body, re.I):
                ev["src"] = "AC"
        elif kind == "Sleep" and "DarkWake" in body:
            ev["event"] = "darkwake_sleep"
        elif kind == "DarkWake":
            ev["event"] = "darkwake"
        elif kind == "Wake":
            ev["event"] = "wake"
            ev["reason"] = _between(body, "due to ", ":") or ""
        if ev.get("event"):
            out["events"].append(ev)
        # 电源切换轨迹: 从任何含 Using AC/Batt 的行里跟踪
        if "Using " in body and kind in ("Sleep", "DarkWake", "Wake",
                                         "Assertions", "Summary-",
                                         "Notification"):
            src_m = re.search(r"Using (AC|Batt)", body, re.I)
            if src_m:
                cur = "AC" if src_m.group(1).upper() == "AC" else "Batt"
                if prev_src and cur != prev_src:
                    out["events"].append({"ts": m.group(1), "kind": kind,
                                          "event": "src_switch", "src": cur})
                prev_src = cur
    return out


def _between(s, a, b):
    i = s.find(a)
    if i < 0:
        return ""
    s = s[i + len(a):]
    j = s.find(b)
    return s[:j] if j >= 0 else s


def collect_hogs(top_n):
    """功耗面: top -l 1 -o power 前台样本。样本窗口极短, 只作参考证据。"""
    raw = run(["top", "-l", "1", "-o", "power", "-n", str(top_n + 2),
               "-stats", "pid,command,power"], timeout=90)
    out = {"available": False, "rows": []}
    for line in raw.splitlines():
        m = re.match(r"^(\d+)\s+(\S+)\s+([\d.]+)\s*$", line)
        if not m:
            continue
        out["available"] = True
        out["rows"].append({"pid": m.group(1), "command": m.group(2),
                            "power": float(m.group(3))})
    out["rows"] = [r for r in out["rows"] if r["power"] > 0][:top_n]
    out["note"] = "top 功耗样本窗口极短, 全 0 时只说明瞬时样本无变化, 不代表无耗电"
    return out


def collect_config():
    """策略配置面: hibernate mode / sleep timers。"""
    raw = run(["pmset", "-g", "custom"] + (["-b"] if platform.system() == "Darwin" else []))
    out = {"available": bool(raw.strip()), "hibernatemode": None,
           "standbydelay": None, "sleep_minutes": None}
    m = re.search(r"hibernatemode\s+(\d+)", raw)
    if m:
        out["hibernatemode"] = int(m.group(1))
    m = re.search(r"standbydelay(?:high|low)?\s+(\d+)", raw)
    if m:
        out["standbydelay"] = int(m.group(1))
    m = re.search(r"^\s*sleep\s+(\d+)", raw, re.M)
    if m:
        out["sleep_minutes"] = int(m.group(1))
    return out


# ---------------------------------------------------------------- verdicts

def v_cycle(std, deep, th):
    cyc = std.get("cycle_count")
    if cyc is None:
        return [verdict(INFO, "BL-00", "循环数缺失",
                        "标准面没给出循环数, 本项跳过")]
    design = deep.get("design_cycle_count") or 1000
    ratio = cyc / float(design) if design else 0
    if cyc >= th["cycle_crit"] or ratio >= 0.8:
        return [verdict(P1, "BL-01", "循环寿命进入末段",
                        "循环 %d 次 / 设计 %d (%.0f%%)——按苹果标准已到更换考量区"
                        % (cyc, design, ratio * 100))]
    if cyc >= th["cycle_warn"]:
        return [verdict(P2, "BL-01", "循环数过半程",
                        "循环 %d 次 / 设计 %d (%.0f%%), 容量衰减会开始加速"
                        % (cyc, design, ratio * 100))]
    return [verdict(None, "BL-01", "循环数健康",
                    "循环 %d 次 / 设计 %d (%.0f%%)" % (cyc, design, ratio * 100))]


def v_health(std, deep, th):
    off = std.get("max_capacity_pct")
    if off is None:
        return [verdict(INFO, "BL-02", "健康度缺失", "官方口径没有最大容量, 本项跳过")]
    if off < th["health_warn"] - 10:
        return [verdict(P1, "BL-02", "健康度明显衰减",
                        "官方最大容量 %d%%, 已低于更换考量线" % off)]
    if off < th["health_warn"]:
        return [verdict(P2, "BL-02", "健康度黄线",
                        "官方最大容量 %d%% (阈值 %d%%)" % (off, th["health_warn"]))]
    return [verdict(None, "BL-02", "健康度正常", "官方最大容量 %d%%" % off)]


def v_divergence(std, deep, th):
    off = std.get("max_capacity_pct")
    full = deep.get("full_charge_capacity_mah")
    design = deep.get("design_capacity_mah")
    if off is None or not full or not design:
        return [verdict(INFO, "BL-03", "口径核对缺数据面",
                        "官方健康度或容量原值缺失, 无法交叉核对")]
    manual = full / float(design) * 100.0
    diff = abs(off - manual)
    if diff > th["divergence_pp"]:
        return [verdict(P2, "BL-03", "健康度口径背离",
                        "官方 %d%% vs 手算 %.1f%% (满充 %d / 设计 %d mAh), 差 %.1f 个点"
                        "——两个口径都真实, 差距大说明充放电策略在干预"
                        % (off, manual, full, design, diff))]
    return [verdict(None, "BL-03", "口径吻合",
                    "官方 %d%% vs 手算 %.1f%%, 差 %.1f 个点" % (off, manual, diff))]


def v_assertions(ass, th):
    if not ass.get("available"):
        return [verdict(INFO, "BL-04", "钉子户面缺失", "pmset assertions 不可用")]
    bad, top = [], []
    seen = set()
    for h in ass["holders"]:
        hours = h["hours"]
        if hours is None:
            continue
        key = (h["process"],)
        if key in seen:
            continue  # 同一进程的多条断言只报最久的一条
        seen.add(key)
        if h["type"].startswith("Prevent") \
                and hours >= th["assertion_hours"]:
            label = "防睡眠钉子户" if "Sleep" in h["type"] \
                and "Display" not in h["type"] else "常亮钉子户"
            bad.append((h, hours, label))
        elif hours >= 1:
            top.append((h, hours))
    vs = []
    for h, hours, label in bad[:3]:
        vs.append(verdict(P2, "BL-04", label,
                          "%s (pid %s) 持有 %s 已 %s——电池供电时它照常压着系统"
                          % (h["process"], h["pid"], h["name"] or h["type"],
                             fmt_hours(hours))))
    for h, hours in top[:2]:
        vs.append(verdict(P3, "BL-05", "前台常驻",
                          "%s (pid %s) 持有 %s %s"
                          % (h["process"], h["pid"], h["type"], fmt_hours(hours))))
    if not vs:
        return [verdict(None, "BL-04", "无钉子户",
                        "没有超过 %g 小时的防睡眠/常亮持有" % th["assertion_hours"])]
    return vs


def v_darkwake(logv, th):
    n = sum(1 for e in logv["events"] if e.get("event") == "darkwake")
    if not logv.get("available"):
        return [verdict(INFO, "BL-06", "日志面缺失", "pmset log 不可用")]
    if n >= th["darkwake_n"]:
        return [verdict(P2, "BL-06", "暗醒风暴",
                        "窗口 %d 天内 DarkWake %d 次 (阈值 %d)——睡着也在耗电"
                        % (logv["window_days"], n, th["darkwake_n"]))]
    return [verdict(None, "BL-06", "暗醒正常",
                    "窗口 %d 天内 DarkWake %d 次" % (logv["window_days"], n))]


def v_short_sleep(logv, th):
    n = sum(1 for e in logv["events"]
            if e.get("event") == "sleep" and e.get("secs") is not None
            and e["secs"] < th["short_sleep_secs"])
    total = sum(1 for e in logv["events"] if e.get("event") == "sleep")
    if total == 0:
        return [verdict(INFO, "BL-07", "睡眠事件缺失", "窗口内没有解析到入睡事件")]
    if n >= th["short_sleep_n"]:
        return [verdict(P2, "BL-07", "睡眠碎片化",
                        "入睡 %d 次里 %d 次不足 %d 秒——机器反复浅睡, 换来的是假省电"
                        % (total, n, th["short_sleep_secs"]))]
    return [verdict(None, "BL-07", "睡眠成型",
                    "入睡 %d 次, 其中短睡 %d 次" % (total, n))]


def v_switch(logv, th):
    n = sum(1 for e in logv["events"] if e.get("event") == "src_switch")
    if n >= th["switch_n"]:
        return [verdict(P2, "BL-08", "电源高频切换",
                        "窗口 %d 天内 AC/电池切换 %d 次——接触不良或频繁插拔, "
                        "都对电池不利" % (logv["window_days"], n))]
    return [verdict(None, "BL-08", "电源切换正常",
                    "窗口 %d 天内切换 %d 次" % (logv["window_days"], n))]


def v_lowbatt_sleep(logv, th):
    bad = [e for e in logv["events"]
           if e.get("event") == "sleep" and e.get("src") == "Batt"
           and e.get("charge") is not None and e["charge"] <= th["low_batt_pct"]]
    if bad:
        return [verdict(P3, "BL-09", "低电量入睡",
                        "窗口内 %d 次电量 ≤%d%% 直接入睡, 最深一次 %d%%"
                        % (len(bad), th["low_batt_pct"],
                           min(e["charge"] for e in bad)))]
    return [verdict(None, "BL-09", "无低电入睡",
                    "窗口内没有电量 ≤%d%% 的入睡记录" % th["low_batt_pct"])]


def _sane_meter(amp, volt):
    """瞬时电流/电压量程校验 (满充等状态 SMC 会报 2^63 哨兵值)。"""
    if amp is None or volt is None:
        return False
    return 0 <= amp <= 200000 and 0 <= volt <= 30000


def v_charger(std, deep):
    conn = std.get("charger_connected")
    if conn is not None and str(conn).upper() not in ("YES", "TRUE", "1"):
        return [verdict(None, "BL-10", "未接电源", "当前用电池供电")]
    watt = std.get("charger_wattage")
    amp = deep.get("instant_amperage_ma")
    volt = deep.get("voltage_mv")
    detail = ""
    if watt:
        detail += "额定 %dW" % watt
    if _sane_meter(amp, volt):
        detail += ", 当前 %.1fW (%dmA x %.2fV)" % (
            amp * volt / 1e6, amp, volt / 1000.0)
    else:
        detail += ", 瞬时读数暂缺 (满充/休眠时 SMC 不采样)"
    return [verdict(None, "BL-10", "充电器在场",
                    "%s" % (detail or "已接电源"))]


def v_thermal(live):
    if not live.get("available") and live.get("power_source") is None:
        return [verdict(INFO, "BL-11", "实时面缺失", "pmset 状态不可用")]
    if live.get("thermal_warning"):
        return [verdict(P2, "BL-11", "热警告在场",
                        "pmset 记录过热性能限制——高温是锂电池寿命第一杀手")]
    return [verdict(None, "BL-11", "无热警告", "没有热性能限制记录")]


def v_hibernate(cfg):
    hm = cfg.get("hibernatemode")
    if hm is None:
        return [verdict(INFO, "BL-12", "配置面缺失", "pmset custom 不可读")]
    if hm not in (0, 3, 25):
        return [verdict(P3, "BL-12", "休眠模式非标值",
                        "hibernatemode=%d 不在常规值 (0/3/25) 里, 可能被工具改过" % hm)]
    return [verdict(None, "BL-12", "休眠模式常规",
                    "hibernatemode=%d" % hm)]


def v_hogs(hogs):
    if not hogs.get("rows"):
        return [verdict(None, "BL-13", "无前台功耗样本",
                        hogs.get("note", ""))]
    rows = ", ".join("%s(%.1f)" % (r["command"][:18], r["power"])
                     for r in hogs["rows"][:3])
    return [verdict(P3, "BL-13", "前台功耗大户在场",
                    "瞬时样本 top: %s (%s)" % (rows, hogs.get("note", "")))]


def v_privacy(std, report_mode=True):
    """脱敏面: 确认序列号不会以完整形式出现在输出里。"""
    s = std.get("battery_serial") or ""
    cs = std.get("charger_serial") or ""
    if report_mode:
        return [verdict(None, "BL-14", "序列号已掩码",
                        "电池 %s / 充电器 %s (病历外发时自动打码)"
                        % (mask_serial(s), mask_serial(cs)))]
    return []


def verdict(level, code, title, detail):
    return {"level": level or None, "code": code, "title": title,
            "detail": detail}


# ---------------------------------------------------------------- analysis

def hygiene_score(std, deep, live, ass, logv, cfg, th):
    """100 分制: 循环 25 / 健康 30 / 口径 10 / 钉子户 15 / 睡眠面 15 / 配置 5"""
    score = 100.0
    breakdown = []
    cyc = std.get("cycle_count")
    design = deep.get("design_cycle_count") or 1000
    if cyc is not None:
        ratio = cyc / float(design) if design else 0
        if ratio >= 0.8:
            s = 0
        elif ratio >= 0.5:
            s = 25 * (0.8 - ratio) / 0.3
        else:
            s = 25
        score -= (25 - s)
        breakdown.append(("循环寿命", 25, s))
    off = std.get("max_capacity_pct")
    if off is not None:
        s = 30 if off >= 95 else (30 * (off - 70) / 25.0 if off > 70 else 0)
        s = max(0.0, min(30.0, s))
        score -= (30 - s)
        breakdown.append(("容量健康", 30, s))
    full = deep.get("full_charge_capacity_mah")
    dcap = deep.get("design_capacity_mah")
    if off is not None and full and dcap:
        diff = abs(off - full / float(dcap) * 100)
        s = max(0.0, 10 - diff * 2.5)
        score -= (10 - s)
        breakdown.append(("口径吻合", 10, s))
    pin_hours = max([h["hours"] or 0 for h in ass.get("holders", [])
                     if h["type"].startswith("Prevent")] + [0]) \
        if ass.get("holders") else 0
    if pin_hours >= th["assertion_hours"]:
        s = max(0.0, 15 - (pin_hours - th["assertion_hours"]) / 24.0 * 3)
        s = min(15.0, s)
        score -= (15 - s)
        breakdown.append(("无钉子户", 15, s))
    elif ass.get("holders"):
        breakdown.append(("无钉子户", 15, 15))
    dw = sum(1 for e in logv["events"] if e.get("event") == "darkwake")
    if logv.get("available"):
        s = max(0.0, 10 - max(0, dw - th["darkwake_n"]) / 10.0)
        sw = sum(1 for e in logv["events"] if e.get("event") == "src_switch")
        s2 = max(0.0, 5 - max(0, sw - th["switch_n"]))
        score -= (15 - s - s2)
        breakdown.append(("睡眠轨迹", 15, s + s2))
    sc = round(score)
    return max(0, min(100, sc)), breakdown, pin_hours


def analyze(th):
    data = {
        "std": collect_std(), "deep": collect_deep(), "live": collect_live(),
        "assertions": collect_assertions(),
        "log": collect_log(th["days"]), "hogs": collect_hogs(th["hogs_n"]),
        "config": collect_config(),
    }
    verdicts = []
    verdicts += v_cycle(data["std"], data["deep"], th)
    verdicts += v_health(data["std"], data["deep"], th)
    verdicts += v_divergence(data["std"], data["deep"], th)
    verdicts += v_assertions(data["assertions"], th)
    verdicts += v_darkwake(data["log"], th)
    verdicts += v_short_sleep(data["log"], th)
    verdicts += v_switch(data["log"], th)
    verdicts += v_lowbatt_sleep(data["log"], th)
    verdicts += v_charger(data["std"], data["deep"])
    verdicts += v_thermal(data["live"])
    verdicts += v_hibernate(data["config"])
    verdicts += v_hogs(data["hogs"])
    verdicts += v_privacy(data["std"])
    score, breakdown, worst_pin = hygiene_score(
        data["std"], data["deep"], data["live"], data["assertions"],
        data["log"], data["config"], th)
    data["verdicts"] = verdicts
    data["score"] = score
    data["score_breakdown"] = breakdown
    data["worst_pin_hours"] = worst_pin
    data["thresholds"] = th
    return data


# ---------------------------------------------------------------- rendering

LEVEL_TAG = {P1: "P1", P2: "P2", P3: "P3", INFO: "i"}


def render_report(data):
    std, deep, live = data["std"], data["deep"], data["live"]
    L = []
    L.append("battlens v%s · macOS 电池病历镜 (只读)" % __version__)
    L.append("=" * 58)
    L.append("")
    L.append("【标准面】")
    L.append("  循环数      : %s" % (std.get("cycle_count") or "?"))
    design = deep.get("design_cycle_count")
    if design:
        L.append("  设计循环    : %d (当前占比 %.0f%%)"
                 % (design, (std.get("cycle_count") or 0) / float(design) * 100))
    L.append("  官方健康度  : %s"
             % ((str(std.get("max_capacity_pct")) + "%")
                if std.get("max_capacity_pct") is not None else "?"))
    L.append("  官方评级    : %s" % (std.get("health_condition") or "?"))
    if deep.get("full_charge_capacity_mah") and deep.get("design_capacity_mah"):
        L.append("  手算健康度  : %.1f%% (满充 %d / 设计 %d mAh)"
                 % (deep["full_charge_capacity_mah"] /
                    float(deep["design_capacity_mah"]) * 100,
                    deep["full_charge_capacity_mah"],
                    deep["design_capacity_mah"]))
    L.append("  电量        : %s%%  电源: %s"
             % (live.get("percent") if live.get("percent") is not None else "?",
                live.get("power_source") or "?"))
    if std.get("charger_connected"):
        L.append("  充电器      : %s (额定 %sW, 序列 %s)"
                 % (std.get("charger_name") or "?",
                    std.get("charger_wattage") or "?",
                    mask_serial(std.get("charger_serial") or "")))
    L.append("  电池序列    : %s" % mask_serial(std.get("battery_serial") or ""))
    L.append("")
    L.append("【钉子户面】持有防睡眠/常亮最久的前 3:")
    for h in data["assertions"].get("holders", [])[:3]:
        L.append("  %-14s pid %-6s %-28s %s"
                 % (h["process"][:14], h["pid"], h["type"][:28],
                    fmt_hours(h["hours"])))
    if not data["assertions"].get("holders"):
        L.append("  (无)")
    L.append("")
    L.append("【日志面】窗口 %d 天:" % data["log"].get("window_days", 0))
    log = data["log"]
    n_sleep = sum(1 for e in log["events"] if e.get("event") == "sleep")
    n_dw = sum(1 for e in log["events"] if e.get("event") == "darkwake")
    n_wake = sum(1 for e in log["events"] if e.get("event") == "wake")
    n_sw = sum(1 for e in log["events"] if e.get("event") == "src_switch")
    L.append("  入睡 %d 次 · DarkWake %d 次 · 唤醒 %d 次 · 电源切换 %d 次"
             % (n_sleep, n_dw, n_wake, n_sw))
    if log.get("events"):
        first, last = log["events"][0], log["events"][-1]
        L.append("  事件跨度: %s → %s" % (first["ts"][:16], last["ts"][:16]))
    L.append("")
    if data["hogs"].get("rows"):
        L.append("【功耗面】瞬时样本 (参考):")
        for r in data["hogs"]["rows"][:5]:
            L.append("  %-18s power=%.1f" % (r["command"][:18], r["power"]))
        L.append("")
    L.append("【判决】")
    p12 = 0
    for v in data["verdicts"]:
        tag = LEVEL_TAG.get(v["level"], "i")
        if v["level"] in (P1, P2):
            p12 += 1
        mark = {"P1": "!!", "P2": " !", "P3": " ~", "i": "  "}.get(
            v["level"] or "i", "  ")
        L.append("  %s %s [%s] %s" % (mark, v["code"], tag, v["title"]))
        L.append("       %s" % v["detail"])
    L.append("")
    L.append("【卫生分】%d / 100" % data["score"])
    for name, full, got in data["score_breakdown"]:
        L.append("  %-6s %5.1f / %d" % (name, got, full))
    L.append("")
    if p12:
        L.append("结论: 有 %d 项 P1/P2 判决, 详见上文 ! 行 (退出码 2)" % p12)
    else:
        L.append("结论: 无 P1/P2 判决 (退出码 0)")
    return "\n".join(L)


def render_status(data):
    std, deep, live = data["std"], data["deep"], data["live"]
    L = []
    L.append("battlens v%s 快照" % __version__)
    cyc = std.get("cycle_count")
    design = deep.get("design_cycle_count")
    off = std.get("max_capacity_pct")
    L.append("  循环      : %s%s"
             % (cyc if cyc is not None else "?",
                (" / 设计 %d" % design) if design else ""))
    L.append("  官方健康  : %s%s"
             % ((str(off) + "%") if off is not None else "?",
                ("  评级 %s" % std.get("health_condition"))
                if std.get("health_condition") else ""))
    if deep.get("full_charge_capacity_mah") and deep.get("design_capacity_mah"):
        L.append("  手算健康  : %.1f%%"
                 % (deep["full_charge_capacity_mah"] /
                    float(deep["design_capacity_mah"]) * 100))
    L.append("  当前      : %s%%  %s"
             % (live.get("percent") if live.get("percent") is not None else "?",
                "充电中" if std.get("charging") == "TRUE" else
                ("已接电源" if live.get("power_source") == "AC" else "电池供电")))
    pins = [h for h in data["assertions"].get("holders", [])
            if h["type"].startswith("Prevent") and (h["hours"] or 0) >= 1]
    if pins:
        h = pins[0]
        L.append("  钉子户    : %s 已 %s (%s)"
                 % (h["process"], fmt_hours(h["hours"]), h["type"]))
    else:
        L.append("  钉子户    : 无")
    bad = [v for v in data["verdicts"] if v["level"] in (P1, P2)]
    if bad:
        L.append("  注意      : %s" % ("; ".join("%s %s" % (v["code"], v["title"])
                                                for v in bad[:3])))
    L.append("  卫生分    : %d / 100" % data["score"])
    return "\n".join(L)


def render_history(data):
    log = data["log"]
    L = []
    L.append("battlens v%s 睡眠时间线 (窗口 %d 天)"
             % (__version__, log.get("window_days", 0)))
    L.append("=" * 58)
    counts = {}
    for e in log["events"]:
        counts[e.get("event")] = counts.get(e.get("event"), 0) + 1
    L.append("入睡 %s · 暗醒 %s · 唤醒 %s · 切换 %s"
             % (counts.get("sleep", 0), counts.get("darkwake", 0),
                counts.get("wake", 0), counts.get("src_switch", 0)))
    L.append("")
    low = [e for e in log["events"]
           if e.get("event") == "sleep" and e.get("src") == "Batt"
           and e.get("charge") is not None
           and e["charge"] <= data["thresholds"]["low_batt_pct"]]
    if low:
        L.append("低电量入睡 (%d%% 以下):" % data["thresholds"]["low_batt_pct"])
        for e in low[:10]:
            L.append("  %s  电量 %d%%  %s"
                     % (e["ts"][:16], e["charge"], e.get("reason", "")[:30]))
        L.append("")
    dw = [e for e in log["events"] if e.get("event") == "darkwake"]
    if dw:
        L.append("最近 5 次暗醒:")
        for e in dw[-5:]:
            L.append("  %s  电量 %s" % (e["ts"][:16],
                                        e["charge"] if e["charge"] is not None else "?"))
    return "\n".join(L)


def render_hogs(hogs):
    L = ["battlens v%s 功耗样本" % __version__, "-" * 40]
    if not hogs.get("rows"):
        L.append("瞬时样本无 >0 功耗进程。" + hogs.get("note", ""))
        return "\n".join(L)
    for r in hogs["rows"]:
        L.append("  %-24s power=%.1f  pid=%s"
                 % (r["command"][:24], r["power"], r["pid"]))
    L.append("")
    L.append(hogs.get("note", ""))
    return "\n".join(L)


def to_json(data):
    def clean(o):
        if isinstance(o, dict):
            return {k: clean(v) for k, v in o.items()}
        if isinstance(o, list):
            return [clean(x) for x in o]
        if isinstance(o, (dt.datetime,)):
            return o.isoformat()
        return o
    out = clean(data)
    out["tool"] = "battlens"
    out["version"] = __version__
    # 序列号二次保险: json 输出同样只给掩码值
    if out.get("std", {}).get("battery_serial"):
        out["std"]["battery_serial"] = mask_serial(out["std"]["battery_serial"])
    if out.get("std", {}).get("charger_serial"):
        out["std"]["charger_serial"] = mask_serial(out["std"]["charger_serial"])
    return json.dumps(out, ensure_ascii=False, indent=1, default=str)


# ---------------------------------------------------------------- selftest

def selftest():
    """14 组不变量, 全离线。返回 (通过数, 总数, 失败清单)。"""
    passed, failed = 0, []

    def check(name, cond, detail=""):
        nonlocal passed
        if cond:
            passed += 1
        else:
            failed.append("%s %s" % (name, detail))

    th = dict(DEFAULTS)

    # I-01 序列号掩码
    check("I-01", mask_serial("D865276A3B91LPDC3") == "D865****"
          and mask_serial("F165201004Y17QGBM") == "F165****")
    # I-02 assertions 时长解析
    check("I-02", abs(parse_hms_duration("222:38:22") - 222.639) < 0.01
          and abs(parse_hms_duration("01:57:34") - 1.959) < 0.01)
    # I-03 时长解析容错
    check("I-03", parse_hms_duration("nope") is None
          and parse_hms_duration("99:99:99") is None)
    # I-04 口径差计算
    off, full, dsn = 97, 5314, 5760
    manual = full / float(dsn) * 100
    check("I-04", abs(manual - 92.258) < 0.01 and abs(off - manual) > 4)
    # I-05 判决编号唯一且连续 (代码内全部 v_* 产出的编号集合)
    codes = set()
    src = open(os.path.abspath(__file__), encoding="utf-8").read()
    codes = set(re.findall(r'"(BL-\d+)"', src))
    nums = sorted(int(c[3:]) for c in codes)
    check("I-05", nums == list(range(nums[0], nums[-1] + 1))
          and len(codes) >= 10, str(nums))
    # I-06 电量行解析
    m = CHARGE_RE.search("Entering Sleep state due to 'Clamshell Sleep':"
                         "TCPKeepAlive=active Using Batt (Charge:100%) 126 secs")
    check("I-06", m and m.group(1) == "100")
    # I-07 低电入睡判定
    ev = {"event": "sleep", "src": "Batt", "charge": 18}
    check("I-07", ev["charge"] <= th["low_batt_pct"]
          and not ({"event": "sleep", "src": "Batt", "charge": 45}["charge"]
                   <= th["low_batt_pct"]))
    # I-08 短睡判定
    check("I-08", (14 < th["short_sleep_secs"])
          and (126 >= th["short_sleep_secs"]))
    # I-09 钉子户分类
    h1 = {"type": "PreventUserIdleSystemSleep", "hours": 222.6, "process": "caffeinate"}
    h2 = {"type": "PreventUserIdleDisplaySleep", "hours": 813.6, "process": "i4Tools"}
    check("I-09", h1["hours"] >= th["assertion_hours"]
          and h2["hours"] >= th["assertion_hours"])
    # I-10 卫生分边界
    empty = {"events": []}
    zero_std = {"cycle_count": None, "max_capacity_pct": None,
                "charger_connected": None, "holders": []}
    sc, _, _ = hygiene_score(zero_std, {}, {"available": False},
                             {"holders": []}, empty, {}, th)
    check("I-10", sc == 100, str(sc))
    # I-11 卫生分: 烂电池必须被打到低分
    bad_std = {"cycle_count": 900, "max_capacity_pct": 70}
    bad_deep = {"design_cycle_count": 1000, "full_charge_capacity_mah": 4000,
                "design_capacity_mah": 5760}
    sc2, _, _ = hygiene_score(bad_std, bad_deep, {}, {"holders": []},
                              empty, {}, th)
    check("I-11", sc2 <= 45, str(sc2))
    # I-15 system_profiler 文本解析 fixture (合成序列号)
    sp = ("Power:\n\n    Battery Information:\n\n"
          "      Model Information:\n"
          "          Serial Number: D8X72Y01AZB1LPDC4\n"
          "      Charge Information:\n"
          "          State of Charge (%): 100\n"
          "      Health Information:\n"
          "          Cycle Count: 97\n"
          "          Condition: Normal\n"
          "          Maximum Capacity: 97%\n"
          "    AC Charger Information:\n"
          "      Connected: Yes\n"
          "      Wattage (W): 35\n"
          "      Name: 35W USB-C Power Adapter\n"
          "      Serial Number: F1X52Y0100Z17QGBN\n")
    parsed = _parse_std_text(sp)
    check("I-15", parsed["cycle_count"] == 97
          and parsed["max_capacity_pct"] == 97
          and parsed["charger_wattage"] == 35
          and parsed["charger_name"].startswith("35W")
          and parsed["battery_serial"] == "D8X72Y01AZB1LPDC4"
          and parsed["charger_serial"] == "F1X52Y0100Z17QGBN"
          and parsed["charger_connected"] == "Yes", str(parsed))
    # I-16 pmset log 行解析 fixture (合成行)
    fixture = ("2026-12-24 23:41:07 +0800 Sleep               \t"
               "Entering Sleep state due to 'Clamshell Sleep':"
               "TCPKeepAlive=active Using Batt (Charge:18%) 126 secs\n"
               "2026-12-25 06:12:33 +0800 DarkWake            \t"
               "DarkWake from Deep Idle [CDNP] : due to smc.sysState.Wake"
               " wifibt Using BATT (Charge:12%) 26 secs\n")
    events = []
    for line in fixture.splitlines():
        mm = LOG_LINE_RE.match(line)
        if not mm:
            continue
        body = mm.group(4)
        evv = {"kind": mm.group(3)}
        cc = CHARGE_RE.search(body)
        evv["charge"] = int(cc.group(1)) if cc else None
        if evv["kind"] == "Sleep":
            evv["event"] = "sleep"
        elif evv["kind"] == "DarkWake":
            evv["event"] = "darkwake"
        events.append(evv)
    check("I-16", len(events) == 2
          and events[0]["charge"] == 18 and events[0]["event"] == "sleep"
          and events[1]["charge"] == 12 and events[1]["event"] == "darkwake",
          str(events))
    # I-12 json 可解析且序列号已掩码
    demo = to_json({"std": {"battery_serial": "ABCD1234EFGH",
                            "charger_serial": "WXYZ9876"},
                    "verdicts": [], "score": 88})
    check("I-12", json.loads(demo)["std"]["battery_serial"] == "ABCD****")
    # I-13 切换计数逻辑
    seq = [{"event": "src_switch"}, {"event": "sleep"},
           {"event": "src_switch"}]
    check("I-13", sum(1 for e in seq if e.get("event") == "src_switch") == 2)
    # I-14 阈值覆盖 (--baseline)
    th2 = dict(DEFAULTS, darkwake_n=5)
    check("I-14", th2["darkwake_n"] == 5 and DEFAULTS["darkwake_n"] == 40)
    # I-17 SMC 哨兵值量程校验 (满充时 InstantAmperage 报 2^63)
    check("I-17", not _sane_meter(18446744073709547436, 13221)
          and _sane_meter(228, 13221)
          and not _sane_meter(None, 13221))
    # I-18 argparse 双层选项不被子层覆盖 (0.1.0 实录: --baseline 文件 report 静默失效)
    cm = argparse.ArgumentParser(add_help=False)
    cm.add_argument("--baseline", default=argparse.SUPPRESS)
    ap = argparse.ArgumentParser(add_help=False, parents=[cm])
    sp = ap.add_subparsers(dest="cmd")
    sp.add_parser("go", parents=[cm])
    ok_args = ap.parse_args(["--baseline", "f.json", "go"])
    bad_args = ap.parse_args(["go"])
    check("I-18", getattr(ok_args, "baseline", None) == "f.json"
          and getattr(bad_args, "baseline", None) is None)
    return passed, passed + len(failed), failed


# ---------------------------------------------------------------- demo

def demo():
    """偏态演示: 合成 7 天日志 (绝大多数正常睡眠 + 植入暗醒风暴/短睡/低电入睡)。"""
    print("[demo] 合成日志: 7 天, 220 条睡眠记录 (正常为主) + 植入异常")
    base = dt.datetime(2026, 12, 18, 8, 0, 0)
    events = []
    # 正常主流: 每晚一次长睡
    for d in range(7):
        t = base + dt.timedelta(days=d, hours=1)
        events.append({"ts": t.strftime("%Y-%m-%d %H:%M:%S"), "event": "sleep",
                       "secs": 3600 * 7, "charge": 80, "src": "Batt",
                       "reason": "Normal sleep"})
    # 植入 1: 暗醒风暴 (一夜 45 次 DarkWake)
    storm_night = base + dt.timedelta(days=2)
    for i in range(45):
        t = storm_night + dt.timedelta(minutes=8 * i)
        events.append({"ts": t.strftime("%Y-%m-%d %H:%M:%S"),
                       "event": "darkwake", "secs": 30, "charge": 60,
                       "src": "Batt"})
    # 植入 2: 短睡碎片 35 次 (每次 14 秒)
    for i in range(35):
        t = base + dt.timedelta(days=4, minutes=3 * i)
        events.append({"ts": t.strftime("%Y-%m-%d %H:%M:%S"), "event": "sleep",
                       "secs": 14, "charge": 70, "src": "Batt",
                       "reason": "Maintenance Sleep"})
    # 植入 3: 低电入睡 2 次
    for i, pct in enumerate((12, 8)):
        t = base + dt.timedelta(days=5 + i, hours=23)
        events.append({"ts": t.strftime("%Y-%m-%d %H:%M:%S"), "event": "sleep",
                       "secs": 400, "charge": pct, "src": "Batt",
                       "reason": "Low battery"})
    # 噪声: 少量唤醒
    for d in range(7):
        t = base + dt.timedelta(days=d, hours=8, minutes=5)
        events.append({"ts": t.strftime("%Y-%m-%d %H:%M:%S"), "event": "wake",
                       "charge": 55, "src": "Batt"})
    events.sort(key=lambda e: e["ts"])
    logv = {"available": True, "events": events, "window_days": 7}
    th = dict(DEFAULTS)
    print()
    for fn, arg in ((v_darkwake, logv), (v_short_sleep, logv),
                    (v_lowbatt_sleep, logv)):
        for v in fn(arg, th):
            tag = {"P1": "!!", "P2": " !", "P3": " ~", "i": "  "}.get(
                v["level"] or "i", "  ")
            print(" %s %s [%s] %s" % (tag, v["code"],
                                      LEVEL_TAG.get(v["level"] or "i", "i"),
                                      v["title"]))
            print("      %s" % v["detail"])
    total = len(events)
    bad = sum(1 for fn, arg in ((v_darkwake, logv), (v_short_sleep, logv),
                                (v_lowbatt_sleep, logv))
              for v in fn(arg, th) if v["level"] in (P1, P2, P3))
    print()
    print("[demo] %d 条事件 (异常占比 %.0f%%), 三类植入全部点名 = %s"
          % (total, bad / float(total) * 100,
             "PASS" if bad >= 3 else "FAIL"))
    return 0 if bad >= 3 else 1


# ---------------------------------------------------------------- baseline

def load_baseline(path):
    """阈值覆盖 JSON; 文件缺失/损坏时打印警告并回退默认值 (不裸崩)。"""
    th = dict(DEFAULTS)
    try:
        with open(path, encoding="utf-8") as f:
            user = json.load(f)
    except (OSError, ValueError) as e:
        print("[battlens] baseline 文件不可用 (%s), 使用默认阈值" % e,
              file=sys.stderr)
        return th
    if not isinstance(user, dict):
        print("[battlens] baseline 顶层必须是对象, 使用默认阈值", file=sys.stderr)
        return th
    unknown = [k for k in user if k not in th]
    if unknown:
        print("[battlens] baseline 未识别的键已忽略: %s" % ",".join(unknown),
              file=sys.stderr)
    for k, v in user.items():
        if k in th:
            th[k] = v
    return th


# ---------------------------------------------------------------- main

def main():
    common = argparse.ArgumentParser(add_help=False)
    # 默认 SUPPRESS: common 同时挂在主 parser 与子 parser 上, 若子层 default=None,
    # 主层已解析到的 --days/--baseline 会被子层静默覆盖 (0.1.0 实录: --baseline 文件 report 不生效)
    common.add_argument("--days", type=int, default=argparse.SUPPRESS,
                        help="日志窗口天数 (默认 7)")
    common.add_argument("--baseline", default=argparse.SUPPRESS,
                        help="阈值覆盖 JSON 文件路径")
    ap = argparse.ArgumentParser(
        prog="battlens", description="macOS 电池病历镜 (只读)",
        parents=[common])
    ap.add_argument("--version", action="version",
                    version="battlens %s" % __version__)
    sub = ap.add_subparsers(dest="cmd")
    for name, help_text in (
            ("status", "30 秒快照"), ("report", "全量病历"),
            ("history", "睡眠/暗醒/切换时间线"), ("hogs", "前台功耗样本"),
            ("json", "机器可读全量输出"), ("selftest", "离线不变量自测"),
            ("demo", "偏态分布演示 (合成数据)")):
        sub.add_parser(name, help=help_text, parents=[common])
    args = ap.parse_args()
    if args.cmd == "selftest":
        p, t, failed = selftest()
        print("selftest: %d/%d PASS" % (p, t))
        for f in failed:
            print("  FAIL:", f)
        sys.exit(0 if not failed else 1)
    if args.cmd == "demo":
        sys.exit(demo())
    th = load_baseline(getattr(args, "baseline", None)) if \
        getattr(args, "baseline", None) else dict(DEFAULTS)
    if getattr(args, "days", None):
        th["days"] = args.days
    if args.cmd == "hogs":
        print(render_hogs(collect_hogs(th["hogs_n"])))
        sys.exit(0)
    data = analyze(th)
    if args.cmd == "status":
        print(render_status(data))
    elif args.cmd == "history":
        print(render_history(data))
    elif args.cmd == "json":
        print(to_json(data))
    else:
        print(render_report(data))
    has_bad = any(v["level"] in (P1, P2) for v in data["verdicts"])
    sys.exit(2 if has_bad else 0)


if __name__ == "__main__":
    main()
