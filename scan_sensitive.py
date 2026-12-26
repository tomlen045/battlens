#!/usr/bin/env python3
"""battlens 交付前敏感扫描 + 事实核对(自检四件套之三)。
扫描对象: 文章 HTML + README(仓内公开面)。
规则: 公司网段 172.16/172.18、10.92 门牌、172.16.1.37/36、token 形态、网桥 ID、
序列号残段(D865/F165 前四位真实片段)。"""
import re
import sys

PATHS = sys.argv[1:] or [
    "/Users/len/CodeBuddy/dx/battlens/battlens-article.html",
    "/Users/len/CodeBuddy/dx/battlens/README.md",
]
PATTERNS = [
    (r"172\.16[\.\d\s]*", "公司网段 172.16.x.x"),
    (r"172\.18[\.\d\s]*", "公司网段 172.18.x.x"),
    (r"10\.92[\.\d\s]*", "门牌 10.92"),
    (r"172\.16\.1\.37", "服务器 IP"),
    (r"172\.16\.1\.36", "服务器 IP"),
    (r"Aixdr#2026|Appmobsf#2026", "密码串"),
    (r"ghp_[A-Za-z0-9]{20,}", "GitHub token"),
    (r"[0-9a-f]{32}", "32hex token 形态"),
    (r"br-[0-9a-f]{12}", "docker 网桥 ID"),
    (r"D865|F165", "真实序列号前缀(图内已掩码为 D865****, 文本中不应出现前缀)"),
    (r"192\.168\.(?!0\.1\b)\d+\.\d+", "私网地址(非网关示例)"),
]
# 允许清单: 图注/命令中合法出现
ALLOW = {"D865****", "F165****"}

issues = []
for p in PATHS:
    try:
        text = open(p, encoding="utf-8").read()
    except OSError as e:
        issues.append((p, "READ-FAIL", str(e)))
        continue
    # URL 先剥离: git SHA/jsDelivr 锚是公开信息, 不是 token; 其余正文再扫
    text = re.sub(r"https?://\S+", "", text)
    for pat, label in PATTERNS:
        for m in re.finditer(pat, text):
            s = max(0, m.start() - 25)
            ctx = text[s:m.end() + 25].replace("\n", " ")
            if any(a in ctx for a in ALLOW):
                continue
            issues.append((p.rsplit("/", 1)[-1], label, ctx))

print("SCANNED:", len(PATHS), "files")
if issues:
    for f, label, ctx in issues:
        print("HIT [%s] %s ...%s..." % (label, f, ctx))
    print("TOTAL ISSUES:", len(issues))
    sys.exit(1)
print("TOTAL ISSUES: 0")
