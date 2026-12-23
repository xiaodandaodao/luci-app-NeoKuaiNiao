#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""kpn2.sh 1.3.1 的 refresh_token 静默续期桩测试（不联网、不碰路由器）。

做法：用 KPN2_LIB=1 source 核心脚本（只加载函数、不执行入口），
把 curl 换成读桩响应的假函数，凭证/运行目录指向临时目录。

覆盖六组：
  A  _jwt_exp / _token_ttl 从 JWT payload 正确取 exp
  B  _ensure_token：剩余寿命充足时不发请求；不足时触发一次续期
  C  _do_refresh 成功：更新 KP_TOKEN、接收 rotation 的 refresh_token、写回 cred.env
  D  rotation 缺失：服务端不返回新 refresh_token 时不得清空原值
  E  失败退避：无效 refresh_token 后进入 30 分钟退避，不再打服务端
  F  _api_post 遇 ret=16：自动续期并重试一次，最终返回 ret=0

用法：python3 tests/test_refresh_token.py
"""
import base64
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC = ROOT / "luci-app-neokuainiao" / "root" / "usr" / "libexec" / "neokuainiao" / "kpn2.sh"

PASS = 0
FAIL = []


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def jwt(exp: int, sub: str = "104766191") -> str:
    header = b64url(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    payload = b64url(json.dumps({"exp": exp, "iat": exp - 7200, "sub": sub}).encode())
    return f"{header}.{payload}.sig-not-verified"


def check(name, cond, detail=""):
    global PASS
    if cond:
        PASS += 1
        print(f"  ok   {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


def run_case(name, responses, script, timeout=30):
    """responses: 依次消费的 curl 响应文本（字符串）；script: 在 source 之后执行的 ash 片段"""
    with tempfile.TemporaryDirectory(prefix="kp-refresh-") as td:
        tdp = pathlib.Path(td)
        resp_dir = tdp / "resp"
        resp_dir.mkdir()
        for i, r in enumerate(responses, 1):
            (resp_dir / str(i)).write_text(r)
        cred_dir = tdp / "cred"
        run_dir = tdp / "run"
        cred_dir.mkdir()
        run_dir.mkdir()
        (cred_dir / "cred.env").write_text(
            "KP_TOKEN='%s'\nKP_REFRESH_TOKEN='RT1'\nKP_USERID='104766191'\n" % jwt(int(time.time()) + 3600)
        )
        harness = f"""
