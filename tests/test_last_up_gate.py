#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""「已提速」判定门槛测试（1.3.9）。

背景（2026-12-05 实测）：断电重启后 /var/run 被清空，status.json 里的
last_up 归零，而迅雷服务端仍可能返回 is_speedup=true（云端会话挂在旧 IP
上）。旧实现只要 is_speedup=true 就写 running / 跳过下发，于是界面显示
「提速中」却没有任何实际下发，用户点「提速」也没有反应，且看不到
「最近提速时间」。

1.3.9 起，「已提速」必须同时满足：
  A 服务端 is_speedup=true
  B 本机有下发记录 last_up>0
缺少 B 时写 stale（界面显示「状态待确认」），并且 do_up 必须真正下发
v1/open，而不是跳过。

用法：python3 tests/test_last_up_gate.py
"""
import pathlib
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC = ROOT / "luci-app-neokuainiao" / "root" / "usr" / "libexec" / "neokuainiao" / "kpn2.sh"
MARKER = "# ------------------------------- 入口"

PASS = 0
FAIL = []


def check(name, cond, detail=""):
    global PASS
    if cond:
        PASS += 1
        print("  ok   %s" % name)
    else:
        FAIL.append(name)
        print("  FAIL %s  %s" % (name, detail))


def load_stub():
    text = SRC.read_text(encoding="utf-8")
    if MARKER not in text:
        raise RuntimeError("kpn2.sh 找不到入口分隔标记，测试需要同步更新")
    return text.split(MARKER)[0]


HARNESS = r"""
set +u
export KPN_CRED_DIR="__TD__/cred"
export KPN_RUN_DIR="__TD__/run"
mkdir -p "$KPN_CRED_DIR" "$KPN_RUN_DIR"
KPN2_LIB=1 . "__SRC__"

CALLS="$KPN_RUN_DIR/calls"
: > "$CALLS"

# --- 桩 ---
_log()  { :; }
_warn() { :; }
_die()  { echo "DIE: $*"; exit 9; }
logger() { :; }
_load_cred() { KP_USERID=104766191; KP_TOKEN=tok; }
_inherit_state() { :; }
_ensure_token() { return 0; }
_cred_hint() { echo hint; }
_query_status() {
  IS_SPEEDUP="$FAKE_SPEEDUP"
  CUR_DOWN=204800; MAX_DOWN=512000; UP_CUR=40960; UP_SUPPORTED=1
  return 0
}
_state_write() { echo "STATE=$1" >> "$CALLS"; }
_do_open()  { echo "OPEN"  >> "$CALLS"; LAST_UP=$(date +%s); return 0; }
_do_close() { echo "CLOSE" >> "$CALLS"; return 0; }

LAST_UP=$FAKE_LAST_UP
BOOST_OK=$FAKE_BOOST_OK
__ACTION__
echo "STALEMSG=$STALE_MSG"
echo "---CALLS---"
cat "$CALLS"
"""


def run_case(action, speedup="true", last_up=0, boost_ok=1):
    import tempfile
    with tempfile.TemporaryDirectory(prefix="kp-gate-") as td:
        cmd = (HARNESS.replace("__TD__", td)
                     .replace("__SRC__", str(SRC))
                     .replace("__ACTION__", action))
        env_prefix = (
            'FAKE_SPEEDUP="%s"; FAKE_LAST_UP="%s"; FAKE_BOOST_OK="%s"; '
            % (speedup, last_up, boost_ok)
        )
        p = subprocess.run(["sh", "-c", env_prefix + cmd],
                           capture_output=True, text=True, errors="replace", timeout=30)
        out = p.stdout
        if "---CALLS---" in out:
            body, calls = out.split("---CALLS---", 1)
        else:
            body, calls = out, ""
        states = [l.split("=", 1)[1].strip() for l in calls.splitlines()
                  if l.startswith("STATE=")]
        opened = "OPEN" in calls
        return body.strip(), states, opened, p


def main():
    if not SRC.exists():
        print("找不到 %s" % SRC)
        return 2

    print("[A] 守护：服务端说已提速，但本机无记录（重启后）→ 不得写 running")
    body, states, opened, p = run_case("do_run_once", speedup="true", last_up=0)
    check("state=stale", states[-1:] == ["stale"], states)
    check("不自动下发 v1/open", not opened, body)

    print("[B] 守护：服务端已提速且本机有记录 → running 且不重复下发")
    body, states, opened, p = run_case("do_run_once", speedup="true", last_up=1796400000)
    check("state=running", states[-1:] == ["running"], states)
    check("不重复下发", not opened, body)

    print("[C] 点击提速：本机无记录时必须真下发，并写 up")
    body, states, opened, p = run_case("do_up", speedup="true", last_up=0, boost_ok=1)
    check("调用了 v1/open", opened, body)
    check("state=up", states[-1:] == ["up"], states)

    print("[D] 点击提速：已确认提速 → 跳过，不制造新会话")
    body, states, opened, p = run_case("do_up", speedup="true", last_up=1796400000, boost_ok=1)
    check("未调用 v1/open", not opened, body)
    check("state=running", states[-1:] == ["running"], states)

    print("[E] 点击提速：服务端已提速但本地 BOOST_OK=0 → 仍要下发")
    body, states, opened, p = run_case("do_up", speedup="true", last_up=1796400000, boost_ok=0)
    check("调用了 v1/open", opened, body)
    check("state=up", states[-1:] == ["up"], states)

    print("[F] status：无记录 → stale；有记录 → running")
    body, states, opened, p = run_case("do_status", speedup="true", last_up=0)
    check("stale", states[-1:] == ["stale"], states)
    body, states, opened, p = run_case("do_status", speedup="true", last_up=1796400000)
    check("running", states[-1:] == ["running"], states)

    print("[G] 未提速时不受影响：down")
    body, states, opened, p = run_case("do_run_once", speedup="false", last_up=0)
    check("state 不是 running/stale", states[-1:] not in (["running"], ["stale"]), states)

    print("[H] stale 提示文案可读")
    body, states, opened, p = run_case("do_status", speedup="true", last_up=0)
    check("提示含「立即提速」", "立即提速" in body, body[:120])
    check("提示点明本机无记录", "本机没有提速记录" in body, body[:120])

    print()
    if FAIL:
        print("失败 %d 项：%s" % (len(FAIL), "、".join(FAIL)))
        return 1
    print("通过 %d 项，全部通过" % PASS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
