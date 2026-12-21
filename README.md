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

## 工作原理

```
每 interval 秒：保证 token 新鲜 → check_status → 未提速则 v1/open → 写状态文件 → LuCI 渲染
```

- **查询**：`GET speedup.xunlei.com/v2/check_status`，以 `is_speedup` 判断是否已提速（`v1` 在用户主动关闭时返回 `ret=5`，`speed_open` 在 `v2` 下恒为 false，都不可用于判断）
- **下发 / 关闭**：`POST v1/open`、`POST v1/close`（`exp_ver="2"` 是官方试用时段 2:00–14:00）
- **续期**：`POST /v1/user/authorize`（Bearer 当前 token + PKCE S256）拿 `code`（120s）→ `POST /v1/auth/token`（`grant_type=authorization_code` + `code_verifier`）换新 token，`exp` 再 +7200s。官方网页端是公开客户端，**不发 refresh_token**，所以这是唯一可行的续期链路
- **无心跳**：新协议只有「开关 + 整点会话」，官方口径是「自动定时重连」，插件靠定期查状态 + 按需重下发维持
- **重启后不重复下发**：守护只按 `is_speedup` 判断，服务端说已提速就不再发 `v1/open`（避免制造占用额度的会话）。断电换 IP 后服务端仍可能报 `is_speedup=true`，此时会出现「显示已提速但实际没提速」，处理见常见问题

## 配置

| UCI | 默认 | 说明 |
|---|---|---|
| `enabled` | `0` | 开机自启（导入令牌后页面会自动置 1） |
| `interval` | `300` | 状态检查间隔（秒），建议 300~900，最低 120（服务端有约 120 秒点击窗口）。1.3.5 起修改后 30 秒内生效，无需重启服务 |
| `proto` | `v2` | 设为 `v1` 回退旧协议 `kpn.sh` |

`fail_retry` / `heal_after` / `iface` 仅在 `proto=v1` 下使用，页面只在回退模式显示。

> QWRT 的 uci 不支持省略 section：必须 `neokuainiao.main.enabled`。脚本用 `_cfg_section()` 自动识别段名。

## 常见问题

**token 只有 2 小时，会掉速吗？**
不会。剩余不足 3600 秒时自动轮换，页面「凭证 剩余」是秒级倒计时；`· 自动续期` 表示续期链路正常。唯一需要人工介入的情况是 token 已完全过期（手上没有可换的新 token）。

**页面显示提速成功，但测速没变？**
先排除硬件加速 / 流量卸载（ipq807x 上 ECM 会绕过限速），再用实测网速判断——`bandwidth` 接口不会实时反映运营商侧改动。

**显示已提速、官方页面也正常，但测速和下载速度都没增长？**

有时会遇到这种情况：插件显示「已提速」，官方提速页也显示正常，但无论测速还是实际下载速度都没有变化。这可能是当前运营商 IP 使用时间比较长（很久没有重新拨号获取新 IP）导致的。此时可以**重新获取运营商 IP**：在路由器上断开再重连 WAN（重拨 PPPoE，或重启光猫 / 路由器），拿到新 IP 后大概率可以重新提速，之后再点一次「立即提速」确认状态即可。

**断电 / 重启后，插件里点「提速」没反应，或显示成功但速度没变？**

这是最常见的「假提速」场景，**与 token 是否过期基本无关**。

先看日志属于哪一种：

```
已在提速状态，无需下发          # 守护进程：服务端 is_speedup=true 就跳过下发
提速已下发（新协议 v1/open）     # 手动点：下发返回成功，但运营商侧带宽没变
```

原因：断电或重启会重建 PPPoE 会话、换一个公网 IP，而迅雷侧那条「提速中」的云端会话仍挂在旧会话上，继续占着账号额度。插件判断是否已提速只认 `v2/check_status` 的 `is_speedup`，服务端说 `true` 就不再下发；手动点「立即提速」也只是再发一次 `v1/open`，服务端返回成功却不真正改带宽（额度仍被旧会话占着，严重时直接返回 `ret=720`）。

