#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""「强制停止」回归测试（1.3.11）。

背景（2026-12-15 用户反馈）：升级固件未先关闭快鸟，重启后 /var/run 下的
status.json 被清空，服务端仍报已提速；界面停在「状态待确认」时普通
「停止提速」按钮被隐藏，想关也关不掉。即使能看到按钮，旧实现停止后
仍从旧状态文件继承 last_up>0，服务端只要还报 is_speedup=true，守护
下一轮就又把状态写回 running。

强制停止必须满足：
  A 不依赖当前状态，无条件下发 v1/close；
  B 清零 last_up / boost_ok，且状态文件不再继承旧 last_up；
  C 落 force_down 标记：标记存在时守护不查询、不下发、不写 running；
  D 用户点「立即提速」（do_up）或重启服务才解除标记；
  E close 失败 / 缺少 token 必须明确写 stop_fail 并返回非 0。

用法：python3 tests/test_force_down.py
"""
import json
import pathlib
import subprocess
import tempfile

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


HARNESS = r"""
set +u
export KPN_CRED_DIR="__TD__/cred"
export KPN_RUN_DIR="__TD__/run"
mkdir -p "$KPN_CRED_DIR" "$KPN_RUN_DIR"
__INIT__
KPN2_LIB=1 . "__SRC__"

CALLS="$KPN_RUN_DIR/calls"
: > "$CALLS"

