#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""make_shots_battlens.py — 真机实拍证据图渲染（终端风格，macOS 窗框 + One Dark）。
内容 100% 来自 battlens.py 真实运行输出（subprocess 捕获，逐字渲染），排版是唯一创作。
输出到 shots/；同批数字存档 shots/_stats.json 供封面/文章引用防漂移。
注意: 本机 PIL 只在 /usr/bin/python3 — 用它跑本脚本。"""
import json
import os
import re
import subprocess

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
SHOTS = os.path.join(HERE, "shots")
os.makedirs(SHOTS, exist_ok=True)

W = 1400
BG = (40, 44, 52)
BAR = (33, 37, 43)
FG = (171, 178, 191)
GREEN = (63, 185, 80)
RED = (248, 81, 73)
YELLOW = (240, 180, 65)
CYAN = (86, 182, 194)
GREY = (92, 99, 112)

MONO = "/System/Library/Fonts/Menlo.ttc"
CJK = "/System/Library/Fonts/STHeiti Medium.ttc"


def font(sz):
    return ImageFont.truetype(MONO, sz)


def cfont(sz):
    return ImageFont.truetype(CJK, sz)


def has_cjk(s):
    for ch in s:
        if ('\u4e00' <= ch <= '\u9fff' or '\u3000' <= ch <= '\u303f'
                or '\uff00' <= ch <= '\uffef'):
            return True
    return False


def draw_line(d, x, y, segs, sz=22):
    maxw = W - x - 36
    cx = x
    for text, color in segs:
        text = " ".join(str(text).split()) or " "
        f = cfont(sz) if has_cjk(text) else font(sz)
        w = d.textlength(text, font=f)
        if cx + w > x + maxw:
            while text and d.textlength(text + "...", font=f) > x + maxw - cx:
                text = text[:-1]
            if not text:
                break
            d.text((cx, y), text + "...", font=f, fill=color)
            cx += d.textlength(text + "...", font=f)
            break
        d.text((cx, y), text, font=f, fill=color)
        cx += w + d.textlength(" ", font=f)
    return y + int(sz * 1.55)


def chrome(title, lines, out, prompt_cmd):
    h = max(480, 118 + len(lines) * 35 + 30)
    img = Image.new("RGB", (W, h), BG)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, W, h), 14, fill=BG, outline=(60, 64, 72), width=2)
    d.rectangle((0, 0, W, 52), fill=BAR)
    for i, c in enumerate(((255, 95, 86), (255, 189, 46), (39, 201, 63))):
        d.ellipse((22 + i * 30, 18, 38 + i * 30, 34), fill=c)
    t = title
    f = cfont(20)
    tw = d.textlength(t, font=f)
    d.text(((W - tw) / 2, 14), t, font=f, fill=(150, 155, 165))
    y = 84
    y = draw_line(d, 36, y, [("mac:~ user$ ", GREY), (prompt_cmd, FG)])
    y += 8
    for segs in lines:
        if y > h - 46:
            break
        y = draw_line(d, 36, y, segs)
    img.save(out)
    print("saved", out)


def color_for(ln):
    s = ln.strip()
    if set(s) <= {"=", "-"} and len(s) > 10:
        return GREY
    if s.startswith("!!") or s.startswith(" !"):
        return YELLOW
    if s.startswith(" ~"):
        return CYAN
    if "PASS" in s:
        return GREEN
    if "FAIL" in s:
        return RED
    if s.startswith("结论") or s.startswith("[demo]"):
        return YELLOW if "判决" in s or "= PASS" in s else GREEN
    if re.match(r"^\s*(循环|官方|手算|电量|电池序列|钉子户)", s) or \
            s.startswith("  循环") or s.startswith("  官方") or \
            s.startswith("  手算"):
        return FG
    if "卫生分" in s or "60 / 100" in s or "/ 100" in s:
        return YELLOW
    return FG


def capture(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=240,
                       cwd=HERE)
    return (r.stdout or "") + (("\n[exit code %d]" % r.returncode)
                               if r.returncode else "")


def lines_of(text, seg_split=True):
    out = []
    for ln in text.splitlines():
        out.append([(ln, color_for(ln))])
    return out


def main():
    stats = {}

    # ---- capture all real outputs first
    status_out = capture(["python3", "battlens.py", "status"])
    report_out = capture(["python3", "battlens.py", "report"])
    hist_out = capture(["python3", "battlens.py", "history", "--days", "7"])
    selftest_out = capture(["python3", "battlens.py", "selftest"])
    demo_out = capture(["python3", "battlens.py", "demo"])
    # baseline 演示: 把暗醒阈值压到 10, 同一份数据判决翻红
    base = os.path.join(SHOTS, "_baseline_fast.json")
    with open(base, "w") as f:
        json.dump({"darkwake_n": 10}, f)
    base_out = capture(["python3", "battlens.py", "--baseline",
                        os.path.relpath(base, HERE), "report"])

    def grab(text, start, end):
        ls = text.splitlines()
        # strip 后前缀匹配: 标记行带缩进/后缀(如"   ! BL-06 x""【卫生分】60 / 100"),
        # 精确 index 匹配不上会回退 i=0 抓全文
        i = next((k for k, l in enumerate(ls)
                  if l.strip().startswith(start.strip())), 0)
        if end:
            j = next((k for k, l in enumerate(ls)
                      if k > i and l.strip().startswith(end.strip())), len(ls))
        else:
            j = len(ls)
        return "\n".join(ls[i:j])

    # ---- shot 1: status 快照 (整体印象)
    chrome("battlens — 30 秒快照", lines_of(status_out),
           os.path.join(SHOTS, "01_status.png"), "python3 battlens.py status")

    # ---- shot 2: report 标准面+钉子户面 (口径背离是第一卖点)
    part2 = grab(report_out, "【标准面】", "【日志面】")
    chrome("battlens — 全量病历: 六层里的两层", lines_of(part2),
           os.path.join(SHOTS, "02_report_deep.png"),
           "python3 battlens.py report")

    # ---- shot 3: report 判决段
    part3 = grab(report_out, "【判决】", "【卫生分】")
    chrome("battlens — 14 类判决", lines_of(part3),
           os.path.join(SHOTS, "03_report_verdicts.png"),
           "python3 battlens.py report")

    # ---- shot 4: 卫生分
    part4 = grab(report_out, "【卫生分】", "")
    chrome("battlens — 卫生分 100 分制", lines_of(part4),
           os.path.join(SHOTS, "04_report_score.png"),
           "python3 battlens.py report")

    # ---- shot 5: history 时间线
    chrome("battlens — 睡眠时间线 (7 天)", lines_of(hist_out),
           os.path.join(SHOTS, "05_history.png"),
           "python3 battlens.py history --days 7")

    # ---- shot 6: selftest + demo
    combo = selftest_out.rstrip() + "\n" + demo_out
    chrome("battlens — 自测 + 偏态演示", lines_of(combo),
           os.path.join(SHOTS, "06_selftest_demo.png"),
           "python3 battlens.py selftest && python3 battlens.py demo")

    # ---- shot 7: baseline 阈值覆盖 (BL-06 阈值 10 → 同数据翻红)
    part7 = grab(base_out, "! BL-06", "结论")
    if not part7.strip():
        part7 = "\n".join(l for l in base_out.splitlines()
                          if "BL-06" in l or "卫生分" in l)
    chrome("battlens — --baseline 阈值覆盖: 暗醒阈值 40→10",
           lines_of(part7[:1200]),
           os.path.join(SHOTS, "07_baseline.png"),
           "python3 battlens.py --baseline fast.json report")

    # ---- stats for cover & article (从真实输出提取, 禁手打)
    def find1(pattern, text, group=1, default=""):
        m = re.search(pattern, text)
        return m.group(group) if m else default

    stats["cycle"] = find1(r"循环\s*:\s*(\d+)", status_out)
    stats["design_cycle"] = find1(r"/ 设计 (\d+)", status_out)
    stats["official_health"] = find1(r"官方健康\s*:\s*(\d+)%", status_out)
    stats["manual_health"] = find1(r"手算健康\s*:\s*([\d.]+)%", status_out)
    stats["score"] = find1(r"卫生分\s*:\s*(\d+)", status_out)
    stats["pin_name"] = find1(r"钉子户\s*:\s*(\S+)", status_out)
    stats["pin_hours"] = find1(r"已 (\d+) 小时", status_out)
    stats["darkwake"] = find1(r"DarkWake (\d+)", report_out) or \
        find1(r"暗醒 (\d+)", hist_out)
    stats["sleep_n"] = find1(r"入睡 (\d+) 次", report_out)
    stats["switch_n"] = find1(r"电源切换 (\d+) 次", report_out)
    stats["short_sleep"] = find1(r"(\d+) 次不足", report_out)
    stats["selftest"] = find1(r"selftest: (\d+/\d+)", selftest_out)
    stats["full_charge"] = find1(r"满充 (\d+)", report_out)
    stats["design_cap"] = find1(r"设计 (\d+) mAh", report_out)
    stats["log_span"] = find1(r"事件跨度: (.+)", report_out)[:30]
    with open(os.path.join(SHOTS, "_stats.json"), "w") as f:
        json.dump(stats, f, ensure_ascii=False, indent=1)
    print(json.dumps(stats, ensure_ascii=False))


if __name__ == "__main__":
    main()
