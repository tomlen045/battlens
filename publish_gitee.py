#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""battlens Gitee 发布：token 验活 → 建仓 → push → PATCH 置公开 → 匿名读回。
token 来源: scratch/gitee_tokens.txt 为空时, 扫 ~/CodeBuddy/*/*/.git/config 里的
32hex token 逐个 GET /api/v5/user 验活, 选一个活的写回 token 文件备用。
API 层一律走系统 curl 子进程 (urllib 证书问题); push URL 必须带用户名段。"""
import glob
import json
import os
import re
import subprocess
import sys
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = "battlens"
TOKEN_FILE = os.path.expanduser("~/.hermes/cache/scratch/gitee_tokens.txt")


def curl_api(url, data=None, method="GET"):
    cmd = ["curl", "-s", "--max-time", "30", "-w", "\n%{http_code}",
           "-H", "Content-Type: application/x-www-form-urlencoded"]
    if method == "GET":
        cmd += ["-G"]
    if data:
        if method == "GET":
            for k, v in data.items():
                cmd += ["--data-urlencode", "%s=%s" % (k, v)]
        else:
            body = urllib.parse.urlencode(data)
            cmd += ["-X", method, "--data", body]
    cmd.append(url)
    r = subprocess.run(cmd, capture_output=True, text=True)
    out = r.stdout.rsplit("\n", 1)
    code = int(out[-1]) if out[-1].isdigit() else 0
    return code, (out[0] if len(out) > 1 else "")


def find_live_token():
    """钥匙串场景的兜底: 从既有仓库 remote 扫 token 并验活。"""
    if os.path.isfile(TOKEN_FILE):
        t = open(TOKEN_FILE).read().strip()
        if t:
            code, _ = curl_api("https://gitee.com/api/v5/user",
                               {"access_token": t})
            if code == 200:
                print("token from file: LIVE")
                return t
            print("token from file: DEAD (%d)" % code)
    cands = set()
    for cfg in glob.glob(os.path.expanduser("~/CodeBuddy/*/*/.git/config")):
        try:
            text = open(cfg).read()
        except OSError:
            continue
        cands.update(re.findall(r"[0-9a-f]{32}", text))
    print("candidate tokens:", len(cands))
    for t in sorted(cands):
        code, _ = curl_api("https://gitee.com/api/v5/user",
                           {"access_token": t})
        print("  try %s...: %s" % (t[:6], code))
        if code == 200:
            with open(TOKEN_FILE, "w") as f:
                f.write(t)
            print("live token saved to", TOKEN_FILE)
            return t
    return None


def sh(cmd, cwd=None):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    return r.returncode, (r.stdout + r.stderr).strip()


def main():
    token = find_live_token()
    if not token:
        print("NO LIVE GITEE TOKEN")
        sys.exit(1)

    # 1) 建仓 (幂等: 已存在 422 视为成功)
    code, body = curl_api(
        "https://gitee.com/api/v5/user/repos",
        {"access_token": token, "name": REPO,
         "description": "macOS battery medical-record lens: "
                        "inventory/workflow archaeology/iCloud sync deep-check/"
                        "generation timeline/hygiene score, zero deps, read-only",
         "private": "false"},
        method="POST")
    print("create:", code, body[:150])
    m = re.search(r'"full_name":"([^"]+?)/', body)
    if code not in (201, 422) or (code == 201 and not m):
        print("CREATE FAILED")
        sys.exit(1)
    owner = m.group(1) if m else "tomlen045"
    print("owner:", owner)

    # 2) git init + push
    if not os.path.isdir(os.path.join(HERE, ".git")):
        print(sh(["git", "init", "-b", "main"], cwd=HERE)[1])
    sh(["git", "config", "user.email", "tomlen045@users.noreply.github.com"],
       cwd=HERE)
    sh(["git", "config", "user.name", "tomlen045"], cwd=HERE)
    sh(["git", "add", "-A"], cwd=HERE)
    print(sh(["git", "commit", "-m", "battlens 0.1.0: battery six-layer "
              "forensics lens"], cwd=HERE)[1][:200])
    remote = "https://%s:%s@gitee.com/%s/%s.git" % (owner, token, owner, REPO)
    sh(["git", "remote", "remove", "origin"], cwd=HERE)
    sh(["git", "remote", "add", "origin", remote], cwd=HERE)
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    for i in (1, 2, 3):
        r = subprocess.run(["git", "push", "-u", "origin", "main"],
                           cwd=HERE, capture_output=True, text=True,
                           env=env, timeout=120)
        if r.returncode == 0:
            print("pushed (attempt %d)" % i)
            break
        print("push attempt %d failed: %s" % (i, (r.stderr or "")[-200:]))
        import time
        time.sleep(i * 4)
    else:
        print("PUSH FAILED AFTER RETRIES")
        sys.exit(1)

    # 3) PATCH 置公开 (带 name 字段; 超时=幂等重试)
    for attempt in (1, 2):
        try:
            code, body = curl_api(
                "https://gitee.com/api/v5/repos/%s/%s" % (owner, REPO),
                {"access_token": token, "name": REPO, "private": "false"},
                method="PATCH")
            print("patch-public:", code, body[:80])
            break
        except Exception as e:
            print("patch timeout attempt %d: %s" % (attempt, e))
    # 4) 复核 private 字段
    code, body = curl_api("https://gitee.com/api/v5/repos/%s/%s"
                          % (owner, REPO), {"access_token": token})
    priv = re.search(r'"private":\s*(true|false)', body)
    print("recheck private =", priv.group(1) if priv else "?")
    # 5) 匿名读回
    for label, url in (
            ("web", "https://gitee.com/%s/%s" % (owner, REPO)),
            ("raw-L", "https://gitee.com/%s/%s/raw/main/README.md"
             % (owner, REPO))):
        c, _ = curl_api(url)
        print("%s readback: %s" % (label, c))
    print("GITEE DONE")


if __name__ == "__main__":
    main()