_log()  { echo "$*"; }
_warn() { echo "WARN: $*"; }
_die()  { echo "DIE: $*"; exit 9; }
logger() { :; }
_load_cred() { KP_USERID=104766191; KP_TOKEN="${FAKE_TOKEN-tok}"; KP_REFRESH_TOKEN=; }
_ensure_token() { echo "ENSURE" >> "$CALLS"; return 0; }
_cred_hint() { echo hint; }
_query_status() {
  echo "QUERY" >> "$CALLS"
  IS_SPEEDUP="${FAKE_SPEEDUP:-true}"
  CUR_DOWN=204800; MAX_DOWN=512000; UP_CUR=40960; UP_SUPPORTED=1
  return 0
}
_do_open()  { echo "OPEN"  >> "$CALLS"; LAST_UP=$(date +%s); return 0; }
_do_close() {
  echo "CLOSE" >> "$CALLS"
  if [ "${FAKE_CLOSE_RC:-0}" = "0" ]; then ERRNO=""; MSG=""; return 0; fi
  ERRNO=999; MSG="mock close fail"; return 1
}
__ACTION__
rc=$?
echo "RC=$rc"
echo "---CALLS---"; cat "$CALLS"
echo "---STATE---"; cat "$KPN_RUN_DIR/status.json" 2>/dev/null
echo "---MARKER---"; [ -f "$KPN_RUN_DIR/force_down.flag" ] && echo YES || echo NO
"""

OLD_STATUS = ('{"ts":1,"state":"running","renew":"rotate","cur_down":204800,'
              '"max_down":512000,"up_cur":40960,"up_supported":1,"errno":"","msg":"",'
              '"province":"js","sp":"ctjs","dial":"","userid":"104766191",'
              '"has_session":"1","has_refresh":"0","token_ttl":-1,"token_exp":0,'
              '"last_up":1796400000,"boost_ok":1}')


def run_case(action, init_status=OLD_STATUS, env=""):
    with tempfile.TemporaryDirectory(prefix="kp-force-") as td:
        init = ('printf "%%s" \'%s\' > "$KPN_RUN_DIR/status.json"'
                % init_status) if init_status else ""
        cmd = (HARNESS.replace("__TD__", td)
                      .replace("__INIT__", init)
                      .replace("__SRC__", str(SRC))
                      .replace("__ACTION__", action))
        p = subprocess.run(["sh", "-c", env + " " + cmd],
                           capture_output=True, text=True, errors="replace", timeout=30)
        out = p.stdout
        body = out.split("---CALLS---", 1)[0] if "---CALLS---" in out else out
        calls_raw = out.split("---CALLS---", 1)[1] if "---CALLS---" in out else ""
        calls_raw = calls_raw.split("---STATE---", 1)[0]
        rest = out.split("---STATE---", 1)[1] if "---STATE---" in out else ""
        state_raw, _, marker_raw = rest.partition("---MARKER---")
        rc = 0
        for line in body.splitlines():
            if line.startswith("RC="):
                rc = int(line[3:])
        try:
            st = json.loads(state_raw.strip() or "{}")
        except Exception as e:
            st = {"_parse_error": str(e), "_raw": state_raw}
        calls = calls_raw.strip().splitlines()
        return {
            "body": body, "calls": calls, "state": st,
            "marker": marker_raw.strip() == "YES", "rc": rc, "proc": p,
        }


def main():
    if not SRC.exists():
        print("找不到 %s" % SRC)
        return 2

    print("[A] 强制停止：无条件 close、清零 last_up、状态改 disabled、落标记")
    r = run_case("do_force_down")
    check("返回 0", r["rc"] == 0, r["proc"].stdout[-200:])
    check("调用了 v1/close", "CLOSE" in r["calls"], r["calls"])
    check("不查询 check_status", "QUERY" not in r["calls"], r["calls"])
    check("state=disabled", r["state"].get("state") == "disabled", r["state"])
    check("last_up 清零（不继承旧值）", r["state"].get("last_up") == 0, r["state"].get("last_up"))
    check("boost_ok 清零", r["state"].get("boost_ok") == 0, r["state"].get("boost_ok"))
    check("标记文件已创建", r["marker"], r)
    check("提示含「已强制停止」", "已强制停止" in r["body"], r["body"][:200])

    print("[B] 强制停止：close 失败 → stop_fail、清本地记录、返回非 0")
    r = run_case("do_force_down", env='FAKE_CLOSE_RC=1;')
    check("返回非 0", r["rc"] == 1, r["rc"])
    check("state=stop_fail", r["state"].get("state") == "stop_fail", r["state"])
    check("last_up 清零", r["state"].get("last_up") == 0, r["state"].get("last_up"))
    check("标记仍存在（守护不自动提速）", r["marker"], r)
    check("msg 带失败原因", "mock close fail" in r["state"].get("msg", ""), r["state"].get("msg"))

    print("[C] 强制停止：无 token → stop_fail，不调用 close")
    r = run_case("do_force_down", env='FAKE_TOKEN="";')
    check("返回非 0", r["rc"] == 1, r["rc"])
    check("state=stop_fail", r["state"].get("state") == "stop_fail", r["state"])
    check("未调用 close", "CLOSE" not in r["calls"], r["calls"])

    print("[D] 有标记时守护不查询、不下发、不写 running")
    r = run_case('echo x > "$FORCE_DOWN_FILE"; do_run_once', env='FAKE_SPEEDUP=false;')
    check("不查询", "QUERY" not in r["calls"], r["calls"])
    check("不下发 open", "OPEN" not in r["calls"], r["calls"])
    check("state=disabled", r["state"].get("state") == "disabled", r["state"])
    check("last_up=0", r["state"].get("last_up") == 0, r["state"].get("last_up"))

    print("[E] 有标记时 status 也保持 disabled，不覆盖成 running/stale")
    r = run_case('echo x > "$FORCE_DOWN_FILE"; do_status')
    check("不查询", "QUERY" not in r["calls"], r["calls"])
    check("state=disabled", r["state"].get("state") == "disabled", r["state"])

    print("[F] 点「立即提速」解除标记并真正下发")
    init = OLD_STATUS.replace('"state":"running"', '"state":"disabled"').replace(
        '"last_up":1796400000', '"last_up":0').replace('"boost_ok":1', '"boost_ok":0')
    r = run_case('echo x > "$FORCE_DOWN_FILE"; do_up', init_status=init,
                 env='FAKE_SPEEDUP=false;')
    check("返回 0", r["rc"] == 0, r["body"])
    check("标记已清除", not r["marker"], r)
    check("调用了 v1/open", "OPEN" in r["calls"], r["calls"])
    check("state=up", r["state"].get("state") == "up", r["state"])
    check("写入新的 last_up", (r["state"].get("last_up") or 0) > 0, r["state"].get("last_up"))

    print("[G] 普通「停止提速」同样清零 last_up（不再继承旧记录）")
    r = run_case("do_down")
    check("返回 0", r["rc"] == 0, r["body"])
    check("state=down", r["state"].get("state") == "down", r["state"])
    check("last_up=0", r["state"].get("last_up") == 0, r["state"].get("last_up"))
    check("boost_ok=0", r["state"].get("boost_ok") == 0, r["state"].get("boost_ok"))

    print("[H] 强制停止后，即使服务端未提速守护也不自动 open")
    r = run_case('echo x > "$FORCE_DOWN_FILE"; do_run_once', env='FAKE_SPEEDUP=false;')
    check("无 OPEN", "OPEN" not in r["calls"], r["calls"])
    check("state=disabled", r["state"].get("state") == "disabled", r["state"])

    print()
    if FAIL:
        print("失败 %d 项：%s" % (len(FAIL), "、".join(FAIL)))
        return 1
    print("通过 %d 项，全部通过" % PASS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
