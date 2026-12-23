#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""kpn2.sh 守护「检查间隔」桩测试（1.3.5）。

背景：1.3.4 之前 do_daemon 只在启动时读一次 uci interval 并整段 sleep，
用户在 LuCI 里改「检查间隔」不重启服务就不生效，表现为「改成多少秒都还是
300 秒（5 分钟）一次」。

1.3.5 起等待改为 30 秒分片，每片复查 interval / enabled，任一变化即提前
结束本次等待并在下一轮使用新值。本测试锁定三件事：
  A 单次等待被切成 ≤30 秒的分片，不再出现一次性 sleep 一个完整间隔
  B 等待期间 interval 变化 → 记录变更日志、立即开始下一轮
  C 等待期间 enabled 变为 0 → 提前返回，不再按旧间隔空等

用法：python3 tests/test_daemon_interval.py
"""
import os
import pathlib
import subprocess
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC = ROOT / "luci-app-neokuainiao" / "root" / "usr" / "libexec" / "neokuainiao" / "kpn2.sh"
MARKER = "# ------------------------------- 入口"

COMMON = r"""
set +u
_log()   { echo "LOG: $*"; }
_warn()  { echo "WARN: $*"; }
_state_write() { :; }

# uci 值用文件模拟：测试在 sleep 桩里改文件，等价于用户在 LuCI 里改配置
_interval() { local v; v=$(cat "$INT_FILE" 2>/dev/null); printf '%s' "${v:-300}"; }
_enabled()  { local v; v=$(cat "$ENA_FILE" 2>/dev/null); [ "${v:-1}" = "1" ]; }
"""

DAEMON_MOCKS = r"""
ROUNDS=0
do_run_once() { ROUNDS=$((ROUNDS + 1)); return 0; }
SLEEPS=0
sleep() {
  echo "SLEEP: $1"
  SLEEPS=$((SLEEPS + 1))
  if [ -n "${ON_SLEEP_CMD:-}" ] && [ "$SLEEPS" = "${ON_SLEEP_AT:-0}" ]; then
    sh -c "$ON_SLEEP_CMD"
  fi
  if [ "$SLEEPS" -ge "${MAX_SLEEPS:-8}" ]; then
    echo "ROUNDS=$ROUNDS"
    exit 0
  fi
}
do_daemon
"""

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


def run_daemon(interval, max_sleeps=8, enabled="1", on_sleep_at=None, on_sleep_cmd=None):
    with tempfile.TemporaryDirectory(prefix="kp-daemon-") as td:
        int_file = os.path.join(td, "interval")
        ena_file = os.path.join(td, "enabled")
        pathlib.Path(int_file).write_text(str(interval))
        pathlib.Path(ena_file).write_text(enabled)

        full = load_stub() + "\n" + COMMON + "\n" + DAEMON_MOCKS
        env = dict(os.environ)
        env.update({
            "INT_FILE": int_file, "ENA_FILE": ena_file,
            "MAX_SLEEPS": str(max_sleeps),
        })
        if on_sleep_at is not None and on_sleep_cmd:
            env["ON_SLEEP_AT"] = str(on_sleep_at)
            env["ON_SLEEP_CMD"] = on_sleep_cmd.replace("@INT@", int_file).replace("@ENA@", ena_file)
        p = subprocess.run(["sh"], input=full, text=True, capture_output=True,
                           env=env, timeout=20)
    sleeps = [ln.split(": ", 1)[1] for ln in p.stdout.splitlines() if ln.startswith("SLEEP: ")]
    rounds = 0
    for ln in p.stdout.splitlines():
        if ln.startswith("ROUNDS="):
            rounds = int(ln.split("=", 1)[1])
    return p, sleeps, rounds


def main():
    print("kpn2.sh 检查间隔桩测试：%s" % SRC.name)

    print("\n[A] 等待分片")
    p, sleeps, rounds = run_daemon(300, max_sleeps=10)
    check("interval=300 切成 10 片 30 秒", sleeps == ["30"] * 10, "sleeps=%s" % sleeps)
    check("分片等待期间不重复执行检查（1 轮）", rounds == 1, "rounds=%d" % rounds)
    check("不再出现一次性 sleep 300", "300" not in sleeps, "sleeps=%s" % sleeps)

    p, sleeps, rounds = run_daemon(45, max_sleeps=3)
    check("interval=45 分片为 30+15", sleeps[:2] == ["30", "15"], "sleeps=%s" % sleeps)
    check("45 秒后进入第 2 轮", rounds == 2, "rounds=%d out=%s" % (rounds, p.stdout.strip()))

    print("\n[B] 等待中修改间隔")
    p, sleeps, rounds = run_daemon(300, max_sleeps=5, on_sleep_at=1,
                                   on_sleep_cmd="echo 60 > @INT@")
    out = p.stdout
    check("变更被记录", "检查间隔已变更（300s → 60s）" in out, out.strip()[:300])
    check("变更后立即进入下一轮（rounds>=2）", rounds >= 2, "rounds=%d" % rounds)
    check("变更后按新间隔分片（30 秒）", sleeps[1] == "30", "sleeps=%s" % sleeps)

    print("\n[C] 等待中关闭服务")
    p, sleeps, rounds = run_daemon(300, max_sleeps=4, on_sleep_at=1,
                                   on_sleep_cmd="echo 0 > @ENA@")
    check("关闭后不再按旧间隔空等", max(int(s) for s in sleeps) <= 30, "sleeps=%s" % sleeps)
    check("关闭后只检查了 1 轮", rounds == 1, "rounds=%d" % rounds)

    print("\n%d 项通过，%d 项失败" % (PASS, len(FAIL)))
    if FAIL:
        for n in FAIL:
            print("  - %s" % n)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
