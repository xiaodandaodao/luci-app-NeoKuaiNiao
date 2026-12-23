#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""status.json 字段桩测试（1.3.4）。

背景：LuCI 里的「凭证剩余」要做秒级倒计时。只写 token_ttl 的话，状态文件
每 interval 秒（默认 300）才重写一次，倒计时会卡住 5 分钟不动；而浏览器
与路由器时钟可能有偏差，不能直接拿前端 Date.now() 对比绝对过期时刻。

因此状态文件必须同时给出：
  ts        写入时刻（路由器时钟）
  token_ttl 写入瞬间的剩余秒数
  token_exp 绝对过期时刻（路由器时钟）
前端用 exp - ts 得到「写入时的剩余」，再按本地流逝补偿，既准又不抖。

用法：python3 tests/test_state_fields.py
"""
import json
import pathlib
import subprocess
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC = ROOT / "luci-app-neokuainiao" / "root" / "usr" / "libexec" / "neokuainiao" / "kpn2.sh"
sys_path = ROOT / "tests"
import sys
sys.path.insert(0, str(sys_path))
from test_token_rotate import jwt  # noqa: E402  复用 JWT 构造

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


def run_state(token_ttl=None, extra_cred="", script='_state_write "running" ""; cat "$ST_FILE"'):
    """token_ttl=None 表示不写 token（未登录场景）"""
    with tempfile.TemporaryDirectory(prefix="kp-state-") as td:
        tdp = pathlib.Path(td)
        cred_dir, run_dir = tdp / "cred", tdp / "run"
        cred_dir.mkdir()
        run_dir.mkdir()
        body = ""
        if token_ttl is not None:
            body += "KP_TOKEN='%s'\n" % jwt(int(time.time()) + token_ttl)
        body += "KP_USERID='104766191'\n" + extra_cred
        (cred_dir / "cred.env").write_text(body)

        harness = f"""
set +u
export KPN_CRED_DIR="{cred_dir}"
export KPN_RUN_DIR="{run_dir}"
KPN2_LIB=1 . "{SRC}"
logger() {{ :; }}
_load_cred
PROVINCE="广东"; SP="电信"; CUR_DOWN=204800; MAX_DOWN=512000
{script}
"""
        p = subprocess.run(["sh", "-c", harness], capture_output=True, text=True,
                           errors="replace", timeout=30)
        return p


def main():
    if not SRC.exists():
        print(f"找不到 {SRC}")
        return 2

    print("[A] 有 token：ts / token_ttl / token_exp 三者自洽")
    now = int(time.time())
    p = run_state(token_ttl=7200)
    try:
        st = json.loads(p.stdout.strip().splitlines()[-1])
    except Exception as e:
        check("状态文件是合法 JSON", False, f"{e} :: {p.stdout!r} {p.stderr!r}")
        st = {}
    check("state=running", st.get("state") == "running", st.get("state"))
    ts = st.get("ts") or 0
    ttl = st.get("token_ttl")
    exp = st.get("token_exp") or 0
    check("ts 是当前秒级时间戳", abs(ts - now) <= 30, f"ts={ts} now={now}")
    check("token_ttl ≈ 7200", isinstance(ttl, int) and 7150 <= ttl <= 7200, ttl)
    check("token_exp = ts + ttl（同源时钟）", exp and abs((ts + ttl) - exp) <= 2,
          f"ts+ttl={ts + ttl} exp={exp}")
    check("线路字段保留", st.get("province") == "广东" and st.get("sp") == "电信",
          f"{st.get('province')}/{st.get('sp')}")

    print("[B] token 已过期：token_exp 仍是过去时刻，ttl 为负")
    p = run_state(token_ttl=-120)
    st = json.loads(p.stdout.strip().splitlines()[-1])
    check("token_ttl < 0", isinstance(st.get("token_ttl"), int) and st["token_ttl"] < 0, st.get("token_ttl"))
    check("token_exp > 0 且早于 ts", (st.get("token_exp") or 0) > 0 and st["token_exp"] < st.get("ts", 0),
          f"exp={st.get('token_exp')} ts={st.get('ts')}")

    print("[C] 未导入凭证：token_exp=0，不写坏 JSON")
    p = run_state(token_ttl=None)
    st = json.loads(p.stdout.strip().splitlines()[-1])
    check("has_session=0", str(st.get("has_session")) == "0", st.get("has_session"))
    check("token_exp=0", st.get("token_exp") == 0, st.get("token_exp"))

    print("[D] do_state 兜底输出含 token_exp")
    p = run_state(token_ttl=7200, script='rm -f "$ST_FILE"; do_state')
    st = json.loads(p.stdout.strip().splitlines()[-1])
    check("兜底 JSON 有 token_exp 字段", "token_exp" in st, p.stdout.strip()[:200])

    print()
    if FAIL:
        print(f"失败 {len(FAIL)} 项：" + "、".join(FAIL))
        return 1
    print(f"通过 {PASS} 项，全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
