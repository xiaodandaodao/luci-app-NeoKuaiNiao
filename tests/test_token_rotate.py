#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""kpn2.sh 1.3.2 的「授权码自轮换」桩测试（不联网、不碰路由器）。

背景：迅雷官方网页端是公开客户端，localStorage 里根本没有 refresh_token，
所以 1.3.1 的 refresh 续期在实际环境永远拿不到凭证。1.3.2 改成两步自轮换：
  1) POST /v1/user/authorize（Bearer 当前 token）→ code
  2) POST /v1/auth/token grant_type=authorization_code + PKCE → 新 access_token

覆盖五组：
  A  _pkce 生成合法 S256 对（43 字符 verifier / 43 字符 challenge / 两者不同）
  B  _do_rotate 成功：token 更新、写回 cred.env、不破坏其他字段
  C  自己已过期：不发任何请求，直接报 token_expired
  D  换授权码失败：进入 15 分钟退避，退避期内不再打服务端
  E  换 token 失败：KP_TOKEN 保持原值（不能写坏凭证）
  F  _api_post 遇 ret=16：自动轮换并重试一次
  G  长驻守护跨轮续期：1.3.7-3 的进程级一次性标记会「终生只续期一次」，
     下一轮直接假成功，token 两小时后过期即永久锁死（1.3.7-5 回归）

用法：python3 tests/test_token_rotate.py
"""
import base64
import json
import os
import pathlib
import re
import subprocess
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
# KPN2_SRC 可指向任意历史/候选脚本，便于「旧版本应当失败」的对照回归
SRC = pathlib.Path(os.environ.get("KPN2_SRC")
                   or ROOT / "luci-app-neokuainiao" / "root" / "usr" / "libexec" / "neokuainiao" / "kpn2.sh")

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


def run_case(responses, script, token_ttl=3600, timeout=30):
    """responses 依次被假 curl 消费；返回 (进程, curl 次数, cred.env 内容)"""
    with tempfile.TemporaryDirectory(prefix="kp-rotate-") as td:
        tdp = pathlib.Path(td)
        resp_dir = tdp / "resp"
        resp_dir.mkdir()
        for i, r in enumerate(responses, 1):
            (resp_dir / str(i)).write_text(r)
        cred_dir = tdp / "cred"
        run_dir = tdp / "run"
        cred_dir.mkdir()
        run_dir.mkdir()
        # 注意：故意不带 refresh_token —— 复现真实浏览器导出的形态
        (cred_dir / "cred.env").write_text(
            "KP_TOKEN='%s'\nKP_USERID='104766191'\nKP_PORTAL_IP='1.2.3.4'\n"
            % jwt(int(time.time()) + token_ttl)
        )
        harness = f"""
set +u
export KPN_CRED_DIR="{cred_dir}"
export KPN_RUN_DIR="{run_dir}"
KPN2_LIB=1 . "{SRC}"
RESP_DIR="{resp_dir}"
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
        rot_fail = (run_dir / "rotate_fail.ts").exists()
        return p, n_calls, cred, rot_fail


