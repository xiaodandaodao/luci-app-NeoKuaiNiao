#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""kpn2.sh 1.3.3 的「账号密码登录」桩测试（不联网、不碰路由器）。

背景：新 SSO（@xbase/sso）的登录是两步：
  1) POST /v1/shield/captcha/init
     {client_id, action:"POST:/v1/auth/signin", device_id, meta:{username}}
     → {"captcha_token":"ck0...", "expires_in":300}
     这是「静默盾」令牌，不需要用户识别图片，但**绑定 meta.username**：
     第二次实测不带 meta 时服务端会答 4002 captcha_invalid（meta.username expect X）。
  2) POST /v1/auth/signin {client_id, username, password, captcha_token}
     → credentials（access_token / expires_in / sub）或业务错误

覆盖五组：
  A  取 captcha token 失败 → STAGE=error，且密码文件被删除
  B  账号密码错误（4022）→ 映射为中文提示，回传字段名便于排障
  C  登录成功 → 写入 cred.env（token + user_id），保留原有其他字段
  D  JSON 转义：密码含 " 与 \\ 时请求体仍然合法
  E  没有密码 → 直接报错，一个请求都不发

用法：python3 tests/test_login_password.py
"""
import json
import pathlib
import subprocess
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC = ROOT / "root" / "usr" / "libexec" / "neokuainiao" / "kpn2.sh"

PASS = 0
FAIL = []


def b64url(raw: bytes) -> str:
    import base64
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


def run_case(responses, script, password="probe_pass_x", existing_token=True):
    """responses 依次被假 curl 消费；返回 (进程, curl 次数, cred.env, 密码文件是否还在)"""
    with tempfile.TemporaryDirectory(prefix="kp-login-") as td:
        tdp = pathlib.Path(td)
        resp_dir = tdp / "resp"
        resp_dir.mkdir()
        for i, r in enumerate(responses, 1):
            (resp_dir / str(i)).write_text(r)
        cred_dir = tdp / "cred"
        run_dir = tdp / "run"
        cred_dir.mkdir()
        run_dir.mkdir()
        token = jwt(int(time.time()) + 3600) if existing_token else ""
        (cred_dir / "cred.env").write_text(
            "KP_TOKEN='%s'\nKP_USERID='104766191'\nKP_PORTAL_IP='1.2.3.4'\n" % token
        )
        if password is not None:
            (run_dir / "login.pw").write_text(password)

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
                           errors="replace", timeout=30)
        calls = resp_dir / "calls.log"
        n_calls = len(calls.read_text().strip().splitlines()) if calls.exists() else 0
        log = calls.read_text() if calls.exists() else ""
        cred = (cred_dir / "cred.env").read_text() if (cred_dir / "cred.env").exists() else ""
        pw_left = (run_dir / "login.pw").exists()
        return p, n_calls, cred, pw_left, log


def main():
    if not SRC.exists():
        print(f"找不到 {SRC}")
        return 2
    now = int(time.time())

    print("[A] 取 captcha token 失败")
    p, n, cred, pw_left, _ = run_case([""], 'do_login_password probe_user_x; echo "RC=$?"')
    check("STAGE=error", "STAGE=error" in p.stdout, p.stdout)
    check("提示验证令牌失败", "验证令牌" in p.stdout, p.stdout)
    check("只发 1 个请求", n == 1, f"{n} 次")
    check("密码文件已删除", pw_left is False, "仍残留")

    print("[B] 账号或密码错误（4022）")
    p, n, cred, pw_left, log = run_case(
        [json.dumps({"captcha_token": "ck0.fake", "expires_in": 300}),
         json.dumps({"error": "invalid_account_or_password", "error_code": 4022,
                     "error_description": "verification failed"})],
        'do_login_password probe_user_x; echo "RC=$?"')
    check("STAGE=error", "STAGE=error" in p.stdout, p.stdout)
    check("ERRORCODE=4022", "ERRORCODE=4022" in p.stdout, p.stdout)
    check("提示中文化", "账号或密码错误" in p.stdout, p.stdout)
    check("回传字段名（不含值）", "DEBUG_KEYS=error,error_code" in p.stdout, p.stdout)
    check("两次请求（captcha + signin）", n == 2, f"{n} 次")
    check("凭证未被破坏", "KP_PORTAL_IP='1.2.3.4'" in cred, cred[:100])
    check("密码文件已删除", pw_left is False, "仍残留")
    check("signin 打到 /v1/auth/signin", "/v1/auth/signin" in log, log[:200])

    print("[C] 登录成功")
    newtok = jwt(now + 7200)
    p, n, cred, pw_left, _ = run_case(
        [json.dumps({"captcha_token": "ck0.fake", "expires_in": 300}),
         json.dumps({"token_type": "Bearer", "access_token": newtok,
                     "expires_in": 7200, "sub": "104766191"})],
        'do_login_password probe_user_x; echo "RC=$?"')
    check("STAGE=ok", "STAGE=ok" in p.stdout, p.stdout)
    check("新 token 写入 cred.env", newtok in cred, cred[:120])
    check("user_id 保留", "KP_USERID='104766191'" in cred, cred)
    check("原字段保留", "KP_PORTAL_IP='1.2.3.4'" in cred, cred)
    check("TTL 约 7200s", "TTL=71" in p.stdout or "TTL=72" in p.stdout, p.stdout)
    check("密码文件已删除", pw_left is False, "仍残留")

    print("[D] 密码含特殊字符的 JSON 转义")
    p, _, _, _, _ = run_case([], r'''printf '%s\n' "$(_jesc 'a"b\c')"''', password=None)
    check('双引号转义为 \\"', 'a\\"b' in p.stdout, p.stdout)
    check('反斜杠转义为 \\\\', '\\\\' in p.stdout, p.stdout)

    print("[E] 没有密码时不发请求")
    p, n, cred, _, _ = run_case([], 'do_login_password probe_user_x; echo "RC=$?"', password=None)
    check("STAGE=error", "STAGE=error" in p.stdout, p.stdout)
    check("提示没有收到密码", "没有收到密码" in p.stdout, p.stdout)
    check("零请求", n == 0, f"{n} 次")

    print()
    if FAIL:
        print(f"失败 {len(FAIL)} 项：" + ", ".join(FAIL))
        return 1
    print(f"通过 {PASS} 项，全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