这里要澄清一个常见误解：**根因不是「接口刚开放」或「没有 refresh_token」**。官方网页端是公开客户端，本来就不发 refresh_token，这是 OAuth 客户端类型的固有模型，不是临时缺陷；而且它只在 token 真的过期时才需要人工重新导入。断电重启这类故障中，旧 token 往往仍然有效——2026-12-05 的实测里，重启后 30 分钟旧 token 仍能成功下发 `v1/close`，故障出在云端会话与本地状态脱节，不在凭证。

恢复步骤（与下方 `errno=720` 同一套，实测有效）：

1. 插件里点「停止提速」（`neokuainiao down`），确保 `v1/close` 下发成功
2. 浏览器登录官方提速页 →「暂停加速」→ **退出登录**
3. 等 **1–2 小时**，让旧云端会话自然到期释放（到期 ≠ 立即释放，见 720 一节的实测提醒）
4. 官网点「开启加速」，立刻测速确认 ≥450 Mbps
5. 确认生效后，再导出 token 导入插件

顺序不能颠倒，也不能跳步：如果只反复点插件里的「提速」，只会不停重建占用额度的会话，越修越糟；如果在官网还没真正提速时就把 token 交回插件，守护会按 `interval` 立刻再下发一次 `v1/open`，继续占额度。

两点补充：

- **短时重启也会触发**。是否失效取决于公网 IP 有没有变，与停机时长无关；反过来，若重启后 IP 未变、token 也未过期，云端会话仍对得上，通常无需干预。
- **第 2 步的「退出登录」会让旧 token 作废**，所以第 5 步必须重新导出。若你只做「close → 官网重新开启」而没有退出登录，理论上可以继续用旧 token，但实测流程以完整 5 步为准。
- **重启后「最近提速时间」为空是正常的**，不代表插件坏了：该字段来自 `/var/run/neokuainiao/status.json`（tmpfs），重启即清空；若此时服务端仍报 `is_speedup=true`，点击提速会走「跳过下发」分支，也不会补写这个时间。它只能说明「本次开机后没有下发过 `v1/open`」，不能用来判断提速是否生效——判断依据仍是实测带宽。

**返回 `errno=720`「当前账号已在其它宽带网络提速」，怎么恢复？**

现象：页面或日志报 `720 already speedup in another network`，`bandwidth` 仍是套餐值（如 200M），实测 200~240 Mbps。说明账号的提速额度被**一条云端会话**占着——来源可能是手机端 / 迅雷客户端，或之前用 `v1/open` 造出的"假提速"会话（它返回成功但运营商模板不变，却照样占额度 1 小时）。插件无法释放别人的会话：`v1/close`、`recover`、`v1/bind` 都验证过无效，重拨 PPPoE 也不管用。

处理步骤（按顺序，不要跳）：

1. 浏览器登录官方提速页，点「**暂停加速**」，然后**退出登录**（断掉网页端的自动续期）
2. 等待一个周期，约 **1–2 小时**，让云端会话自然到期
3. 回到官网页面点「**开启加速**」
4. 立刻测速确认带宽真的上去了（四线程合计 ≥ 450 Mbps 才算生效）
5. **确认提速生效之后**，再用 `docs/export-token-console.js` 重新导出 token 并保存到插件

第 5 步的顺序很关键：如果在额度仍被占用时就把 token 交回插件并启用服务，守护会按 `interval` 立刻下发 `v1/open`，只会再造一条会话、继续占额度，陷入"越修越糟"的循环。正确顺序是**先让官网侧真正提速，再把维护权交给插件**。

> 实测提醒：云端记录的回收可能晚于声称的会话到期时间。我们在 16:44:36 到期后 23 分钟仍然拿到 720，说明"到期"不等于"已释放"。因此第 3 步要以官网页面能否成功开启加速为准；若官网也开不了，说明占用方仍在续期，需要找出那台设备（手机快鸟 App、迅雷客户端）或联系迅雷客服。
> 另注：`711` 限流会掩盖 `720`。到期后连续点「立即提速」会先拿到 `711`，看起来像"720 消失了"，静默 6 分钟以上再单次调用才可靠。

