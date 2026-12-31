#
# Copyright (C) 2026 NeoKuaiNiao
#
# This is free software, licensed under the MIT License.
#

include $(TOPDIR)/rules.mk

PKG_NAME:=luci-app-neokuainiao
PKG_VERSION:=1.3.14
PKG_RELEASE:=1
PKG_MAINTAINER:=xiaodandaodao
PKG_LICENSE:=MIT

LUCI_TITLE:=NeoKuaiNiao - 迅雷快鸟宽带提速守护（新协议）
LUCI_DESCRIPTION:=迅雷快鸟提速守护 v1.3：1.3.14 导入凭证后改用 uci.apply 提交落盘（原 uci.save 只暂存，重启后丢失）；restart 不再下发 v1/close（保存设置、导入凭证不再短暂关闭提速）；状态查询失败区分 auth_expired（登录态失效）与 query_fail（网络/接口异常）并单独提示无响应；720 提示与 README 统一为「接近提速后的理论值」；README 安装改为从 Releases 下载；1.3.13 修复「导出脚本」打开后中文乱码（裸 .js 无 charset 被按 GBK 解码），改由带 UTF-8 声明的 HTML 阅读页提供并支持一键复制，原 .js 仍随包分发；1.3.12 修复点「立即提速」只提示完成却仍停在已停止（前端错误调用会被强制停止标记跳过的 run-once，改为调用 up 先清标记再真正下发 v1/open）；1.3.11 新增「强制停止」按钮：任何状态（含重启后的「状态待确认」）都可一键无条件下发 v1/close、清零本机 last_up 并写入 force_down 标记，守护不再自动重新提速，直到点「立即提速」或重启服务；同时修正普通「停止提速」仍继承旧 last_up 导致服务端报已提速时被写回 running 的问题；1.3.10 起导入凭证后常驻显示「已保存到路由器 + 账号 + 刷新不会丢失」，避免刷新后输入框清空被误判为凭证丢失；1.3.9 起「已提速」必须同时满足服务端 is_speedup=true 与本机 last_up>0，断电/重启后状态文件被清空时显示「状态待确认」并提示重新下发，避免「显示提速中却没有实际下发」；1.3.8 起同时发布 .ipk 与 .apk 双格式（OpenWrt 25.x 改用 apk-tools 3，.ipk 装不上；apk 版由 apk mkpkg 生成 ADB 容器、arch=noarch，安装用 apk add --allow-untrusted）；1.3.7-6 状态判定与官网对齐（官方 bundle 以 v2/check_status 的 is_speedup 为准，移除补查 v1/check_status 的混合读数；v1 的 ret=5 只是「主动关闭」标记，本插件 stop 时 v1/close 亦会置位）；迁移官方新协议 speedup.xunlei.com（OAuth2 Bearer），浏览器控制台导出登录态 → 导入令牌 → 查提速状态 → 按需 v1/open 下发，并用「授权码自轮换」自动续期 access_token；1.3.4 起状态卡恢复线路信息、凭证剩余时间按秒实时递减；1.3.5 起「检查间隔」改动无需重启服务，30 秒内自动生效；1.3.6 修复凭证导出脚本（公开客户端无 refresh_token 时也能导出，输出单行 JSON 并自动复制）与粘贴框误覆盖凭证文件的问题，旧协议保存凭证改为增量写以免抹掉新协议 token；1.3.7-5 修复守护进程「终生只自轮换一次」导致 2 小时后 token 过期锁死（去抖改为 120 秒时间窗，跨轮仍能续期）；1.3.7-4 修复 ACL 未授权 /tmp/run 导致前端读不到状态文件（/var/run 是 /tmp/run 的软链，rpcd 鉴权按 realpath 匹配）；1.3.7-3 修复本固件无 base64 命令导致 JWT 过期时间解析失败（表现为界面「剩余 s」为空、每次检查连打多次自轮换）；1.3.7 移除账号密码登录（登录前置风控：验证码档位随频次升级、需设备指纹，路由器无可用浏览器引擎，纯 HTTP 复刻需长期逆向且易招风控），凭证统一走浏览器导出 + 令牌导入。
LUCI_DEPENDS:=+luci-base +rpcd +curl +ca-certificates
LUCI_PKGARCH:=all

define Package/luci-app-neokuainiao/conffiles
/etc/config/neokuainiao
endef

include $(TOPDIR)/feeds/luci/luci.mk

# call BuildPackage - OpenWrt buildroot signature
$(eval $(call BuildPackage,luci-app-neokuainiao))
