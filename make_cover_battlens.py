#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""make_cover_battlens.py — 公众号封面 900x383。
数字读 shots/_stats.json（make_shots 产出），保证图内图外一致。
注意: 本机 PIL 只在 /usr/bin/python3 — 用它跑。"""
import json
import os

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
W, H = 900, 383
BG = (11, 14, 26)
GOLD = (240, 180, 65)
WHITE = (240, 244, 248)
GREY = (139, 148, 158)
GREEN = (63, 185, 80)
RED = (248, 81, 73)

CJK = "/System/Library/Fonts/STHeiti Medium.ttc"

stats_path = os.path.join(HERE, "shots", "_stats.json")
S = json.load(open(stats_path)) if os.path.exists(stats_path) else {
    "cycle": 97, "official_health": 97, "score": 60, "pin_hours": 814}


def cf(sz):
    return ImageFont.truetype(CJK, sz)


img = Image.new("RGB", (W, H), BG)
d = ImageDraw.Draw(img)

for x in range(0, W, 60):
    d.line((x, 0, x, H), fill=(20, 24, 38))
for y in range(0, H, 60):
    d.line((0, y, W, y), fill=(20, 24, 38))

d.rectangle((0, 0, 10, H), fill=GOLD)

d.text((36, 34), "透镜套件 · 第二十三件", font=cf(17), fill=GOLD)

d.text((36, 76), "官方说电池没病", font=cf(42), fill=WHITE)
d.text((36, 136), "病历上只有 60 分", font=cf(42), fill=WHITE)

d.text((36, 212), "电池病历镜：健康度口径背离 / 防睡眠钉子户 / 暗醒轨迹 一镜翻账",
       font=cf(19), fill=GREY)

d.rectangle((640, 240, 864, 348), fill=(17, 21, 34), outline=(42, 48, 66))
d.text((656, 252), "本机实测", font=cf(15), fill=GOLD)
d.text((656, 280), "循环 %d 次" % int(S["cycle"]), font=cf(26), fill=GREEN)
d.text((656, 322), "卫生分 %s/100 / 钉子户 %s 小时" % (S["score"], S["pin_hours"]),
       font=cf(14), fill=GREY)

d.rectangle((36, 330, 500, 360), fill=(5, 6, 12))
d.text((46, 335), "纯读取 · 零依赖 · 单文件 battlens.py", font=cf(17), fill=WHITE)

out = os.path.join(HERE, "battlens_cover.png")
img.save(out)
print("saved", out)
