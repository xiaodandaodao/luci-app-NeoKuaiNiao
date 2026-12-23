#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""kpn.sh 凭证写入不得抹掉新协议字段（1.3.6）。

背景：kpn.sh（v1 旧协议）与 kpn2.sh（v2 新协议）共用 /etc/neokuainiao/cred.env。
1.3.5 及更早版本里 kpn.sh 的 _save_cred 是「全量重写」，只写自己那 8 个字段，
于是一次 `kpn.sh down` 就把 KP_TOKEN 抹掉了，v2 守护随即报
「缺少 access_token，无法自轮换」并失去自动续期能力（2026-11-30 实测踩到）。

本测试锁定：调用 kpn.sh 的 _save_cred 后，文件里既要有 v1 字段的新值，
也要保留原有的 KP_TOKEN / KP_REFRESH_TOKEN。

用法：python3 tests/test_cred_merge.py
"""
import pathlib
import subprocess
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC = ROOT / "luci-app-neokuainiao" / "root" / "usr" / "libexec" / "neokuainiao" / "kpn.sh"


def extract_func(text, name):
    start = text.index("%s() {" % name)
    end = text.index("\n}\n", start) + 3
    return text[start:end]


def run_case(initial, env):
    body = pathlib.Path(SRC).read_text(encoding="utf-8")
    fn = extract_func(body, "_save_cred")
    with tempfile.TemporaryDirectory() as d:
        cred = pathlib.Path(d) / "cred.env"
        cred.write_text(initial, encoding="utf-8")
        script = (
            "#!/bin/sh\nset -u\n"
            'CRED="%s"\nCRED_DIR="%s"\n' % (cred, cred.parent)
            + fn
            + "\n"
            + "".join("%s='%s'\n" % (k, v) for k, v in env.items())
            + "_save_cred\n"
        )
        sp = pathlib.Path(d) / "run.sh"
        sp.write_text(script, encoding="utf-8")
        r = subprocess.run(["sh", str(sp)], capture_output=True, text=True)
        if r.returncode != 0:
            raise AssertionError("执行失败: %s" % r.stderr.strip()[:300])
        return cred.read_text(encoding="utf-8"), oct(cred.stat().st_mode & 0o777)


def main():
    initial = (
        "# NeoKuaiNiao 凭证 —— 等同账号凭证，勿外传、勿打包进配置备份\n"
        "KP_USERID='104766191'\n"
        "KP_TOKEN='eyJhbGciOiJIUzI1NiJ9.old.token'\n"
        "KP_REFRESH_TOKEN='rt-abc'\n"
        "KP_LOGINKEY='lk10.old'\n"
    )
    env = {
        "KP_USERID": "104766191",
        "KP_LOGINKEY": "lk10.new",
        "KP_SESSION": "4CCF1988D4832E574CFF3FD314290E86",
        "KP_PEERID": "peer123",
        "KP_DEVICESIGN": "sign",
        "KP_PORTAL_IP": "47.101.173.9",
        "KP_PORTAL_API_PORT": "8080",
        "KP_DIAL": "2-051216897688",
    }
    out, mode = run_case(initial, env)
    checks = []

    checks.append(("保留 KP_TOKEN", "KP_TOKEN='eyJhbGciOiJIUzI1NiJ9.old.token'" in out))
    checks.append(("保留 KP_REFRESH_TOKEN", "KP_REFRESH_TOKEN='rt-abc'" in out))
    checks.append(("v1 字段写为新值", "KP_LOGINKEY='lk10.new'" in out))
    checks.append(("v1 新增字段落盘", "KP_SESSION='4CCF1988D4832E574CFF3FD314290E86'" in out and
                   "KP_PORTAL_API_PORT='8080'" in out))
    checks.append(("KP_USERID 不重复", out.count("KP_USERID=") == 1))
    checks.append(("文件权限 600", mode == "0o600"))
    checks.append(("注释行保留一次", out.count("# NeoKuaiNiao 凭证") == 1))

    # 空文件场景：应自动补注释头
    out2, _ = run_case("", {"KP_USERID": "1", "KP_LOGINKEY": "x"})
    checks.append(("空文件补注释头", out2.startswith("# NeoKuaiNiao 凭证")))

    ok = True
    for name, passed in checks:
        print(("PASS " if passed else "FAIL ") + name)
        ok = ok and passed
    print("\n%s" % ("全部 %d 项通过" % len(checks) if ok else "存在失败项"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
