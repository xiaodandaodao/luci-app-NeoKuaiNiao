#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 arch=all 的纯脚本 LuCI 包打成 OpenWrt 25.x 的 .apk（apk-tools v3 / ADB 容器）。

为什么必须调用 apk 自带的 mkpkg：
    apk 3 只认 v3 ADB 容器。把 control.tar.gz + data.tar.gz 直接拼起来是 apk v2
    格式，在设备上会报 `ADB header error`（2026-12-05 在 SG350H 上实测）。
    所以这里复用 OpenWrt include/package-pack.mk 的做法：apk mkpkg + --info 键值对。

前置：
    需要 apk-tools >= 3.0.6（mkpkg 是后续版本才加的 applet）。
    设备自带的 3.0.5 没有 mkpkg；CI 里用 Alpine 的 apk-tools-static。
    用 APK_BIN 指定二进制路径，默认取 PATH 里的 apk。

用法：
    APK_BIN=/tmp/apt/sbin/apk.static python3 tools/build_apk.py
    python3 tools/build_apk.py --out /tmp/out
"""

import argparse
import hashlib
import os
import shlex
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_ipk as B  # noqa: E402  复用文件树与 Makefile 解析，避免两套产物漂移

PKG_NAME = "luci-app-neokuainiao"
APK_BIN = os.environ.get("APK_BIN", "apk")

# ipk 与 apk 世界的包名差异（SG350H 固件实测）：
#   opkg 的 ca-certificates 在 apk 里叫 ca-bundle，且不 provides 旧名，
#   依赖写错会直接导致 unsatisfiable constraints，装不上。
DEP_ALIAS = {"ca-certificates": "ca-bundle"}

POST_INSTALL = """#!/bin/sh
[ -n "$IPKG_INSTROOT" ] || {
	rm -f  /tmp/luci-indexcache*
	rm -rf /tmp/luci-modulecache
	/etc/init.d/neokuainiao enable 2>/dev/null
	/etc/init.d/neokuainiao restart 2>/dev/null
	killall -HUP rpcd 2>/dev/null
}
exit 0
"""

# 升级路径必须单独给 post-upgrade：apk-tools v3 在替换已装包时只找
# post-upgrade，不会回退到 post-install（src/database.c:3266
# `(oldpkg == NULL) ? POST_INSTALL : POST_UPGRADE`）。2026-12-05 实测
# 1.3.8→1.3.9 升级后守护没被重启，即因缺这个钩子。
# OpenWrt include/package-pack.mk 也是用 post-install 的内容派生 post-upgrade。
POST_UPGRADE = POST_INSTALL

PRE_DEINSTALL = """#!/bin/sh
[ -n "$IPKG_INSTROOT" ] || {
	/etc/init.d/neokuainiao stop 2>/dev/null
	/etc/init.d/neokuainiao disable 2>/dev/null
}
exit 0
"""


def apk_version(ver, rel):
    """apk 的版本语法要求修订号写成 -rN（1.3.8 + 1 -> 1.3.8-r1）。"""
    return "%s-r%s" % (ver, rel)


def map_deps(dep_list):
    out = []
    for d in dep_list:
        out.append(DEP_ALIAS.get(d, d))
    return out


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def write_meta(stage, entries):
    """按 package-pack.mk 的约定写入 /lib/apk/packages 下的辅助元数据。

    .list            文件清单（决定 apk 认为这个包拥有哪些文件）
    .conffiles       受保护的配置文件（升级时不覆盖用户改动）
    .conffiles_static  上述文件的 sha256，用于判断「用户是否改过」
    """
    meta_dir = os.path.join(stage, "lib/apk/packages")
    os.makedirs(meta_dir, exist_ok=True)

    # 只登记负载文件，不含 meta 自身，避免清单自我引用
    paths = sorted("/" + rel for rel, _ in entries)
    with open(os.path.join(meta_dir, PKG_NAME + ".list"), "w") as f:
        f.write("\n".join(paths) + "\n")

    with open(os.path.join(meta_dir, PKG_NAME + ".conffiles"), "w") as f:
        f.write("\n".join(B.CONFFILES) + "\n")

    with open(os.path.join(meta_dir, PKG_NAME + ".conffiles_static"), "w") as f:
        for cf in B.CONFFILES:
            local = os.path.join(stage, cf.lstrip("/"))
            if os.path.isfile(local):
                f.write("%s %s\n" % (cf, sha256_file(local)))
    return meta_dir


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=B.DEFAULT_SRC)
    ap.add_argument("--out", default=os.path.join(B.REPO_DIR, "dist"))
    ap.add_argument("--stage-only", action="store_true",
                    help="只铺树并打印 mkpkg 命令，不调用 apk（设备无 python3 时用）")
    args = ap.parse_args()

    mk = open(os.path.join(args.src, "Makefile"), encoding="utf-8").read()
    ver = B.read_makefile_var(mk, "PKG_VERSION", "1.0.0")
    rel = B.read_makefile_var(mk, "PKG_RELEASE", "1")
    deps_raw = B.read_makefile_var(mk, "LUCI_DEPENDS", "+luci-base")
    dep_list = [d.lstrip("+") for d in deps_raw.replace(",", " ").split() if d.strip()]
    dep_list = [d for d in dep_list if d and d != "libc"]
    deps = " ".join(["libc"] + map_deps(dep_list))
    title = B.read_makefile_var(mk, "LUCI_TITLE", PKG_NAME)
    desc = " ".join(B.read_makefile_var(mk, "LUCI_DESCRIPTION", title).split())
    maintainer = B.read_makefile_var(mk, "PKG_MAINTAINER", "unknown")
    aver = apk_version(ver, rel)

    if not args.stage_only and not shutil.which(APK_BIN):
        raise SystemExit(
            "[apk] 找不到 apk 二进制（APK_BIN=%s）。mkpkg 需要 apk-tools >= 3.0.6，"
            "设备自带的 3.0.5 没有该 applet。" % APK_BIN)

    tmp = os.path.join(args.out, ".stage-apk")
    if os.path.isdir(tmp):
        shutil.rmtree(tmp)
    stage = os.path.join(tmp, "files")
    adir = os.path.join(tmp, "scripts")
    os.makedirs(stage, exist_ok=True)
    os.makedirs(adir, exist_ok=True)

    entries = B.stage_tree(args.src, stage)
    write_meta(stage, entries)

    post_install = os.path.join(adir, "post-install")
    post_upgrade = os.path.join(adir, "post-upgrade")
    pre_deinstall = os.path.join(adir, "pre-deinstall")
    for path, body in ((post_install, POST_INSTALL),
                       (post_upgrade, POST_UPGRADE),
                       (pre_deinstall, PRE_DEINSTALL)):
        with open(path, "w") as f:
            f.write(body)
        os.chmod(path, 0o755)
        r = subprocess.run(["sh", "-n", path], capture_output=True)
        if r.returncode != 0:
            raise SystemExit("[apk] %s 语法错误: %s"
                             % (os.path.basename(path),
                                r.stderr.decode("utf-8", "replace").strip()))

    os.makedirs(args.out, exist_ok=True)
    outfile = os.path.join(args.out, "%s-%s.apk" % (PKG_NAME, aver))

    cmd = [APK_BIN, "mkpkg",
           "--info", "name:%s" % PKG_NAME,
           "--info", "version:%s" % aver,
           "--info", "description:%s" % desc,
           "--info", "arch:noarch",
           "--info", "license:MIT",
           "--info", "origin:%s" % PKG_NAME,
           "--info", "url:https://github.com/xiaodandaodao/luci-app-NeoKuaiNiao",
           "--info", "maintainer:%s" % maintainer,
           "--info", "depends:%s" % deps,
           "--script", "post-install:%s" % post_install,
           "--script", "post-upgrade:%s" % post_upgrade,
           "--script", "pre-deinstall:%s" % pre_deinstall,
           "--files", stage,
           "--output", outfile]
    print("[apk] %s" % " ".join(cmd[:3]) + " ... --output " + outfile)
    if args.stage_only:
        print("[stage] files  : %s" % stage)
        print("[stage] scripts: %s" % adir)
        print("[stage] 在目标机执行：")
        print(" ".join(shlex.quote(x) for x in cmd))
        return 0
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0:
        sys.stderr.write(r.stdout.decode("utf-8", "replace"))
        sys.stderr.write(r.stderr.decode("utf-8", "replace"))
        raise SystemExit("[apk] mkpkg 失败（rc=%d）" % r.returncode)

    # 结构自检：adbdump 能解析，且关键字段正确
    d = subprocess.run([APK_BIN, "adbdump", outfile], capture_output=True)
    if d.returncode != 0:
        raise SystemExit("[verify] adbdump 失败: %s"
                         % d.stderr.decode("utf-8", "replace").strip())
    dump = d.stdout.decode("utf-8", "replace")
    for want in ("name: %s" % PKG_NAME, "version: %s" % aver, "arch: noarch"):
        if want not in dump:
            raise SystemExit("[verify] adbdump 里缺少 %r" % want)
    if "post-install" not in dump and "scripts" not in dump:
        print("[verify] 警告：adbdump 未显示 post-install 钩子，请人工确认")

    print("[build] %s" % outfile)
    print("[build] version %s (apk), arch=noarch, deps=%s, %d 个文件"
          % (aver, deps, len(entries)))
    shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
