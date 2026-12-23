#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""kpn.sh 1.2.3 的 2204 快速退避 / 通道清理 桩测试（不联网、不碰路由器）。

做法：把 kpn.sh 末尾的命令入口截掉，其余函数原样内联进一个 ash 脚本，
再覆盖 HTTP / 状态文件 / sleep / 日志等副作用函数，通过 stdin 交给 sh 跑。
覆盖三组：
  A  daemon 分支调度（退出码 -> sleep 秒数、heal 触发时机）
  B  _heal_on_2204 的真实行为（recover 只在通道已关闭时下发）
  C  do_run_once 的退出码（2204 -> 4，513 -> 3，711 -> 2，成功 -> 0）

用法：python3 tests/test_2204_retry.py
"""
import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC = ROOT / "luci-app-neokuainiao" / "root" / "usr" / "libexec" / "neokuainiao" / "kpn.sh"
MARKER = "# ------------------------------- 入口"

COMMON = r"""
set +u
_cfg_def() {
  case "$1" in
    interval)   printf '%s' "${CFG_INTERVAL:-300}" ;;
    enabled)    printf '1' ;;
    fail_retry) printf '%s' "${CFG_FAIL_RETRY:-130}" ;;
    heal_after) printf '%s' "${CFG_HEAL_AFTER:-2}" ;;
    *)          printf '' ;;
  esac
}
_enabled() { return 0; }
_load_cred() { :; }
_save_cred() { :; }
_inherit_state() { :; }
_inherit_last_up() { :; }
_log() { echo "LOG: $*"; }
_warn() { echo "WARN: $*"; }
_die() { echo "DIE: $*"; exit 1; }
_state_write() { echo "STATE: $1"; }
"""

DAEMON_MOCKS = r"""
_heal_on_2204() { echo "HEAL: closed=$1 n=$2"; }
SEQ_I=0
do_run_once() {
  SEQ_I=$((SEQ_I+1))
  _rc=$(printf '%s' "$SEQ" | cut -d' ' -f"$SEQ_I")
  return "$_rc"
}
SLEEPS=0
sleep() {
  echo "SLEEP: $1"
  SLEEPS=$((SLEEPS+1))
  [ "$SLEEPS" -ge "$MAX_ROUNDS" ] && exit 0
}
do_daemon
"""

HEAL_MOCKS = r"""
_do_recover() { echo "RECOVER"; }
_renew_session() {
  echo "RENEW"
  if [ "${RENEW_FAIL:-0}" = "1" ]; then ERRNO="718"; return 1; fi
  return 0
}
KP_SESSION='sess'; KP_PORTAL_IP='1.2.3.4'; KP_PORTAL_API_PORT='81'
KP_USERID='test'; KP_LOGINKEY='key'
_heal_on_2204 "$CLOSED" 2
echo "BOOST_OK=$BOOST_OK"
echo "ERRNO=$ERRNO"
"""

RUNONCE_MOCKS = r"""
_query_bandwidth() { CUR_DOWN=200; MAX_DOWN=500; KP_DIAL='dial'; return 0; }
_do_upgrade() {
  ERRNO="$MOCK_ERRNO"; MSG='mock'
  [ "$MOCK_ERRNO" = "0" ] && return 0
  return 1
}
_do_keepalive() { ERRNO="$MOCK_ERRNO"; MSG='mock'; return 1; }
KP_USERID='test'
if [ "${CASE_HEARTBEAT:-0}" = "1" ]; then
  BOOST_OK=1
  LAST_UP=$(( $(date +%s) - 200 ))
else
  BOOST_OK=0
  LAST_UP=0
