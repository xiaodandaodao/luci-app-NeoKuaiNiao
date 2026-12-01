#
# Copyright (C) 2026 NeoKuaiNiao
#
# This is free software, licensed under the MIT License.
#

include $(TOPDIR)/rules.mk

PKG_NAME:=luci-app-neokuainiao
PKG_VERSION:=1.3.7
PKG_RELEASE:=2
PKG_MAINTAINER:=xiaodandaodao
PKG_LICENSE:=MIT

LUCI_TITLE:=NeoKuaiNiao - 迅雷快鸟宽带提速守护（新协议）
LUCI_DESCRIPTION:=迅雷快鸟提速守护 v1.3：迁移官方新协议 speedup.xunlei.com（OAuth2 Bearer），浏览器控制台导出登录态 → 导入令牌 → 查提速状态 → 按需 v1/open 下发，并用「授权码自轮换」自动续期 access_token；1.3.4 起状态卡恢复线路信息、凭证剩余时间按秒实时递减；1.3.5 起「检查间隔」改动无需重启服务，30 秒内自动生效；1.3.6 修复凭证导出脚本（公开客户端无 refresh_token 时也能导出，输出单行 JSON 并自动复制）与粘贴框误覆盖凭证文件的问题，旧协议保存凭证改为增量写以免抹掉新协议 token；1.3.7 移除账号密码登录（登录前置风控：验证码档位随频次升级、需设备指纹，路由器无可用浏览器引擎，纯 HTTP 复刻需长期逆向且易招风控），凭证统一走浏览器导出 + 令牌导入。
LUCI_DEPENDS:=+luci-base +rpcd +curl +ca-certificates
LUCI_PKGARCH:=all

define Package/luci-app-neokuainiao/conffiles
/etc/config/neokuainiao
endef

include $(TOPDIR)/feeds/luci/luci.mk

# call BuildPackage - OpenWrt buildroot signature
$(eval $(call BuildPackage,luci-app-neokuainiao))
