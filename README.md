# luci-app-NeoKuaiNiao

迅雷快鸟宽带提速的 LuCI 插件（OpenWrt / QWRT）。两种取凭证方式：

- **仓库**：[github.com/xiaodandaodao/luci-app-NeoKuaiNiao](https://github.com/xiaodandaodao/luci-app-NeoKuaiNiao)
- **License**：MIT
- **维护者**：xiaodandaodao
- **当前版本**：1.3.4-1（QWRT / OpenWrt 21.02+ 实装验证，`PKGARCH:=all` 纯脚本包）
  - **1.3.4：状态卡补回「线路」+ 凭证倒计时改秒级。** 1.3.3 精简时把「线路（省份 / 运营商）」一起删了，现在加回状态卡副行（`线路 广东 / 电信 · 账号 … · 最近提速 …`）。另外修一个体验问题：原来「凭证剩余」只有 `N 小时 M 分`、且只有 daemon 每 `interval` 秒（默认 300）重写状态文件时才变，看起来像卡住不动。现在状态文件多写一个 `token_exp`（绝对过期时刻），前端以 `token_exp - ts` 为基准、按本地流逝每秒自减，显示 `凭证 剩余 1:59:32 · 自动续期`，与实际过期时间一致；**不额外请求服务端**，不影响风控，也不受浏览器/路由器时钟差影响（旧版状态文件没有 `token_exp` 时自动退回 `token_ttl` 差值模式）。
  - **1.3.3：页面内账号密码登录 + 界面精简。** 首次使用**不再需要跑控制台脚本**：在 LuCI 里填迅雷账号和密码即可。做法照抄官方登录页的两步——① `POST /v1/shield/captcha/init`（`action=POST:/v1/auth/signin`，`meta.username` 绑定账号）拿静默盾令牌 `captcha_token`（300s，**不需要用户识别图片**）；② `POST /v1/auth/signin`（`client_id` + `username` + `password` + `captcha_token`）换回 `access_token`，随即写入 `cred.env`，之后由 1.3.2 的自轮换接管。密码只走 tmpfs（`/var/run/neokuainiao/login.pw`，0600）并在请求后立即删除，请求体经 stdin 传递，`ps` 看不到。错误码已映射：`4022` 账号或密码错误、`4001/4002` 验证令牌被拒、`4021` 需要短信验证（此时改用粘贴令牌）。界面同时精简：状态只留「状态 / 带宽 / 账号 / 凭证」，去掉心跳、拨号账号、errno、刷新等无用项；「立即提速 / 停止提速」按状态自动切换；设置项只留「启用」「检查间隔」，旧协议专属参数在 `proto=v1` 时才出现。
  - **1.3.2：改为「授权码自轮换」续期（真正可用）。** 实测官方网页端是**公开客户端**：localStorage 里只有 `access_token` / `expires_at` / `expires_in` / `sub` / `user_id`，**不存在 refresh_token**（任意键名都没有），所以 1.3.1 的 refresh 路线在真实环境永远拿不到凭证。官方前端唯一的重授权手段是 OAuth2 授权码流程，1.3.2 照抄它：① `POST /v1/user/authorize`（`Authorization: Bearer <当前 token>`，带 `code_challenge`/S256）拿到 `code`（120s 有效）；② `POST /v1/auth/token`（`grant_type=authorization_code` + `code_verifier`）换一张新的 `access_token`（`exp` 重新 +7200s）。**只要在过期前滚动，就能一直续下去**，无需 refresh_token、无需人工导出、无需 sessionid。实测：19:22 用 18:40 那张 token 换出 19:22→21:22 的新 token。另一个探明的死路：`/v1/auth/signin/token`（sessionid → token）服务端强制要求 `client_secret`，公开客户端没有；设备码授权页 `/__/auth/device/` 已 404。
  - **1.3.1：access_token 自动续期（refresh_token 路线，本客户端不发放，仅作备用）。** 新协议的 `access_token` 是 JWT，`exp - iat = 7200s`（2 小时）；过期后 `check_status` 退化为 `ret=16`，daemon 既判断不了状态也下发不了 `open`，IP 变动（家用宽带 2–5 天变一次）时就再也提不回来。1.3.1 用 OAuth2 `refresh_token` 走 `POST https://xluser-ssl.xunlei.com/v1/auth/token`（`grant_type=refresh_token`，实测**不需要 client_secret**）在到期前 10 分钟静默换新，并把 rotation 后的新 `refresh_token` 写回 `cred.env`；`v1/open`/`v1/close` 收到 `ret=16` 时也会自动续期并重试一次。失败按 30 分钟退避，避免触发风控。**只要导入时带上 `refresh_token`，就不再有 2 小时人工导出这回事。**
  - **1.3.0：迁移官方新协议 `speedup.xunlei.com`（OAuth2 Bearer）。** 旧协议 `api.portal.swjsq.vip.xunlei.com:81` 的 `/v2/upgrade` 在官方新通道与插件旧通道交替时返回 `errno=805`（proxy failed to communicate with js net server#），表现为「显示提速但速度上不去」。新协议与官方走同一通道，消除互斥。守护进程改为查 `v2/check_status` 的 `is_speedup`（`v1` 在用户主动关闭时返回 `ret=5`、`speed_open` 在 `v2` 下恒 false，都不可用于判断），按整点会话自动续期，下发用 `POST v1/open`、关闭用 `POST v1/close`。
    - **凭证变更**：从官方提速页登录态导出凭证（浏览器控制台脚本 `docs/export-token-console.js`），用 `neokuainiao import-token '<json>'` 导入即可。**导入一次就有长期有效**：access_token 到期前 1 小时（剩 3600s）路由器自动用授权码轮换出新 token 并写回 `cred.env`；`renew` / `refresh` / `rotate` 可手动触发。只有一种情况需要重新导出——token 已经完全过期（自轮换的前提是手上还有一张没过期的 token）。
    - **回退**：`uci set neokuainiao.main.proto=v1 && uci commit neokuainiao` 可切回旧协议 `kpn.sh`（旧脚本仍随包发布）；删除该选项或设为 `v2` 回到新协议。
    - 依赖改为 `curl` + `ca-certificates`（新协议全走 HTTPS）。旧协议相关代码完整保留以便回退。
  - 1.2.3-3：实验性地在 `upgrade` / `keepalive` / `recover` 请求中剥除服务端 `dial_account` 开头的 `2-`，本地状态仍保留服务端原值。依据是官方客户端页面显示的宽带账号不带此前缀；接口字段本身的前缀定义未找到官方说明。若请求仍失败，应恢复前一版。
  - 1.2.3：`errno=2204` 从固定 300 秒退避改为 130 秒快速重提；连续 2 次时主动清理通道并静默续期 sessionID，目标是缩短实测最长 32 分钟的无提速空窗（实际效果需前后对比，见下文）。可在设置页关闭，回到 1.2.2 行为。
- **依赖**：`luci-base` `rpcd` `uclient-fetch` `openssl-util`；不硬绑 curl

1. **页面内账号密码登录**（推荐，1.3.3 起）：在 LuCI 里输迅雷账号和密码，点「登录」即可，无需任何脚本；
2. **粘贴令牌**（备用）：在电脑浏览器打开官方提速页登录，跑 `docs/export-token-console.js`，把 JSON 粘进「高级」。
3. **命令行导入**：`neokuainiao import-token '<json>'`。

登录成功后只保存 `access_token` / `user_id`，日常靠授权码自轮换续期，不再需要密码。
**密码只经内存（tmpfs），登录请求发出后立即删除，不写 flash。**

> 前提：你本人已购买快鸟 / 超级会员权益，且该线路官方客户端可提速。
> 本项目**不提供也不得用于**绕过付费权益、共享账号或免会员提速。

## 它做什么

控制面闭环，不碰数据面（提速是运营商侧改带宽模板）：

```
探测 portal → 查带宽(can_upgrade) → 按需 upgrade → 定时 keepalive → 掉速/会话失效自动重试
```

- 常驻由 `procd` 托管，开机自启，异常自动拉起
- 停止服务时主动 `recover` 恢复带宽，避免占着提速额度
- 请求优先走 WAN 出口（可选绑定接口），避免代理/旁路由导致服务端判「宽带不支持」
- 不硬绑 curl：QWRT 自带 curl 可能与 libcurl 不匹配（`Error relocating`），
  HTTP 走 `wget`/`nc`/`uclient-fetch`，HTTPS 走 `openssl s_client`

### 心跳与时序（1.2.0 起，据路由器日志 + 参考实现 swjsq.py 修正）

服务端把 `upgrade` 与 `keepalive` 视为**同一类「点击」请求**，最小间隔约 120 秒
（被限流时响应里明示 `button_data.can_click_time=120`）。因此：

1. **本轮只要点过 upgrade（errno=0/812 成功、2204 失败都算——实测失败同样点亮
   点击窗口），就不再发心跳**——0 秒后发必被 711 拒，保活白发；加速到期后反被
   513 判掉速，陷入「重提 → 711 → 掉速」死循环（1.1.9 及之前的实测症状）；
   保活留给下一轮（间隔 ≥300 秒，必过窗口）；
2. 重新点击的条件：`BOOST_OK` 未确认 / 心跳判掉速（513、824）/ 距上次成功提速超过
   3 小时兜底；且距上次点击已过 130 秒（CLI 手动调用同样受此保护）；
3. 711 限流不计失败（服务端承诺"稍后快鸟将自动为您重新提速"）；守护进程等过点击
   窗口（约 130 秒）就重试，连续 3 次仍被限流退回 300 秒——重启时 prerm 的 recover
   会点亮点击窗口，首轮 upgrade 必被 711，靠这个分支在 2 分钟内恢复提速；
   513/824 掉速（提速通道被服务端关掉）走**快速重提**：等过点击窗口（130 秒）
   立即重新下发 upgrade（1.2.2 起；此前同样 300 秒），连续 3 次仍未成功才退回
   300 秒。参考实现 `swjsq.py` 也是把掉速当常态兜底（590 秒一轮只发 keepalive、
   每 ~3 小时才 upgrade 且先 `recover` + 等 20 秒）。掉速瞬间刚发的那次心跳/升级
   本身已点亮 120 秒限流窗口，窗口内立刻重发只会换 711——130 秒是「检测到 513
   就直接重试」的物理下限。
4. **2204「启用提速失败#」是服务端瞬时错误，1.2.3 起走专用退出码 4、130 秒
   快速重提**（1.2.2 及以前固定 300 秒）。2204 实测同样点亮 120 秒点击窗口，
   故 130 秒既是下限也够用，低于它只会撞 711。连续 2 次时做一次主动清理：
   用 loginKey 静默换 `sessionID`；只有本轮链条明确收到过 513/824（通道已被
   服务端关闭）才补发 `recover`，避免误关仍在提速的通道（3 小时兜底重新点击时
   也可能撞 2204，那时通道是活的）。`recover` 本身也是「点击」会点亮窗口，
   所以清理后**不**按参考实现的 20 秒立刻重提，而是靠这 130 秒退避等过窗口——
   `swjsq.py` 的 `recover` + 等 20 秒是常规轮换节奏，不适用于错误恢复路径。
   日志依据（11/03–11/04 共 22.5 小时）：10 次掉速中 6 次撞 2204 风暴，最长一次
   连续 6 次失败、32 分 33 秒无提速。**注意**：2204 更像服务端按时间自愈而非按
   重试次数，缩短退避的确定收益是「更早探测到恢复、重试机会更多」，并不保证
   按比例压缩空窗（请求也会变密）；需用自然掉速样本做前后对比再下结论。

## 页面内登录（含图形验证码）

```
账号密码 → POST /login（预期 errorCode=6，服务端下发设备 cookie）
        → 用同一 cookie 取验证码图（拿到 VERIFY_KEY）
        → 带着 verifyKey + verifyCode 再 POST /login → errorCode=0，得到 sessionID + loginKey
```

- 验证码图片由路由器下载后转 base64 交给浏览器显示（img width 280px），**不是**让浏览器直连迅雷
- 输错会自动换一张图，最多不限次数（页面可点「换一张」）
- 密码经 `fs.write` 写入 `/var/run/neokuainiao/login.pw`（0600）→ 脚本读入后立刻删除原文件，
  再转存到 `/var/run/neokuainiao/login/`（0700）供第二次提交使用；成功/取消/超时整目录删除
- `peerID` 取默认出口网卡 MAC + `004V`；`devicesign` 由密码派生
  （`div101.` + md5(sha1(md5("msfdc"+密码+"23333") + pkg + 68 + salt))），与官方客户端一致

> 取验证码需要能读到响应头里的 `Set-Cookie`，因此 HTTP 客户端必须是 `curl` / `wget` / `nc` 之一。
> 若系统里只有 `uclient-fetch`（不输出响应头），页面会提示：`opkg install wget`。

## 组成

| 路径 | 说明 |
|---|---|
| `root/usr/libexec/neokuainiao/kpn.sh` | 核心：登录 + 协议实现 + 守护循环 |
| `root/etc/init.d/neokuainiao` | procd 服务（stop 时 recover + 清登录会话） |
| `root/etc/config/neokuainiao` | UCI 配置（`enabled` / `interval` / `iface`） |
| `root/usr/share/luci/menu.d/` | 菜单项（服务 → 迅雷快鸟提速） |
| `root/usr/share/rpcd/acl.d/` | 权限（仅限本包脚本、凭证文件、`/var/run/neokuainiao/*`） |
| `htdocs/.../view/neokuainiao/overview.js` | LuCI 页面（状态 / 登录 / 凭证导入 / 设置） |
| `tools/build_ipk.py` | macOS/Linux 本地打 ipk（无需 SDK） |
| `tools/kpn-watch.py` | 守护日志**只读**增量巡检：识别掉速 → 2204 风暴 → 恢复窗口，统计 2204/711/会话失效/续期/heal 决策/恢复耗时并分级。`--run` 在线巡检、`--replay <logread文本>` 离线回放、`--reset` 清状态；需带 paramiko 的 Python。状态在 `tmp/kpn-watch.state.json`，事件流水在 `tmp/YYYYMMDD-kpn-watch.jsonl`。**绝不下发 upgrade/recover** |
| `tests/test_2204_retry.py` | 1.2.3 起的重试时序桩测试（不联网、不碰路由器）：`python3 tests/test_2204_retry.py` |
| `tests/test_state_fields.py` | 1.3.4 起：`status.json` 的 `ts / token_ttl / token_exp` 三者自洽（前端秒级倒计时的前提）：`python3 tests/test_state_fields.py` |
| `tests/test_ui_line_map.js` | 1.3.4 起：`region/isp` 代码（`js` / `ctjs`）翻中文的回归测试：`node tests/test_ui_line_map.js` |

## 安装

```bash
# 装包（QWRT 是 opkg；dropbear 无 sftp，别用 scp，走管道）
cat luci-app-NeoKuaiNiao/dist/luci-app-neokuainiao_1.3.4-1_all.ipk \
  | ssh root@192.168.1.1 'cat > /tmp/kpn.ipk'
ssh root@192.168.1.1 'opkg install /tmp/kpn.ipk'
```

LuCI 里「系统 → 软件包 → 上传软件包」也可以，上传后会落在 `/tmp/upload.ipk` 并自动执行安装。

### 兜底：opkg 报 `Malformed package file`

`pkg_init_from_file: Malformed package file` 只有一个常见原因：**打包容器格式选错**。

OpenWrt/QWRT 的 `.ipk` **不是** Debian 的 ar 容器（`!<arch>` + 三成员），而是
**一个 gzip 压缩的 tar**，tar 内放三个文件，顺序是：

```
./debian-binary    内容就是 "2.0\n"
./data.tar.gz
./control.tar.gz
```

注意 `data.tar.gz` 在 `control.tar.gz` **之前**，与 `.deb` 的 ar 顺序相反。
`tools/build_ipk.py` 的 `ipk_write()` 已按此实现，并在 `ipk_verify()` 里自检：
gzip 魔数、成员名与顺序、`debian-binary` 内容、以及 postinst/prerm 的 shell 语法。

自检方法：

```bash
file dist/luci-app-neokuainiao_1.3.4-1_all.ipk   # 应显示 gzip compressed data
tar tzf dist/luci-app-neokuainiao_1.1.9-1_all.ipk
#   ./debian-binary
#   ./data.tar.gz
#   ./control.tar.gz
```

若仍要绕开 opkg，可用随包附送的负载包安装（不写 opkg 数据库，卸载需手工删文件）：

```bash
cat luci-app-NeoKuaiNiao/dist/luci-app-neokuainiao-payload_1.2.3-3.tar.gz \
  | ssh root@192.168.1.1 'cat > /tmp/kpn.tar.gz'
ssh root@192.168.1.1 'tar xzf /tmp/kpn.tar.gz -C / \
  && /etc/init.d/neokuainiao enable \
  && /etc/init.d/neokuainiao restart \
  && rm -f /tmp/luci-indexcache* && rm -rf /tmp/luci-modulecache \
  && killall -HUP rpcd'
```

> 历史坑：1.1.0/1.1.1 的 postinst/prerm 模板里 `{{IPKG_INSTROOT}}` 的双大括号
> 没有经过 `.format()` 还原，原样写进 shell 导致 `bad substitution`。
> 升级时 opkg 会先跑**旧版**残留在 `/usr/lib/opkg/info/` 的 prerm，脚本坏就会
> 中断升级、把包留在半删除状态。修复：手动 `sed -i 's/{{/{/g; s/}}/}/g'`
> 那两个文件后再 `opkg install`。1.1.4 起构建时会用 `sh -n` 自检，不会再出现。

手工卸载（办法二装的）：

```bash
ssh root@192.168.1.1 '/etc/init.d/neokuainiao stop; /etc/init.d/neokuainiao disable
rm -f /etc/init.d/neokuainiao /etc/config/neokuainiao /usr/sbin/neokuainiao
rm -rf /usr/libexec/neokuainiao /usr/share/luci/menu.d/luci-app-neokuainiao.json \
       /usr/share/rpcd/acl.d/luci-app-neokuainiao.json \
       /www/luci-static/resources/view/neokuainiao /etc/neokuainiao'
```

然后打开 **LuCI → 服务 → 迅雷快鸟提速**：

1. 在「账号密码登录」里填账号密码 → **获取验证码** → 按图输入 4 个字符 → **提交验证码**；
2. 登录成功后插件会自动写入凭证、勾上「启用」并立刻跑一轮提速；
3. 页面顶部能看到「当前下行 / 上限」，点「立即提速」可手动重发。

### 备用：凭证导入

```bash
# 电脑上（与路由器同一出口 IP），进入 kp-login.sh 所在目录后：
./kp-login.sh auto          # 按提示输入账号密码与图形验证码
cat /tmp/kp-state.env       # 把输出整段粘到页面「凭证导入」里保存
```

## 命令行

```bash
neokuainiao status                 # 查带宽（当前 / 上限）
neokuainiao up | down              # 下发提速 / 恢复带宽
neokuainiao renew | refresh        # 续期（有 refresh_token 走 refresh，否则授权码自轮换）
neokuainiao rotate                 # 只做自轮换（排障用）
neokuainiao run-once               # 一轮完整流程：查状态 → 按需 open（新协议无心跳）
neokuainiao state                  # 打印状态 JSON

# 登录（密码用文件传，不进 argv）
printf '%s' 'PASSWORD' > /var/run/neokuainiao/login.pw && chmod 600 /var/run/neokuainiao/login.pw
neokuainiao login-prepare <账号>    # 输出 STAGE=captcha + IMAGE_B64=...
neokuainiao login-submit <验证码>   # 成功输出 STAGE=ok / USERID=...
neokuainiao login-refresh           # 换一张
neokuainiao login-cancel            # 清掉临时会话（含临时密码）
```

## 配置项

| UCI | 默认 | 说明 |
|---|---|---|
| `enabled` | `0` | 开启常驻（页面登录成功会自动置 1） |
| `interval` | `300` | 轮询间隔（秒），即两轮「查带宽 → 心跳」之间的等待；服务端对提速/心跳有约 120 秒最小点击间隔（响应里 `can_click_time=120`），提完速的当轮会自动跳过心跳。建议 300~900，最低 120 |
| `fail_retry` | `130` | **1.2.3 新增**：`errno=2204` 瞬时错误的重试间隔（秒）。下限自动钳制到 130 秒点击窗口；填 `0` 回到 1.2.2 的固定 300 秒。非数字回落默认。设置页「2204 重试间隔」 |
| `heal_after` | `2` | **1.2.3 新增**：连续几次 2204 后主动清理通道 + 静默续期 sessionID；填 `0` 关闭。设置页「连续 2204 清理阈值」 |
| `iface` | 空 | 出口接口名（如 `pppoe-wan`），仅 curl 可用时生效 |

> 两个新参数是 `uci` 级开关，写不进 `/etc/config/neokuainiao` 也能工作（脚本用
> `_cfg_def` 兜默认值），这样升级旧配置时不会触发 opkg 的 conffile 冲突。在 LuCI
> 设置页保存一次即可写入具体值。两项都关掉即等效 1.2.2 的重试行为。

> ⚠️ **QWRT 的 uci 不支持省略 section 名的简写**：`uci get neokuainiao.enabled` 会直接
> 失败（rc=1），必须写全 `neokuainiao.<section>.enabled`。且 `uci get <cfg>.@<type>[0]`
> 返回的是 **type 而非 section 名**，不可用于定位。脚本里 `_cfg_section()` 是遍历
> `uci show` 的 section、取第一个带 `enabled` 选项的，故 section 叫 `main` 还是 `config`
> 都能工作。前端 `uci.set('neokuainiao','main',...)` 仍写死 `main`，改默认段名前先同步这里。

## 协议 errno 速查

| errno | message | 性质 | 处理 |
|---|---|---|---|
| `0` | — | 成功 | 正常 |
| `812` | `speedup server already speed up` | **成功**（服务器记录该线路已在提速中） | 视为已提速，本会话后续轮次跳过重复下发（`BOOST_OK`），距上次提速超过 3 小时才兜底确认一次 |
| `711` | `client request too frequent` | **限流**，非故障；服务端承诺"稍后快鸟将自动为您重新提速" | 不计失败；守护进程等过点击窗口（约 130 秒）重试，连续 3 次仍被限流则退回 300 秒节奏 |
| `513` / `824` | speedup closed | **掉速**（服务端已关闭提速） | 清 `BOOST_OK`，下一轮重新下发提速 |
| `2204` | `启用提速失败#` | 服务端瞬时错误 | **1.2.3 起**专用退出码 4、`fail_retry`（默认 130 秒）后重提；连续 `heal_after` 次做一次「recover（仅通道已关闭时）+ 静默续期 sessionID」。本轮不再发心跳（刚点过，发了也被 711 拒）。1.2.2 及以前固定 300 秒 |
| `715` / `717` / `718` | session 失效 | 需续期 | 自动 `_renew_session` 后重试 |
| `6` | 需要图形验证码 | 登录阶段 | 页面取图，输入 4 个字符 |
| 其他 | — | 真失败 | `state=up_fail` / `keepalive_fail`，计入失败计数 |

> 曾把 `711` 误判成"已提速"、把 `812` 当成报错，都是因为**没查 message 字段**。
> 排查任何 errno 先用 `KPN_VERBOSE=1 neokuainiao up 2>&1 | grep raw:` 看原始响应。

> ⚠️ `CUR_DOWN="$MAX_DOWN"` 是乐观假设：`bandwidth` 接口的 `downstream` 不实时反映
> 运营商侧改动，提速下发后它可能仍返回旧值。判断是否真提速请以**实测网速**为准，
> 不要只看页面数字。

## 状态文件

`/var/run/neokuainiao/status.json` —— LuCI 页面读它渲染：

```json
{"ts":...,"state":"running","cur_down":512000,"max_down":512000,
 "up_cur":40960,"up_supported":0,"errno":"","msg":"",
 "province":"江苏","sp":"电信","dial":"2-...","userid":"...","has_session":"1","last_up":...,"boost_ok":...}
```

带宽单位 **Kbps**（`204800` = 200 Mbps）。

`last_up`（最近一次点击类请求的时间戳）和 `boost_ok`（是否已确认在提速状态）会被
下一次 CLI 调用继承——手动 `run-once`/`up` 是新进程，不继承就会在服务端已提速的
状态下重复点击 upgrade（1.2.1 修复；`boost_ok` 仅当上一轮 `state=running` 时才继承，
心跳刚失败说明提速状态可能已丢，必须重新点击）。

`state` 取值：`running` / `up` / `down` / `disabled` / `no_cred` / `no_upgrade` / `up_fail` / `keepalive_fail`。

## 自建包

```bash
python3 tools/build_ipk.py           # 输出 dist/luci-app-neokuainiao_<ver>-<rel>_all.ipk
```

打包规则对齐 `feeds/luci/luci.mk`：`root/* → /`、`htdocs/* → /www/`，
`/etc/init.d/*`、`/usr/libexec/*.sh`、`/usr/sbin/*` 保持 0755，其余 0644，属主 root:root。

## 排查

| 现象 | 处理 |
|---|---|
| 取验证码失败，日志提示只有 uclient-fetch | `opkg install wget`（需要能读 `Set-Cookie` 的客户端） |
| 登录 `errorCode=3` | 账号或密码错；注意输入法别把 `! ( *` 打成全角 |
| 登录 `errorCode=13` | peerID / devicesign / 密码 之一不对（改了密码需重新登录） |
| 登录 `errorCode=6` 反复 | 验证码识别错，点「换一张」再试；每题自动换图 |
| 登录 `errorCode=724` | 账号被风控，停手 2 小时以上，或先用手机迅雷 APP 正常登录一次 |
| 页面状态一直是「未导入凭证」 | `cred.env` 是否存在、是否含 `KP_USERID`/`KP_PEERID` |
| `state=no_upgrade` | 线路被判不可提速，或被代理改了源 IP；检查 `iface` 与分流 |
| `errno=715/717/718` | sessionID 过期，插件自动用 loginKey 续期；持续失败需重新登录 |
| 心跳总是 `errno=711`（请求太频繁） | 间隔低于服务端下限（约 120s），或刚提完速就当轮发心跳（1.2.0 起已自动避开）；若仍频繁，检查是否开着多个页面/脚本在手动触发 |
| 提速后过几分钟回落 | 看日志确认心跳是否返回 0；`errno=513` 即服务端关提速（运营商侧会话时效，无法根治），插件自动重新下发——1.2.2 起约 2 分钟内恢复，仍频繁掉速时重新登录换 sessionID 试试 |
| 掉速后连续刷 `2204`、十几分钟才恢复 | 1.2.3 起自动走 130 秒快速重提，连续 2 次会清理通道并续期 sessionID；日志里应有「本轮 2204 瞬时错误…130 秒后重试」和「连续 2 次 2204…」。若仍是 300 秒节奏，检查 `uci get neokuainiao.main.fail_retry` 是否被设成 0 |
| 想完全回到 1.2.2 的重试行为 | 设置页把「2204 重试间隔」填 `0`、「连续 2204 清理阈值」填 `0` 并保存 |
