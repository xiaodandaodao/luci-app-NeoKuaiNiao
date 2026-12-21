# luci-app-NeoKuaiNiao

迅雷快鸟宽带提速的 LuCI 插件：在路由器上常驻，自动维持提速状态，凭证到期前自动续期。

![version](https://img.shields.io/badge/version-1.3.13-blue)
![license](https://img.shields.io/badge/license-MIT-green)
![platform](https://img.shields.io/badge/OpenWrt-21.02%2B-orange)

## 特性

- **纯脚本、无编译**：`PKGARCH:=all`，任何 OpenWrt / QWRT 设备都能装
- **一键导入令牌**：浏览器控制台跑一段脚本，复制一行 JSON 粘进 LuCI 即可，路由器上不接触账号密码
- **凭证自动续期**：access_token 是 2 小时有效的 JWT，剩余不足 1 小时自动用授权码轮换出新 token，**导入一次长期有效**
- **掉速自愈**：定时查询提速状态，掉速或换 IP 后自动重新下发
- **状态一眼可见**：当前带宽 / 提速上限 / 线路（省份 · 运营商）/ 账号 / 凭证剩余（秒级倒计时）
- **可回退**：`proto=v1` 切回旧协议实现，行为不变

> 只做控制面：提速是运营商侧改带宽模板，插件不下发、不代理任何用户流量。

## 兼容性

| 项目 | 说明 |
|---|---|
| 系统 | OpenWrt 21.02+ / QWRT（已在 QWRT ipq807x 实机验证，200 Mbps → 500 Mbps） |
| 架构 | `all`（纯 shell + JS） |
| 依赖 | `luci-base` `rpcd` `curl` `ca-certificates` |

## 安装

先确认路由器用的是哪个包管理器（有输出即是）：

```sh
apk --version     # OpenWrt 25.x / ImmortalWrt 25.x
opkg --version    # OpenWrt 24.10 及更早
```

**apk 体系（25.x，推荐用 `.apk`）**：

```bash
cat dist/luci-app-neokuainiao-1.3.8-r1.apk | ssh root@192.168.1.1 'cat > /tmp/kpn.apk'
ssh root@192.168.1.1 'apk add --allow-untrusted /tmp/kpn.apk'
```

包未签名，必须带 `--allow-untrusted`，否则报 `UNTRUSTED signature`。

**opkg 体系（24.10 及更早，用 `.ipk`）**：

```bash
# 路由器上（dropbear 无 sftp，走管道）
cat dist/luci-app-neokuainiao_1.3.8-1_all.ipk | ssh root@192.168.1.1 'cat > /tmp/kpn.ipk'
ssh root@192.168.1.1 'opkg install /tmp/kpn.ipk'
```

也可以在 LuCI「系统 → 软件包 → 上传软件包」直接上传对应格式。

两者都装不上时还有兜底：`dist/luci-app-neokuainiao-payload_*.tar.gz` 是纯 rootfs 负载，`tar xzf` 到 `/` 即可，但不会自动 enable/重启服务，需手工补 `/etc/init.d/neokuainiao enable && /etc/init.d/neokuainiao restart && killall -HUP rpcd`。

装完打开 **LuCI → 服务 → 迅雷快鸟提速**，按页面「导入提速凭证」的指引从浏览器导出一行 JSON 并粘贴，插件会自动启用服务并下发一次提速。

## 使用

| 场景 | 做法 |
|---|---|
| 首次使用 | 浏览器登录官方提速页 → 控制台运行 `docs/export-token-console.js` → 粘贴输出的一行 JSON |
| 日常 | 无需干预；服务随开机自启，按「检查间隔」维护状态 |
| 想彻底关闭提速 | 点页面「强制停止」：任何状态（含重启后的「状态待确认」）都会无条件下发 `v1/close`、清除本机提速记录并暂停守护自动提速；要恢复时点「立即提速」，或保存设置/重启服务 |
| 换机 / 重刷 | 备份 `/etc/neokuainiao/cred.env`，恢复后即继续续期 |
| 令牌已彻底过期 | 浏览器打开官方提速页登录，运行 `docs/export-token-console.js`，直接粘贴它输出的那一行 JSON（已自动进剪贴板） |

命令行（`/usr/sbin/neokuainiao` 是 `kpn2.sh` 的封装）：

```bash
neokuainiao status          # 查带宽与提速状态
neokuainiao up | down       # 手动下发提速 / 恢复带宽
neokuainiao force-down      # 强制停止：无条件下发 v1/close、清 last_up 并暂停守护自动提速（点 up 或重启服务恢复）
neokuainiao run-once        # 一轮完整流程（新协议无心跳，只有查状态 + 按需 open）
neokuainiao renew           # 续期（剩余不足 1 小时才会真正轮换）
neokuainiao rotate          # 只做授权码自轮换（排障用）
neokuainiao state           # 打印 status.json
neokuainiao import-token '<浏览器导出的 JSON>'
```

## 获取凭证（唯一方式）

插件不在路由器上处理账号密码。官方登录页本身是公开客户端，但它把风控放在前面：登录链路要过 `captcha`，静默盾能被程序拿到，可频次一高就会升级成图形验证码或短信，程序无法自解；同时还要带设备指纹。路由器上没有可用的浏览器引擎（无头 Chrome 在桌面环境都跑不稳），纯 HTTP 复刻等于长期跟着官方前端改版做逆向，且高频登录反而容易触发风控连累账号。因此 1.3.7 起移除该入口，唯一可靠的方式是在已登录的浏览器里导出一份 `access_token`：

1. Chrome 打开 `https://vip.xunlei.com/pages/2023/broadband-speed/m/` 并保持登录
2. F12 → Console，粘贴 `docs/export-token-console.js` 全文（或点 LuCI 页面「导入提速凭证」里的「导出脚本」链接打开阅读页，点「复制脚本」或全选复制——阅读页自带 UTF-8 声明，不会像裸 .js 那样出乱码），回车
3. 控制台会打印一行 `{"access_token":"...","user_id":"..."}` 并**自动复制到剪贴板**，直接粘到 LuCI「凭证」框即可

脚本只做三件事：从 `localStorage` / `sessionStorage` 里找出 `access_token`、校验它是真实 JWT（长度 > 50 且含 `.`）、拼成插件要的 JSON。找不到时才会打印脱敏排障信息，并明确标注「不要粘贴到插件」。

> 页面是 OAuth2 公开客户端，**不发 refresh_token**，所以导出内容只有 token 一项，续期由插件的「授权码自轮换」负责。

## 常见问题

1. **token 只有 2 小时，会掉速吗？**

   不会。剩余不足 1 小时自动轮换，页面「凭证 剩余」秒级倒计时；出现「· 自动续期」说明续期正常。只有 token 彻底过期才需要重新导出导入。

2. **页面显示提速成功，但测速没变？**

   先排除路由器硬件加速 / 流量卸载（ipq807x 上 ECM 会绕过限速），并以**实测网速**为准：`bandwidth` 接口不会实时反映运营商侧改动。

3. **显示已提速、官方页面也正常，但测速和下载速度都没增长？**

   可能是当前运营商 IP 使用时间较长（久未重新拨号）。**重新获取运营商 IP**：在路由器上断开再重连 WAN（重拨 PPPoE，或重启光猫 / 路由器），拿到新 IP 后大概率可以重新提速，再点「立即提速」确认即可。

4. **重启后显示「已提速」却没速度，或报 `errno=720`「当前账号已在其它宽带网络提速」，怎么恢复？**

   **现象**：重启 / 断电后页面显示「已提速」或「状态待确认」，点「立即提速」没反应、实测速度不变；或页面 / 日志报 `720`，`bandwidth` 仍是套餐值。

   **原因**：重启换 IP（或手机快鸟 App、迅雷客户端等其它设备）后，迅雷云端「提速中」会话仍挂在旧 IP 上占着额度，服务端仍报 `is_speedup=true`，插件据此跳过下发；手动 `v1/open` 也只返回成功、不真正改带宽。**与 token 无关**——`v1/close`、`recover`、`v1/bind`、重拨 PPPoE 都无法释放被占用的会话。

   **解决步骤（按顺序，不能跳步）**：

   1. 插件点「停止提速」（或 `neokuainiao down`），确保 `v1/close` 成功
   2. 登录官方提速页 →「暂停加速」→ **退出登录**
   3. 等 **1–2 小时**，让旧云端会话自然到期（**到期 ≠ 立即释放**）
   4. 官网点「开启加速」，测速确认 ≥ 450 Mbps
   5. 确认生效后，重新导出 token 导入插件

   **要点**：

   - 不要反复点插件「提速」（只会不断重建占额度的会话，越修越糟）；官网没真正提速前，不要把 token 交回插件
   - 第 2 步退出登录会让旧 token 作废，第 5 步必须重新导出
   - 是否触发取决于公网 IP 有没有变，与停机时长无关（短时重启也可能触发）
   - 官网也开不了加速：说明占用方仍在续期，需找出其它设备（手机快鸟 App / 迅雷客户端）或联系迅雷客服
   - 连续点「立即提速」先拿到 `711` 会掩盖 `720`，静默 6 分钟以上再单次调用才可靠
   - 重启后「最近提速时间」为空属正常（状态文件在 tmpfs，重启即清空），是否生效以实测带宽为准

5. **频繁点「立即提速」会怎样？**

   服务端有约 120 秒点击窗口，太频繁返回 `711` 限流（不算故障，稍后自愈）。日常无需手动点。

6. **卸载会占着提速额度吗？**

   不会。`/etc/init.d/neokuainiao stop` 会先下发 `v1/close` 恢复带宽。

7. **错误码速查**

   | 返回 | 含义 |
   |---|---|
   | `ret=16` | token 失效，插件自动轮换后重试一次 |
   | `ret=11` | 运营商试用时段限制（2:00–14:00） |
   | `711` | 限流（点击过快 / 旧协议 `proto=v1`），稍后自愈 |
   | `720` | 账号已在其它网络提速，额度被云端会话占用；按第 4 条恢复 |

## 声明

- 前提：你本人已购买快鸟 / 超级会员权益，且该线路官方客户端可提速。
- 本项目**不提供也不得用于**绕过付费权益、共享账号或免会员提速。
- License：MIT，作者 [xiaodandaodao](https://github.com/xiaodandaodao)。