def main():
    if not SRC.exists():
        print(f"找不到 {SRC}")
        return 2
    now = int(time.time())

    print("[A] PKCE 生成")
    p, _, _, _ = run_case([], '''
set -- $(_pkce)
echo "VLEN=${#1}"; echo "CLEN=${#2}"; echo "METHOD=$3"; echo "SAME=$([ "$1" = "$2" ] && echo yes || echo no)"
echo "URLSAFE=$(printf %s "$2" | tr -d 'A-Za-z0-9_-' | wc -c)"
''')
    out = p.stdout
    check("verifier 43 字符", "VLEN=43" in out, out)
    check("challenge 43 字符", "CLEN=43" in out, out)
    check("method=S256", "METHOD=S256" in out, out)
    check("challenge != verifier", "SAME=no" in out, out)
    # macOS 的 BSD wc -c 会把计数右对齐补空格（"URLSAFE=       0"），
    # 直接子串匹配会假失败；这里用正则容忍空白。
    check("base64url 无非法字符", bool(re.search(r"URLSAFE=\s*0\b", out)), out)

    print("[B] 自轮换成功")
    fresh = jwt(now + 7200)
    p, n, cred, _ = run_case(
        [json.dumps({"code": "a1.fakecode", "scope": "profile user sso", "expires_in": 120}),
         json.dumps({"token_type": "Bearer", "access_token": fresh, "expires_in": 7200})],
        '_do_rotate; echo "RC=$?"; echo "NEWTTL=$(_token_ttl)"')
    check("返回 0", "RC=0" in p.stdout, p.stdout.strip())
    check("新 token 写入 cred.env", fresh in cred, cred[:120])
    check("原字段保留（KP_PORTAL_IP）", "KP_PORTAL_IP='1.2.3.4'" in cred, cred)
    check("两步各一次请求", n == 2, f"curl 调用 {n} 次")
    ttl_line = [l for l in p.stdout.splitlines() if l.startswith("NEWTTL=")]
    check("轮换后寿命约 7200s", ttl_line and 7190 <= int(ttl_line[0][7:]) <= 7200, ttl_line)

    print("[C] 自身已过期不轮换")
    p, n, _, rot_fail = run_case([], '_do_rotate; echo "RC=$?"; echo "ERRNO=$ERRNO"', token_ttl=-60)
    check("不发请求", n == 0, f"curl 调用 {n} 次")
    check("errno=token_expired", "ERRNO=token_expired" in p.stdout, p.stdout.strip())
    check("不写退避标记", not rot_fail, "rotate_fail.ts 被创建")

    print("[D] 换授权码失败 → 退避")
    p, n, _, rot_fail = run_case(
        [json.dumps({"error": "unauthenticated", "error_code": 16,
                     "error_description": "Authorize failed"})],
        '_do_rotate; echo "RC=$?"; _do_rotate; echo "RC2=$? ERR2=$ERRNO"')
    check("首次失败 rc!=0", "RC=1" in p.stdout, p.stdout.strip())
    check("生成退避标记", rot_fail, "无 rotate_fail.ts")
    check("退避期内不再请求（仍 1 次）", n == 1, f"curl 调用 {n} 次")
    check("第二次报 rotate_backoff", "ERR2=rotate_backoff" in p.stdout, p.stdout.strip())

    print("[E] 换 token 失败不清空原 token")
    p, n, cred, _ = run_case(
        [json.dumps({"code": "a1.fakecode"}),
         json.dumps({"error": "invalid_grant", "error_code": 4126,
                     "error_description": "invalid code_verifier"})],
        '_do_rotate; echo "RC=$?"; echo "LENBEFORE=${#KP_TOKEN}"')
    check("rc!=0", "RC=1" in p.stdout, p.stdout.strip())
    tok_kept = cred.split("KP_TOKEN='")[1].split("'")[0] if "KP_TOKEN='" in cred else ""
    check("cred.env 仍保留原 token（未被清空）", len(tok_kept) > 100 and tok_kept.count(".") == 2, cred[:80])
    check("错误信息带上服务端描述", "invalid code_verifier" in p.stderr, p.stderr[-200:])

    print("[F] _api_post ret=16 自动轮换重试")
    fresh2 = jwt(now + 7200)
    p, n, cred, _ = run_case(
        [json.dumps({"ret": 16, "msg": "登录失效"}),
         json.dumps({"code": "a1.fakecode"}),
         json.dumps({"access_token": fresh2, "expires_in": 7200}),
         json.dumps({"ret": 0, "data": {"is_speedup": True}})],
        '''BODY=$(_api_post v1/open '{"user_id":"104766191"}')
echo "BODY=$BODY"''')
    check("最终返回 ret=0", '"ret": 0' in p.stdout, p.stdout.strip()[:200])
    check("共 4 次请求（open→code→token→open）", n == 4, f"curl 调用 {n} 次")
    check("新 token 已落盘", fresh2 in cred, cred[:80])

    print("[G] 长驻守护跨轮续期（回归：进程级一次性标记）")
    t1 = jwt(now + 7200)
    t2 = jwt(now + 6900)   # 故意与 t1 不同，避免断言被相同串「蒙对」
    p, n, cred, _ = run_case(
        [json.dumps({"code": "c1"}), json.dumps({"access_token": t1}),
         json.dumps({"code": "c2"}), json.dumps({"access_token": t2})],
        '''export KPN_ROTATE_MIN_GAP=1
_do_rotate; echo "RC1=$?"
_do_rotate; echo "RC2=$?"
sleep 2
_do_rotate; echo "RC3=$?"''')
    check("同一轮内第二次被去抖（首轮 2 次请求）", "RC2=0" in p.stdout, p.stdout.strip())
    check("跨轮（>窗口）仍能真正轮换：共 4 次请求", n == 4, f"curl 调用 {n} 次")
    check("第二次轮换的 token 已落盘", t2 in cred, cred[:120])

    print()
    print(f"通过 {PASS} 项" + (f"，失败 {len(FAIL)} 项：{FAIL}" if FAIL else "，全部通过"))
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