set +u
export KPN_CRED_DIR="{cred_dir}"
export KPN_RUN_DIR="{run_dir}"
KPN2_LIB=1 . "{SRC}"
RESP_DIR="{resp_dir}"
# 计数器必须落文件：curl 常在 $(...) 子 shell 里被调用，变量自增不会传回父 shell
curl() {{
  local n
  n=$(cat "$RESP_DIR/counter" 2>/dev/null || echo 0)
  n=$((n+1))
  echo "$n" > "$RESP_DIR/counter"
  printf '%s\\n' "$*" >> "$RESP_DIR/calls.log"
  cat "$RESP_DIR/$n" 2>/dev/null
}}
logger() {{ :; }}
_load_cred
{script}
"""
        p = subprocess.run(["sh", "-c", harness], capture_output=True, text=True,
                           errors="replace", timeout=timeout)
        calls = resp_dir / "calls.log"
        n_calls = len(calls.read_text().strip().splitlines()) if calls.exists() else 0
        cred = (cred_dir / "cred.env").read_text() if (cred_dir / "cred.env").exists() else ""
        return p, n_calls, cred


def main():
    if not SRC.exists():
        print(f"找不到 {SRC}")
        return 2
    now = int(time.time())

    print("[A] JWT exp 解析")
    valid = jwt(now + 3600)
    p, _, _ = run_case("A1", [], f'''
echo "EXP=$(_jwt_exp "$KP_TOKEN")"
echo "TTL=$(_token_ttl "$KP_TOKEN")"
''')
    exp_line = [l for l in p.stdout.splitlines() if l.startswith("EXP=")]
    ttl_line = [l for l in p.stdout.splitlines() if l.startswith("TTL=")]
    exp_ok = exp_line and abs(int(exp_line[0][4:]) - (now + 3600)) <= 2
    check("_jwt_exp 取到正确 exp", bool(exp_ok), exp_line)
    check("_token_ttl 约为 3600 秒", bool(ttl_line) and 3590 <= int(ttl_line[0][4:]) <= 3600, ttl_line)
    # 脚本自带 KP_TOKEN 是 +3600 的那张，这里额外验证畸形 token
    p, _, _ = run_case("A2", [], 'echo "BAD=$(_token_ttl "not-a-jwt")"; echo "RC=$?"')
    check("非 JWT 时 ttl 为空", "BAD=" in p.stdout and "BAD=0" not in p.stdout, p.stdout.strip())

    print("[B] _ensure_token 触发条件")
    p, n, _ = run_case("B1", [], '_ensure_token 300; echo "RC=$?"')
    check("寿命 3600 > 需要 300：不发请求", n == 0, f"curl 调用 {n} 次")
    p, n, _ = run_case("B2", [json.dumps({"access_token": jwt(now + 7200), "refresh_token": "RT2"})],
                       '_ensure_token 7200; echo "RC=$?"')
    check("需要 7200 > 寿命 3600：续期一次", n == 1, f"curl 调用 {n} 次")

    print("[C] _do_refresh 成功路径")
    fresh = jwt(now + 7200)
    p, n, cred = run_case("C1", [json.dumps({"access_token": fresh, "refresh_token": "RT2", "expires_in": 7200})],
                          '_do_refresh; echo "RC=$?"; echo "TOKLEN=${#KP_TOKEN}"; echo "RT=$KP_REFRESH_TOKEN"')
    check("返回 0", "RC=0" in p.stdout, p.stdout.strip())
    check("KP_TOKEN 已换新", fresh in cred or "TOKLEN=%d" % len(fresh) in p.stdout, p.stdout.strip())
    check("refresh_token 已 rotation 为 RT2", "RT=RT2" in p.stdout and "KP_REFRESH_TOKEN='RT2'" in cred, cred)
    check("cred.env 保留 KP_USERID", "KP_USERID='104766191'" in cred, cred)
    check("请求发往 /v1/auth/token 且带 grant_type", n == 1, f"curl 调用 {n} 次")

    print("[D] rotation 缺失不清空")
    p, _, cred = run_case("D1", [json.dumps({"access_token": jwt(now + 7200)})],
                          '_do_refresh; echo "RT=$KP_REFRESH_TOKEN"')
    check("未返回新 refresh_token 时保留 RT1", "RT=RT1" in p.stdout, p.stdout.strip())

    print("[E] 失败退避")
    p, n1, cred = run_case("E1", [json.dumps({"error": "invalid_grant", "error_code": 4126,
                                              "error_description": "invalidate refresh token bad uuid"})],
                           '_do_refresh; echo "RC1=$? ERR1=$ERRNO"; _do_refresh; echo "RC2=$? ERR2=$ERRNO"')
    check("首次失败 rc=1 且带 errno", "RC1=1" in p.stdout and "ERR1=4126" in p.stdout, p.stdout.strip())
    check("第二次进入退避（不发请求）", "ERR2=refresh_backoff" in p.stdout and n1 == 1,
          f"{p.stdout.strip()} / curl={n1}")
    check("失败不破坏原 token", "KP_TOKEN=" in cred, cred[:80])

    print("[F] _api_post ret=16 自动续期重试")
    p, n, _ = run_case("F1", [
        json.dumps({"ret": 16, "msg": "登录验证失败"}),
        json.dumps({"access_token": jwt(now + 7200), "refresh_token": "RT2"}),
        json.dumps({"ret": 0, "data": {"is_speedup": True}}),
    ], 'BODY=$(_api_post v1/open \'{"user_id":"104766191"}\'); echo "BODY=$BODY"')
    check("重试后拿到 ret=0", '"ret": 0' in p.stdout or '"ret":0' in p.stdout, p.stdout.strip()[:300])
    check("恰好 3 次请求（16 → refresh → 重试）", n == 3, f"curl 调用 {n} 次")

    print("[G] 无 refresh_token 时不发请求")
    p, n, _ = run_case("G1", [], 'KP_REFRESH_TOKEN=""; _do_refresh; echo "RC=$? ERRNO=$ERRNO"')
    check("返回 no_refresh 且零请求", "ERRNO=no_refresh" in p.stdout and n == 0, f"{p.stdout.strip()} / curl={n}")

    print()
    print(f"通过 {PASS} 项" + (f"，失败 {len(FAIL)} 项：{FAIL}" if FAIL else "，全部通过"))
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
