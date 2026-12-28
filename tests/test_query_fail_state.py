#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""查询失败状态拆分 + init.d restart 不下发 close 的回归测试。

背景：
  1) 以前 _query_status 失败一律写 no_upgrade，页面显示「不支持提速」——令牌过期、
     断网都会让用户误以为线路不支持提速。现在拆成 auth_expired（ret=16 / 令牌
     过期）与 query_fail（网络无响应、其它服务端错误）。
  2) rc.common 的 restart = stop; start，而 stop_service 会下发 v1/close：保存设置、
     导入凭证都会先把提速关掉，再由守护重新下发。现在 restart 期间用标记跳过 down，
     只有显式 stop / 卸载 / 关机才恢复带宽。

用法：python3 tests/test_query_fail_state.py
"""
import json
import pathlib
import subprocess
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC = ROOT / "luci-app-neokuainiao" / "root" / "usr" / "libexec" / "neokuainiao" / "kpn2.sh"
INITD = ROOT / "luci-app-neokuainiao" / "root" / "etc" / "init.d" / "neokuainiao"

PASS = 0
FAIL = []


def check(name, cond, detail=""):
    global PASS
    if cond:
        PASS += 1
        print(f"  ok   {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


def run_sh(harness, timeout=30):
    return subprocess.run(["sh", "-c", harness], capture_output=True, text=True,
                          errors="replace", timeout=timeout)


def lib(cred_dir, run_dir):
    """source kpn2.sh 的函数库（不执行入口），并把 logger 打桩掉"""
    return f'''
export KPN_CRED_DIR="{cred_dir}"
export KPN_RUN_DIR="{run_dir}"
KPN2_LIB=1 . "{SRC}"
logger() {{ :; }}
'''


def main():
    if not SRC.exists() or not INITD.exists():
        print("找不到 kpn2.sh 或 init.d")
        return 2

    print("[A] _query_fail_state：登录态失效与其它失败分开")
    with tempfile.TemporaryDirectory(prefix="kp-qfs-") as td:
        p = run_sh(lib(f"{td}/cred", f"{td}/run") + r'''
for e in 16 token_expired no_token net 720 ""; do
  ERRNO="$e"; printf '%s=%s\n' "$e" "$(_query_fail_state)"
done
''')
        got = dict(line.split("=", 1) for line in p.stdout.strip().splitlines() if "=" in line)
        check("ret=16 → auth_expired", got.get("16") == "auth_expired", p.stdout + p.stderr)
        check("token_expired → auth_expired", got.get("token_expired") == "auth_expired", p.stdout)
        check("no_token → auth_expired", got.get("no_token") == "auth_expired", p.stdout)
        check("net → query_fail", got.get("net") == "query_fail", p.stdout)
        check("720 → query_fail", got.get("720") == "query_fail", p.stdout)
        check("空 errno → query_fail", got.get("") == "query_fail", p.stdout)

    print("[B] _query_status：无响应与 ret=16 的 errno/msg")
    with tempfile.TemporaryDirectory(prefix="kp-qfs-") as td:
        p = run_sh(lib(f"{td}/cred", f"{td}/run") + r'''
_ensure_token() { return 0; }
_api_get() { printf ''; }
_query_status; printf 'A rc=%s errno=%s msg=%s\n' "$?" "$ERRNO" "$MSG"
_api_get() { printf '%s' '{"ret":16,"msg":"登录失效"}'; }
_query_status; printf 'B rc=%s errno=%s msg=%s\n' "$?" "$ERRNO" "$MSG"
_api_get() { printf '%s' '{"ret":720,"msg":"已在其它网络提速"}'; }
_query_status; printf 'C rc=%s errno=%s msg=%s\n' "$?" "$ERRNO" "$MSG"
''')
        out = p.stdout
        a = [l for l in out.splitlines() if l.startswith("A ")]
        b = [l for l in out.splitlines() if l.startswith("B ")]
        c = [l for l in out.splitlines() if l.startswith("C ")]
        check("无响应 → rc=1 / errno=net", a and "rc=1 errno=net" in a[0], out + p.stderr)
        check("无响应 → msg 说明网络问题", a and "无响应" in a[0], out)
        check("ret=16 → errno=16", b and "rc=1 errno=16" in b[0], out)
        check("ret=16 → msg 带 ret 与服务端原文", b and "ret=16" in b[0] and "登录失效" in b[0], out)
        check("其它 ret → errno=720 且非 net", c and "rc=1 errno=720" in c[0], out)

    print("[C] do_run_once：查询失败写出的 state")
    for errno, want in (("16", "auth_expired"), ("net", "query_fail")):
        with tempfile.TemporaryDirectory(prefix="kp-qfs-") as td:
            cred = pathlib.Path(td) / "cred"
            cred.mkdir()
            (cred / "cred.env").write_text("KP_USERID='104766191'\n", encoding="utf-8")
            p = run_sh(lib(cred, f"{td}/run") + f'''
_query_status() {{ ERRNO="{errno}"; MSG="模拟失败"; return 1; }}
do_run_once >/dev/null 2>&1
printf 'rc=%s\n' "$?"
cat "$ST_FILE"
''')
            state = None
            for line in p.stdout.splitlines():
                if line.startswith("{"):
                    try:
                        state = json.loads(line)
                    except ValueError:
                        state = None
            check(f"errno={errno} → state={want}", bool(state) and state.get("state") == want,
                  p.stdout + p.stderr)

    print("[D] init.d：restart 不下发 close，显式 stop 才下发")
    with tempfile.TemporaryDirectory(prefix="kp-init-") as td:
        p = run_sh(f'''
procd_open_instance() {{ :; }}
procd_set_param() {{ :; }}
procd_close_instance() {{ :; }}
procd_add_reload_trigger() {{ :; }}
. "{INITD}"
RUN_DIR="{td}/run"; RESTART_FLAG="$RUN_DIR/restart.flag"
mkdir -p "$RUN_DIR"
CALLS="{td}/calls"; export CALLS
_neokuainiao_bin() {{ printf '%s' "{td}/kpn-stub"; }}
cat > "{td}/kpn-stub" <<'EOS'
#!/bin/sh
echo "kpn:$1" >> "$CALLS"
EOS
chmod +x "{td}/kpn-stub"
stop() {{ echo "stop" >> "$CALLS"; stop_service; }}
start() {{ echo "start" >> "$CALLS"; start_service; }}

: > "$CALLS"
restart
echo "flag_after_restart=$([ -f "$RESTART_FLAG" ] && echo yes || echo no)"
echo "--- restart 调用序列"; cat "$CALLS"

: > "$CALLS"
stop
echo "--- 显式 stop 调用序列"; cat "$CALLS"
''')
        out = p.stdout
        seq_restart = out.split("--- restart 调用序列", 1)[1].split("--- 显式 stop 调用序列", 1)[0].split()
        seq_stop = out.split("--- 显式 stop 调用序列", 1)[1].split()
        check("restart 依次 stop → start", seq_restart == ["stop", "start"], out + p.stderr)
        check("restart 期间不下发 down/close", "kpn:down" not in seq_restart, out)
        check("restart 结束后标记已删除", "flag_after_restart=no" in out, out)
        check("显式 stop 仍然下发 down（v1/close）", seq_stop == ["stop", "kpn:down"], out)

    print()
    if FAIL:
        print(f"有失败项：{PASS} 通过 / {len(FAIL)} 失败")
        for name in FAIL:
            print("  - " + name)
        return 1
    print(f"全部通过：{PASS} 项")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