fi
do_run_once
echo "RC=$?"
"""

DIAL_ACCOUNT_MOCKS = r"""
_get() { printf 'URL=%s\n' "$1" >&2; printf '{"errno":0}'; }
_vraw() { :; }
_jget() { case "$1" in errno) printf '0' ;; message) printf '' ;; esac; }
KP_PORTAL_IP='192.0.2.1'; KP_PORTAL_API_PORT='12180'
KP_PEERID='peer'; KP_USERID='user'; KP_SESSION='session'
APP_VER='1.0'; OS_FIELD='android-test'
KP_DIAL="${MOCK_DIAL:-2-051200000000}"
_do_upgrade
_do_keepalive
"""

PASSED = 0
FAILED = []


def load_stub():
    text = SRC.read_text(encoding="utf-8")
    if MARKER not in text:
        raise RuntimeError("kpn.sh 找不到入口分隔标记，测试需要同步更新")
    return text.split(MARKER)[0]


def run_sh(stub, mocks, env=None):
    full = stub + "\n" + COMMON + "\n" + mocks
    e = dict(os.environ)
    e.update(env or {})
    p = subprocess.run(["sh"], input=full, text=True, capture_output=True, env=e, timeout=20)
    return p


def check(name, cond, detail=""):
    global PASSED
    if cond:
        PASSED += 1
        print("  PASS  %s" % name)
    else:
        FAILED.append(name)
        print("  FAIL  %s  %s" % (name, detail))


def daemon_case(stub, name, seq, want_sleeps, want_heal=None, no_heal=False, **cfg):
    env = {
        "SEQ": seq,
        "MAX_ROUNDS": str(len(seq.split())),
        "CFG_FAIL_RETRY": cfg.get("fail_retry", "130"),
        "CFG_HEAL_AFTER": cfg.get("heal_after", "2"),
        "CFG_INTERVAL": cfg.get("interval", "300"),
    }
    p = run_sh(stub, DAEMON_MOCKS, env)
    sleeps = [ln.split(": ", 1)[1] for ln in p.stdout.splitlines() if ln.startswith("SLEEP: ")]
    heals = [ln.split(": ", 1)[1] for ln in p.stdout.splitlines() if ln.startswith("HEAL: ")]
    ok = sleeps == want_sleeps and p.returncode == 0
    detail = "sleeps=%s heals=%s rc=%s stderr=%s" % (sleeps, heals, p.returncode, p.stderr.strip())
    if want_heal is not None:
        ok = ok and want_heal in heals
    if no_heal:
        ok = ok and not heals
    check(name, ok, detail)


def main():
    stub = load_stub()
    print("kpn.sh 桩测试：%s" % SRC.name)

    print("\n[A] daemon 分支调度")
    daemon_case(stub, "单次 2204 退避 130s（旧版 300s）", "4", ["130"], no_heal=True)
    daemon_case(stub, "连续 2 次 2204 触发 heal", "4 4", ["130", "130"], want_heal="closed=0 n=2")
    daemon_case(stub, "513 后连续 2 次 2204，heal 带 closed=1", "3 4 4",
                ["130", "130", "130"], want_heal="closed=1 n=2")
    daemon_case(stub, "成功后计数清零，下一个 2204 不 heal", "4 0 4",
                ["130", "300", "130"], no_heal=True)
    daemon_case(stub, "其他失败仍 300s", "1", ["300"], no_heal=True)
    daemon_case(stub, "711 限流仍 130s", "2", ["130"], no_heal=True)
    daemon_case(stub, "正常轮按 interval 300s", "0", ["300"], no_heal=True)
    daemon_case(stub, "fail_retry=0 回退旧行为 300s", "4", ["300"], no_heal=True,
                fail_retry="0")
    daemon_case(stub, "fail_retry=60 被钳制到 130s", "4", ["130"], no_heal=True,
                fail_retry="60")
    daemon_case(stub, "fail_retry 非数字回落 130s", "4", ["130"], no_heal=True,
                fail_retry="abc")
    daemon_case(stub, "heal_after=0 关闭清理", "4 4", ["130", "130"], no_heal=True,
                heal_after="0")
    daemon_case(stub, "heal 后计数归零，第 4 次才再触发", "4 4 4 4",
                ["130", "130", "130", "130"], want_heal="closed=0 n=2")

    print("\n[B] _heal_on_2204 真实行为")
    for closed, want_recover, label in [("1", True, "通道已关闭"), ("0", False, "通道未确认关闭")]:
        p = run_sh(stub, HEAL_MOCKS, {"CLOSED": closed})
        out = p.stdout
        has_recover = "RECOVER" in out
        ok = (has_recover == want_recover and "RENEW" in out
              and "STATE: up_fail" in out and "BOOST_OK=0" in out and "ERRNO=2204" in out)
        check("%s：recover=%s + 续期 + 状态复位" % (label, want_recover), ok,
              "out=%s stderr=%s" % (out.strip().replace("\n", " | "), p.stderr.strip()))
    p = run_sh(stub, HEAL_MOCKS, {"CLOSED": "1", "RENEW_FAIL": "1"})
    check("续期失败时 errno 不被污染成 718", "ERRNO=2204" in p.stdout, p.stdout.strip())

    print("\n[C] 请求账号格式")
    for dial, want, label in [
        ("2-051200000000", "dial_account=051200000000", "2- 前缀仅在请求中剥除"),
        ("051200000000", "dial_account=051200000000", "无前缀账号保持不变"),
    ]:
        p = run_sh(stub, DIAL_ACCOUNT_MOCKS, {"MOCK_DIAL": dial})
        urls = [ln for ln in p.stderr.splitlines() if ln.startswith("URL=")]
        ok = p.returncode == 0 and len(urls) == 2 and all(want in ln for ln in urls)
        check(label, ok, "out=%s stderr=%s" % (p.stdout.strip().replace("\n", " | "), p.stderr.strip()))

    print("\n[D] do_run_once 退出码")
    cases = [
        ("upgrade 2204 -> 4", {"MOCK_ERRNO": "2204"}, "RC=4", "STATE: up_fail"),
        ("upgrade 513 -> 3", {"MOCK_ERRNO": "513"}, "RC=3", "STATE: keepalive_fail"),
        ("upgrade 711 -> 2", {"MOCK_ERRNO": "711"}, "RC=2", "STATE: running"),
        ("upgrade 成功 -> 0", {"MOCK_ERRNO": "0"}, "RC=0", "STATE: running"),
        ("心跳 2204 -> 4", {"MOCK_ERRNO": "2204", "CASE_HEARTBEAT": "1"}, "RC=4", "STATE: keepalive_fail"),
    ]
    for name, env, want_rc, want_state in cases:
        p = run_sh(stub, RUNONCE_MOCKS, env)
        ok = want_rc in p.stdout and want_state in p.stdout
        check(name, ok, "out=%s stderr=%s" % (p.stdout.strip().replace("\n", " | "), p.stderr.strip()))

    print("\n%d passed, %d failed" % (PASSED, len(FAILED)))
    if FAILED:
        for f in FAILED:
            print("  - %s" % f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