**频繁点「立即提速」会怎样？**
服务端有约 120 秒点击窗口，太频繁会返回 `711` 限流（不算故障，稍后自愈）。日常不需要手动点。

**卸载会占着提速额度吗？**
不会。`/etc/init.d/neokuainiao stop` 会先下发 `v1/close` 恢复带宽。

**错误码速查**

| 返回 | 含义 |
|---|---|
| `ret=16` | token 失效，插件自动轮换后重试一次 |
| `ret=11` | 运营商试用时段限制（2:00–14:00） |
| `711` | 旧协议限流（`proto=v1`），稍后自愈 |
| `720` | 账号已在其它网络提速，额度被云端会话占用；按上文「errno=720」步骤在官网暂停加速 → 等 1–2 小时 → 官网开启 → 测速确认 → 再导 token |

## 目录结构

| 路径 | 说明 |
|---|---|
| `root/usr/libexec/neokuainiao/kpn2.sh` | 主实现：新协议 + 授权码自轮换 + 令牌导入 |
| `root/usr/libexec/neokuainiao/kpn.sh` | 旧协议实现（`proto=v1` 回退用，随包发布） |
| `root/etc/init.d/neokuainiao` | procd 服务（stop 时 close 恢复带宽） |
| `root/etc/config/neokuainiao` | UCI 配置 |
| `root/usr/share/luci/menu.d/`、`rpcd/acl.d/` | 菜单与权限（仅本包脚本、凭证、`/var/run/neokuainiao/*`） |
| `htdocs/.../view/neokuainiao/overview.js` | LuCI 页面 |
| `tools/build_ipk.py` | 本地打 ipk，无需 SDK |
| `tools/kpn-watch.py` | 守护日志只读巡检（掉速 / 2204 / 恢复耗时统计），**绝不下发请求** |
| `docs/export-token-console.js` | 浏览器控制台导出凭证：输出单行 JSON 并自动复制，失败时才打脱敏排障。打包时同步安装到 `/www/luci-static/resources/view/neokuainiao/`，页面「导入提速凭证」里有直接打开入口（页面链接指向带 UTF-8 声明的 `export-token-console.html` 阅读页，内嵌同一份脚本并带「复制脚本」按钮，避免裸 .js 被浏览器按 GBK 解码出现中文乱码；改完 .js 后需运行 `python3 tools/build_export_viewer.py` 重新生成） |
| `docs/20261129-服务端协议变更调查.md` | 新协议与续期链路的实测记录 |

## 开发与测试

```bash
python3 tools/build_ipk.py      # 产出 dist/luci-app-neokuainiao_<ver>-<rel>_all.ipk

# 全部为离线桩测试：不联网、不碰路由器
python3 tests/test_token_rotate.py    # 授权码自轮换：PKCE / 退避 / ret=16 重试
python3 tests/test_refresh_token.py   # JWT 解析、续期阈值、rotation 落盘
python3 tests/test_2204_retry.py      # 旧协议 2204 重试时序
python3 tests/test_state_fields.py    # status.json 的 ts / token_ttl / token_exp 自洽
python3 tests/test_force_down.py      # 强制停止：无条件 close / 清 last_up / 守护暂停 / 恢复
node    tests/test_ui_line_map.js     # 线路代码（js / ctjs）转中文
node    tests/test_force_button_ui.js # 强制停止按钮在各状态下的显隐与提示
node    tests/test_export_token_console.js  # 凭证导出脚本：真实结构 / 双层 JSON / 脱敏串 / 多 token
```

## 版本

| 版本 | 要点 |
|---|---|
| **1.3.13** | 修复「导出脚本」点开后中文乱码：裸 `.js` 经 uhttpd 返回的是 `Content-Type: text/javascript`（无 charset），文件为无 BOM 的 UTF-8，浏览器按 GBK/系统默认编码解码导致注释与中文提示全是乱码。现新增 `export-token-console.html` 阅读页（`<meta charset="utf-8">`，由 `tools/build_export_viewer.py` 从同一份 `docs/export-token-console.js` 生成，内嵌脚本并提供「复制脚本」按钮），页面链接改指向该阅读页；原 `.js` 仍随包分发，控制台用法不变 |
| **1.3.12** | 修复强制停止后点「立即提速」只提示「完成」但状态仍停在「已停止」：前端按钮此前调用 `run-once`，而 `run-once` 在 `force_down.flag` 存在时按设计跳过查询与下发并返回 0（守护进程用同一命令，不能解除标记），导致点按钮既没解除强制停止也没真正提速。现改为调用 `up`（`do_up` 会先清除 `force_down.flag`，再查询并按需下发 `v1/open`、写入新 `last_up`）；替用户点击后的真实下发与状态刷新链路补了断言 |
| **1.3.11** | 新增「强制停止」按钮（`neokuainiao force-down`）：升级固件/重启后本机 `status.json` 清空、服务端仍报已提速，页面停在「状态待确认」且普通「停止提速」按设计隐藏，导致无法关闭。现在按钮在任意状态（`stale` / `running` / `up` / `stop_fail` / 状态文件缺失但有凭证）均可见，点击后无条件下发一次 `v1/close`，清零 `last_up` / `boost_ok` 且状态写入不再继承旧 `last_up`，同时落 `force_down.flag` 让守护进程在恢复前不查询、不下发、不写回「提速中」；失败时显示 `停止失败` 与原因。点「立即提速」或重启服务（保存设置）清除标记。顺带修正普通「停止提速」仍继承旧 `last_up` 导致被守护写回 running 的问题 |
| **1.3.10** | 导入凭证后的状态可见性：v2 协议下输入框不回填令牌（不把 bearer token 留在页面 DOM），刷新后为空，此前无任何说明，容易被误认为「凭证没保存」而反复导入。现新增常驻彩色状态框（绿=有效 / 红=过期 / 橙=待确认 / 灰=未导入）：「凭证已保存 · 当前有效：账号 xxx，有效期至 12-05 22:29（到期前自动续期），文件 /etc/neokuainiao/cred.env。刷新页面或重启都不会丢失」，过期时同一位置转红提示「令牌已过期，需重新导出并导入」；导入成功后主动清空输入框并在通知里说明「清空≠丢失」 |
| **1.3.9** | 修复「假提速」的状态谎报：断电/重启会清空 `/var/run` 下的 `status.json`，`last_up` 归零，而服务端仍可能报 `is_speedup=true`。此前会照样显示「提速中」并跳过下发，用户点「提速」也无反应、看不到「最近提速」。现要求「已提速」必须同时满足「服务端 is_speedup=true」与「本机 last_up>0」，缺少后者时显示「状态待确认」并提示重新下发；点「立即提速」会真正下发一次 `v1/open` 而不是被跳过；1.3.9-2 补齐 apk 包的 `post-upgrade` 钩子（apk-tools v3 升级时只认该钩子，不回退 `post-install`，此前升级后守护不会被重启） |
| **1.3.8** | 双格式产出：OpenWrt 25.x 起包管理器换成 apk-tools 3，`.ipk` 装不上，故新增 `.apk`（v3 ADB 容器）。apk 由 `apk mkpkg` 生成，`arch=noarch`，依赖 `ca-certificates` 在 apk 世界映射为 `ca-bundle`；配置文件走 `/lib/apk/packages/*.conffiles` 保护，升级不覆盖用户设置。CI 同一份源码同时产出 `.ipk` 与 `.apk`，装法见「安装」 |
| **1.3.7-6** | 状态判定与官网严格对齐：官方前端 bundle 中状态机主数据源是 `v2/check_status`，「当前宽带已提速」由 `checkStatusData.is_speedup` 决定；v1 只用于非会员试用倒计时与点击提速后的轮询。故移除 `_query_status` 里「已提速时补查 v1/check_status 取会话时段」的额外请求（v2 不含时段、官网也不展示），消除同一时刻两个接口互相矛盾的读数。`v1/check_status` 的 `ret=5` 是「用户主动关闭」标记，本插件 `stop` 下发 `v1/close` 亦会置位，仅反映历史操作，不可当实时状态 |
| **1.3.7-5** | 修复自动续期「只生效一次」：1.3.7-3 引入的「同一进程只自轮换一次」用变量置位实现，而守护进程长驻不退出，置位后终生不再轮换，第二轮直接假成功；token（2 小时）到期后只能人工重新导入。改为 120 秒时间窗去抖，同一轮重复调用仍只换一次授权码，跨轮必换 |
| **1.3.7-4** | 修复页面永远显示「凭证 未登录 / 暂无状态数据」：`/var/run` 是 `/tmp/run` 的软链，rpcd 对 `file.read` 按 realpath 做 ACL 匹配，而 acl.d 只授权了 `/var/run/neokuainiao/*`，导致 `fs.read(status.json)` 一律 `permission denied`。ACL 补 `/tmp/run/neokuainiao/*` |
| **1.3.7-3** | 修复 ImmortalWrt 25.x（apk 体系）busybox 无 `base64` applet 时 JWT `exp` 解析静默失败：界面显示「剩余 s」为空、`token_ttl=-1`，守护据此判定 token 未知并每轮连打 2~3 次授权码自轮换（白白消耗配额、有风控风险），PKCE 也退化为 `plain`。改为 `base64` → `openssl base64 -d -A` 显式回退，并限制单进程只轮换一次 |
| **1.3.7** | 移除账号密码登录：登录前置风控（验证码档位随频次升级、需设备指纹），路由器无可用浏览器引擎，纯 HTTP 复刻需长期逆向且易招风控。页面收敛为「导入提速凭证」单一入口，同时删掉密码临时文件与 ACL 写入权限。1.3.7-1 起导出脚本随包分发，页面直接给出入口（只装 ipk 也能拿到脚本）；1.3.7-2 修正移除依据口径（原「缺 `client_secret` 所以架构上无解」不成立），功能不变 |
| **1.3.6** | 修复凭证导出脚本：原先"找到 refresh_token 才输出"，而官方页面是公开客户端、恒无 refresh_token，导致只能拿到脱敏诊断；现改为有 `access_token` 即输出单行 JSON 并自动复制。粘贴框增加门禁，非 JSON 且非 `cred.env` 的内容直接拒绝，不再覆盖凭证文件。旧协议 `_save_cred` 改为增量写，修 `down` 会抹掉新协议 token |
| 1.3.5 | 修「检查间隔」改了不生效：守护等待改为 30 秒分片、每片复查配置，改动无需重启即在 30 秒内生效 |
| 1.3.4 | 状态卡恢复「线路」；凭证剩余改为秒级实时倒计时（状态文件新增 `token_exp`） |
| 1.3.3 | 页面内账号密码登录；界面精简，按钮按状态切换 |
| 1.3.2 | 授权码自轮换续期，彻底摆脱 2 小时人工导出 |
| 1.3.0 | 迁移官方新协议 `speedup.xunlei.com`，消除新旧通道互斥（`errno=805`） |
| 1.2.3 | 旧协议：2204 快速重提 + 连续失败主动清理通道 |
| 1.2.0 | 旧协议：修心跳时序死循环 |

完整历史见 `git log`，协议层实测记录见 `docs/`。

## 声明

- 前提：你本人已购买快鸟 / 超级会员权益，且该线路官方客户端可提速。
- 本项目**不提供也不得用于**绕过付费权益、共享账号或免会员提速。
- License：MIT，作者 [xiaodandaodao](https://github.com/xiaodandaodao)。
