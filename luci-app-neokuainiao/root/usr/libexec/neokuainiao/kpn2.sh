#!/bin/sh
# =============================================================================
# kpn2.sh —— NeoKuaiNiao 核心 v2：迅雷快鸟「新协议」实现（speedup.xunlei.com）
#
# 背景（2026-11-29 实测）
#   官方网页 k.xunlei.com 已迁移到 vip.xunlei.com/pages/2023/broadband-speed/m/，
#   提速控制面改为 speedup.xunlei.com（HTTPS + OAuth2 Bearer），旧协议
#   api.portal.swjsq.vip.xunlei.com:81 的 /v2/upgrade 在新旧通道交替时会返回
#   errno=805（proxy failed to communicate with js net server#）。
#   本文件实现新协议，与官方走同一套通道语义，消除通道互斥。
#
# 协议要点
#   鉴权：Authorization: Bearer <access_token>  +  x-device-id / Platform / Origin
#   查状态：GET  v1/check_status?user_id=    → speed_open 为准确提速开关，
#                                            start_time/end_time 为整点会话时段
#   下发：  POST v1/open   {exp_ver:"",user_id}   （exp_ver="2" 为试用通道）
#   关闭：  POST v1/close  {user_id}
#   绑定：  POST v1/bind   {user_id}
#   提速是「开关」语义：下发一次后运营商侧持续生效，按整点会话续期；
#   token 仅下发/关闭时需要，check_status 可按源 IP 反查，故 token 过期不立即掉速。
#
# 凭证
#   /etc/neokuainiao/cred.env：
#     KP_TOKEN='<access_token>'          # JWT，2 小时有效
#     KP_REFRESH_TOKEN='<refresh_token>' # 可空：该客户端不发放（见下）
#     KP_USERID='<user_id>'              # 与旧协议 userid 相同
#   token 不落盘到项目文件、不进配置备份（cred.env 权限 600）。
#
# token 生命周期（2026-11-29 实测）
#   access_token 是 JWT（iss=xluser-ssl.xunlei.com, aud=<client_id>），exp - iat = 7200s。
#   ● 官方网页端是「公开客户端」：localStorage 里只有 access_token/expires_at，
#     没有 refresh_token（任意键名都没有），所以 refresh 路线走不通。
#   ● 真正的续期手段是 OAuth2 授权码「自轮换」，两步：
#       1) POST {AUTH_BASE}/v1/user/authorize   （Authorization: Bearer <当前 token>）
#          body {client_id, response_type:"code", redirect_uri, state,
#                scope:"profile user sso", code_challenge, code_challenge_method:"S256"}
#          → {"code":"...", "expires_in":120}
#       2) POST {AUTH_BASE}/v1/auth/token
#          body {client_id, grant_type:"authorization_code", code,
#                code_verifier, redirect_uri}
#          → 新 access_token（exp 重新 +7200s）
#     只要在过期前执行一轮，就能一直滚下去，不需要 refresh_token、不需要人工导出。
#     实测：19:22 用 18:40 那张 token 换出 19:22→21:22 的新 token。
#   ● /v1/auth/signin/token（sessionid → token）被服务端要求 client_secret，
#     公开客户端没有 secret，该路不通；设备码授权页 /__/auth/device/ 已 404。
#   ● 新协议没有 keepalive/心跳接口，提速保持靠「有效 token + 定期 open」，
#     官方 FAQ 措辞也是「自动定时重连」。
#
# 子命令（与 kpn.sh 完全一致，LuCI / init.d 零改动）
#   status | up | down | renew | run-once | daemon | state | refresh
#   import-token <json>   从浏览器导出的凭证 JSON 中提取 token/user_id（refresh 可空）
#   token-set <token>     直接设置 access_token
#   rotate                手动执行一次自轮换（refresh_token 缺失时的续期手段）
# =============================================================================

set -u

CONF=neokuainiao
CRED_DIR="${KPN_CRED_DIR:-/etc/neokuainiao}"
CRED="$CRED_DIR/cred.env"
RUN_DIR="${KPN_RUN_DIR:-/var/run/neokuainiao}"
ST_FILE="$RUN_DIR/status.json"
# 强制停止标记：存在期间守护进程不检查、不自动下发，也不把状态写回 running；
# 用户在页面点「立即提速」或重启服务（保存设置 / 启用服务）时清除。
FORCE_DOWN_FILE="$RUN_DIR/force_down.flag"
LOG_TAG=neokuainiao

# 新协议常量
API_BASE="https://speedup.xunlei.com"
# OAuth2（i.xunlei.com）—— 与官方提速页 SPA 同一 client_id，用于 refresh_token 续期
AUTH_BASE="https://xluser-ssl.xunlei.com"
CLIENT_ID="${KP_CLIENT_ID:-ZN3CT_2NLl6a5Q7n}"
DEVICE_ID="${KP_DEVICE_ID:-0011223344556677}"
UA="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/120 Safari/537.36"
ORIGIN="https://vip.xunlei.com"
REFERER="https://vip.xunlei.com/pages/2023/broadband-speed/m/"
# 自轮换（授权码）用：与官方提速页同一 client_id / redirect_uri / scope
AUTH_ORIGIN="https://i.xunlei.com"
REDIRECT_URI="${KP_REDIRECT_URI:-https://vip.xunlei.com/pages/2023/broadband-speed/m/}"
AUTH_SCOPE="profile user sso"
# 提前多久续期（秒）。token 寿命 7200s，提前 1 小时轮换＝每小时一次，
# 失败也有足够余量重试（退避 15 分钟，最多还有 3 次机会）。
RENEW_BEFORE="${KPN_RENEW_BEFORE:-3600}"

KP_USERID="${KP_USERID:-}"
KP_TOKEN="${KP_TOKEN:-}"
KP_REFRESH_TOKEN="${KP_REFRESH_TOKEN:-}"

# 运行态
CUR_DOWN=0; MAX_DOWN=0; UP_CUR=0; UP_SUPPORTED=0
ERRNO=""; MSG=""; PROVINCE=""; SP=""
LAST_UP=0; BOOST_OK=0
INTERVAL=300

_log()  { echo "[neokuainiao-v2] $*"; logger -t "$LOG_TAG" "$*" 2>/dev/null; }
_warn() { echo "[neokuainiao-v2] $*" >&2; logger -t "$LOG_TAG" "WARN: $*" 2>/dev/null; }
_die()  { _warn "错误：$*"; exit 1; }

# ------------------------------- 配置 ----------------------------------------
CFG_SECTION=""
_cfg_section() {
  [ -n "$CFG_SECTION" ] && { printf '%s' "$CFG_SECTION"; return 0; }
  local s="" name
  for name in $(uci show "$CONF" 2>/dev/null | grep -E "^${CONF}\.[^.=]+=" | cut -d. -f2 | cut -d= -f1); do
    if uci -q get "${CONF}.${name}.enabled" >/dev/null 2>&1; then s="$name"; break; fi
  done
  [ -z "$s" ] && s=$(uci show "$CONF" 2>/dev/null | grep -E "^${CONF}\.[^.=]+=" | head -1 | cut -d. -f2 | cut -d= -f1)
  CFG_SECTION="$s"; printf '%s' "$s"
}
_cfg() { local s; s=$(_cfg_section); [ -n "$s" ] || return 1; uci -q get "${CONF}.${s}.$1" 2>/dev/null; }
_cfg_def(){ local v; v=$(_cfg "$1"); [ -n "$v" ] && echo "$v" || echo "$2"; }
_interval(){ local v; v=$(_cfg_def interval 300); case "$v" in ''|*[!0-9]*) v=300;; esac; echo "$v"; }
_enabled() { [ "$(_cfg_def enabled 0)" = "1" ]; }

# ------------------------------- 凭证 ----------------------------------------
_load_cred() {
  [ -f "$CRED" ] && . "$CRED" >/dev/null 2>&1
  KP_USERID="${KP_USERID:-${USERID:-}}"
  KP_TOKEN="${KP_TOKEN:-${OAUTH_TOKEN:-${TOKEN:-}}}"
  KP_REFRESH_TOKEN="${KP_REFRESH_TOKEN:-}"
}
_save_cred_fields() {
  # 仅重写凭证文件里我们管理的字段，保留旧协议字段供回退
  mkdir -p "$CRED_DIR"; umask 077
  local tmp="$CRED.tmp.$$"
  if [ -f "$CRED" ]; then
    grep -v -E '^(KP_TOKEN|KP_REFRESH_TOKEN|KP_USERID|OAUTH_TOKEN|TOKEN|USERID)=' "$CRED" > "$tmp" 2>/dev/null || true
  fi
  printf "KP_TOKEN='%s'\n" "$KP_TOKEN" >> "$tmp"
  [ -n "${KP_REFRESH_TOKEN:-}" ] && printf "KP_REFRESH_TOKEN='%s'\n" "$KP_REFRESH_TOKEN" >> "$tmp"
  printf "KP_USERID='%s'\n" "$KP_USERID" >> "$tmp"
  mv "$tmp" "$CRED"; chmod 600 "$CRED" 2>/dev/null
}

# ------------------------------- 工具 ----------------------------------------
_jget() {
  local k="$1" j="$2" v
  # 1) 字符串值 "k":"v"
  v=$(printf '%s' "$j" | sed -n "s/.*\"$k\"[[:space:]]*:[[:space:]]*\"\([^\"]*\)\".*/\1/p" | head -1)
  # 2) 布尔值 true/false（必须放在数字前，否则数字字符类会误吞）
  #    分两次 sed 匹配，避免依赖 BRE 的 \| 扩展（busybox sed 行为不一）
  if [ -z "$v" ]; then
    v=$(printf '%s' "$j" | sed -n "s/.*\"$k\"[[:space:]]*:[[:space:]]*true.*/true/p" | head -1)
  fi
  if [ -z "$v" ]; then
    v=$(printf '%s' "$j" | sed -n "s/.*\"$k\"[[:space:]]*:[[:space:]]*false.*/false/p" | head -1)
  fi
  # 3) 数值（纯数字，允许负号/小数点）
  if [ -z "$v" ]; then
    v=$(printf '%s' "$j" | sed -n "s/.*\"$k\"[[:space:]]*:[[:space:]]*\(-\{0,1\}[0-9][0-9.]*\)[^0-9.].*/\1/p" | head -1)
  fi
  printf '%s' "$v"
}
_vraw() { [ "${KPN_VERBOSE:-0}" = "1" ] && _log "raw: $1" >&2; }
# 在 $(...) 捕获上下文里用的日志：必须走 stderr，否则会污染返回值
_note() { echo "[neokuainiao-v2] $*" >&2; logger -t "$LOG_TAG" "$*" 2>/dev/null; }

# --------------------------- token 生命周期 ---------------------------------
# base64 编解码。1.3.7-3：ImmortalWrt 25.x（apk 体系）的 busybox 常常不带
# base64 applet，裸调 `base64` 会静默失败——后果是 JWT 的 exp 解析不出来
# （界面显示「剩余 s」、token_ttl=-1），进而每次检查都判定「token 未知=过期」
# 并连打 2~3 次自轮换，白白消耗授权码配额。必须显式回退 openssl。
_b64dec() {
  if command -v base64 >/dev/null 2>&1; then
    base64 -d 2>/dev/null
  elif command -v openssl >/dev/null 2>&1; then
    openssl base64 -d -A 2>/dev/null
  else
    return 1
  fi
}
_b64enc() {
  if command -v base64 >/dev/null 2>&1; then
    base64 2>/dev/null | tr -d '\n'
  elif command -v openssl >/dev/null 2>&1; then
    openssl base64 -A 2>/dev/null | tr -d '\n'
  else
    return 1
  fi
}
# access_token 是 JWT：payload 里 exp - iat = 7200s。用 exp 判断剩余寿命，
# 比本地记录导入时间可靠（手工 token-set / 时区变化都不会算错）。
_jwt_exp() {
  local p
  p=$(printf '%s' "$1" | cut -d. -f2)
  [ -n "$p" ] || return 1
  # base64url → base64，补齐 padding（用 sed 而非 tr，避开 busybox tr 的选项歧义）
  p=$(printf '%s' "$p" | sed 's/-/+/g; s/_/\//g')
  case $(( ${#p} % 4 )) in
    2) p="${p}==" ;;
    3) p="${p}=" ;;
  esac
  printf '%s' "$p" | _b64dec | sed -n 's/.*"exp"[[:space:]]*:[[:space:]]*\([0-9][0-9]*\).*/\1/p' | head -1
}
# 剩余秒数；无法解析输出空串
_token_ttl() {
  local exp now
  exp=$(_jwt_exp "${1:-$KP_TOKEN}")
  [ -n "$exp" ] || { printf ''; return 1; }
  now=$(date +%s)
  printf '%s' $(( exp - now ))
}

# refresh 失败退避：避免每轮都打服务端（风控风险）
REFRESH_FAIL_FILE="$RUN_DIR/refresh_fail.ts"
_refresh_allowed() {
  [ "${KPN_REFRESH_FORCE:-0}" = "1" ] && return 0
  [ -f "$REFRESH_FAIL_FILE" ] || return 0
  local t; t=$(cat "$REFRESH_FAIL_FILE" 2>/dev/null)
  case "$t" in ''|*[!0-9]*) return 0 ;; esac
  [ $(( $(date +%s) - t )) -ge 1800 ] || return 1
}
_refresh_mark_fail() { mkdir -p "$RUN_DIR"; date +%s > "$REFRESH_FAIL_FILE" 2>/dev/null; }
_refresh_clear_fail() { rm -f "$REFRESH_FAIL_FILE" 2>/dev/null; }

# 自轮换失败退避：授权码有配额，失败后 15 分钟内不再重试
ROTATE_FAIL_FILE="$RUN_DIR/rotate_fail.ts"
_rotate_allowed() {
  [ "${KPN_ROTATE_FORCE:-0}" = "1" ] && return 0
  [ -f "$ROTATE_FAIL_FILE" ] || return 0
  local t; t=$(cat "$ROTATE_FAIL_FILE" 2>/dev/null)
  case "$t" in ''|*[!0-9]*) return 0 ;; esac
  [ $(( $(date +%s) - t )) -ge 900 ] || return 1
}
_rotate_mark_fail() { mkdir -p "$RUN_DIR"; date +%s > "$ROTATE_FAIL_FILE" 2>/dev/null; }
_rotate_clear_fail() { rm -f "$ROTATE_FAIL_FILE" 2>/dev/null; }

# PKCE：回显 "verifier challenge method"。S256 优先；无 openssl 时用 sha256sum+xxd；
# 两者都没有才降级 plain（服务端是否接受未验证，仅作兜底）。
_pkce() {
  local v="" c="" m=S256
  if command -v openssl >/dev/null 2>&1; then
    v=$(openssl rand -base64 32 2>/dev/null | tr -d '\n')
  fi
  [ -n "$v" ] || v=$(head -c 32 /dev/urandom 2>/dev/null | _b64enc)
  v=$(printf '%s' "$v" | sed 's/+/-/g; s|/|_|g; s/=//g')
  [ -n "$v" ] || return 1
  if command -v openssl >/dev/null 2>&1; then
    c=$(printf '%s' "$v" | openssl dgst -sha256 -binary 2>/dev/null | _b64enc)
  elif command -v sha256sum >/dev/null 2>&1 && command -v xxd >/dev/null 2>&1; then
    c=$(printf '%s' "$v" | sha256sum | cut -d' ' -f1 | xxd -r -p | _b64enc)
  fi
  c=$(printf '%s' "$c" | sed 's/+/-/g; s|/|_|g; s/=//g')
  if [ -z "$c" ]; then c="$v"; m=plain; fi
  printf '%s %s %s' "$v" "$c" "$m"
}

# 自轮换：当前 token（Bearer）→ 授权码 → 新 token。整个流程就是官方前端的做法。
# 过期 token 换不出授权码，所以必须在 ttl 归零之前跑（守护进程每次 < need 就续）。
_do_rotate() {
  if [ -z "${KP_TOKEN:-}" ]; then
    ERRNO="no_token"; MSG="缺少 access_token，无法自轮换（请重新导入登录态）"; return 1
  fi
  local ttl; ttl=$(_token_ttl)
  case "$ttl" in
    ''|*[!0-9-]*) ;;
    *) [ "$ttl" -le 30 ] && {
         ERRNO="token_expired"; MSG="access_token 已过期（剩余 ${ttl}s），无法自轮换，请重新导入登录态"
         return 1; } ;;
  esac
  if ! _rotate_allowed; then
    ERRNO="rotate_backoff"; MSG="自轮换失败退避中（15 分钟后再试）"; return 1
  fi
  # 1.3.7-5：去抖改成「时间窗口」，不再用进程级一次性标记。
  # 1.3.7-3 用 _ROTATED_ONCE 抑制同一轮（do_status / _ensure_token /
  # _query_status 会各调一次续期）的重复换码，但该变量置位后再不复位；
  # 守护进程长驻，于是「终生只续期一次」——下一轮该续期时直接 return 0
  # 装作成功，2 小时后 token 过期即永久锁死，只能人工重新导入登录态。
  # 现在只抑制同一轮内的重复请求：默认 120s 窗口，远小于检查间隔，
  # 每轮仍能真正轮换一次；KPN_ROTATE_MIN_GAP=0 可关闭去抖（排障用）。
  local _now_ts _gap
  _gap="${KPN_ROTATE_MIN_GAP:-120}"
  case "$_gap" in ''|*[!0-9]*) _gap=120 ;; esac
  _now_ts=$(date +%s)
  if [ "${KPN_ROTATE_FORCE:-0}" != "1" ] && [ "${_ROTATE_LAST_TS:-0}" != "0" ] \
     && [ $(( _now_ts - _ROTATE_LAST_TS )) -lt "$_gap" ]; then
    return 0
  fi
  _ROTATE_LAST_TS="$_now_ts"
  local pv pc pm st body r code at rt ec desc
  set -- $(_pkce 2>/dev/null)
  pv="${1:-}"; pc="${2:-}"; pm="${3:-S256}"
  [ -n "$pv" ] || { ERRNO="pkce"; MSG="无法生成 PKCE 校验串"; return 1; }
  st="$(date +%s)$$"
  body=$(printf '{"client_id":"%s","response_type":"code","redirect_uri":"%s","state":"%s","scope":"%s","code_challenge":"%s","code_challenge_method":"%s"}' \
    "$CLIENT_ID" "$REDIRECT_URI" "$st" "$AUTH_SCOPE" "$pc" "$pm")
  r=$(curl -s --max-time 20 -X POST -A "$UA" \
    -H "Content-Type: application/json" -H "Platform: web" \
    -H "Origin: $AUTH_ORIGIN" -H "Referer: $AUTH_ORIGIN/center/account/personal/oauth/" \
    -H "Authorization: Bearer $KP_TOKEN" \
    --data "$body" "$AUTH_BASE/v1/user/authorize" 2>/dev/null)
  _vraw "$r"
  code=$(_jget code "$r")
  if [ -z "$code" ]; then
    ec=$(_jget error_code "$r"); [ -z "$ec" ] && ec=$(_jget error "$r")
    desc=$(_jget error_description "$r"); [ -z "$desc" ] && desc=$(_jget message "$r")
    ERRNO="${ec:-authorize_fail}"; MSG="自轮换失败（换授权码）：${desc:-无响应}"
    _rotate_mark_fail
    _note "$MSG"
    return 1
  fi
  body=$(printf '{"client_id":"%s","grant_type":"authorization_code","code":"%s","code_verifier":"%s","redirect_uri":"%s"}' \
    "$CLIENT_ID" "$code" "$pv" "$REDIRECT_URI")
  r=$(curl -s --max-time 20 -X POST -A "$UA" \
    -H "Content-Type: application/json" -H "Platform: web" -H "Origin: $AUTH_ORIGIN" \
    --data "$body" "$AUTH_BASE/v1/auth/token" 2>/dev/null)
  _vraw "$r"
  at=$(_jget access_token "$r")
  if [ -z "$at" ]; then
    ec=$(_jget error_code "$r"); [ -z "$ec" ] && ec=$(_jget error "$r")
    desc=$(_jget error_description "$r"); [ -z "$desc" ] && desc=$(_jget message "$r")
    ERRNO="${ec:-token_fail}"; MSG="自轮换失败（换 token）：${desc:-无响应}"
    _rotate_mark_fail
    _note "$MSG"
    return 1
  fi
  KP_TOKEN="$at"
  rt=$(_jget refresh_token "$r")
  [ -n "$rt" ] && KP_REFRESH_TOKEN="$rt"
  _rotate_clear_fail; _refresh_clear_fail
  _ROTATE_LAST_TS=$(date +%s)
  _save_cred_fields
  ERRNO=""; MSG=""
  _note "access_token 已自轮换，剩余 $(_token_ttl)s"
  return 0
}

# 续期入口：有 refresh_token 先走 refresh（更省一次往返），否则自轮换
_renew() {
  if [ -n "${KP_REFRESH_TOKEN:-}" ] && _do_refresh; then return 0; fi
  _do_rotate
}

# 静默续期：POST /v1/auth/token  grant_type=refresh_token（实测无需 client_secret）
# 成功时更新 KP_TOKEN（及 rotation 后的 KP_REFRESH_TOKEN）并写回 cred.env。
_do_refresh() {
  if [ -z "${KP_REFRESH_TOKEN:-}" ]; then
    ERRNO="no_refresh"; MSG="缺少 refresh_token，请重新导出登录态（import-token）"
    return 1
  fi
  if ! _refresh_allowed; then
    ERRNO="refresh_backoff"; MSG="续期失败退避中（30 分钟后再试）"
    return 1
  fi
  local body r at rt
  body=$(printf '{"client_id":"%s","grant_type":"refresh_token","refresh_token":"%s"}' \
    "$CLIENT_ID" "$KP_REFRESH_TOKEN")
  r=$(curl -s --max-time 20 -X POST -A "$UA" \
    -H "Content-Type: application/json" -H "Platform: web" \
    -H "Origin: $ORIGIN" -H "Referer: $REFERER" -H "x-device-id: $DEVICE_ID" \
    --data "$body" "$AUTH_BASE/v1/auth/token" 2>/dev/null)
  _vraw "$r"
  at=$(_jget access_token "$r")
  if [ -z "$at" ]; then
    local ec desc
    ec=$(_jget error_code "$r"); [ -z "$ec" ] && ec=$(_jget error "$r")
    desc=$(_jget error_description "$r"); [ -z "$desc" ] && desc=$(_jget message "$r")
    ERRNO="${ec:-refresh_fail}"; MSG="续期失败：${desc:-无响应}"
    _refresh_mark_fail
    _note "access_token 续期失败 errno=${ERRNO} ${MSG}"
    return 1
  fi
  KP_TOKEN="$at"
  rt=$(_jget refresh_token "$r")
  # rotation：只有服务端明确返回新 refresh_token 才覆盖，避免把长期凭证写坏
  [ -n "$rt" ] && KP_REFRESH_TOKEN="$rt"
  _refresh_clear_fail
  _save_cred_fields
  ERRNO=""; MSG=""
  _note "access_token 已静默续期，剩余 $(_token_ttl)s"
  return 0
}

# 保证 access_token 剩余寿命 > need 秒；不足则续期一次
_ensure_token() {
  local need="${1:-600}" ttl
  if [ -z "${KP_TOKEN:-}" ]; then _renew; return $?; fi
  ttl=$(_token_ttl)
  case "$ttl" in
    ''|*[!0-9-]*) _renew; return $? ;;        # 解析不出 exp：当过期处理
  esac
  [ "$ttl" -gt "$need" ] && return 0
  _renew
}

# 通用 API 调用：GET。token 为空时不带 Authorization（check_status 可按 IP 反查）
_api_get() {
  local ep="$1" params="${2:-}" url
  url="$API_BASE/$ep"
  [ -n "$params" ] && url="$url?$params"
  if [ -n "$KP_TOKEN" ]; then
    curl -s --max-time 20 -A "$UA" \
      -H "Platform: web" -H "Origin: $ORIGIN" -H "Referer: $REFERER" \
      -H "x-device-id: $DEVICE_ID" -H "Channel: " \
      -H "Authorization: Bearer $KP_TOKEN" "$url" 2>/dev/null
  else
    curl -s --max-time 20 -A "$UA" \
      -H "Platform: web" -H "Origin: $ORIGIN" -H "Referer: $REFERER" \
      -H "x-device-id: $DEVICE_ID" -H "Channel: " "$url" 2>/dev/null
  fi
}
# 通用 API 调用：POST JSON
# ret=16（登录失效）时自动静默续期并重试一次——下发/关闭都依赖它。
# 注意：本函数在 $(...) 中被调用，日志只能走 stderr（_note），否则污染返回值。
_api_post() {
  local ep="$1" body="$2" params="${3:-}" url r ret
  url="$API_BASE/$ep"
  [ -n "$params" ] && url="$url?$params"
  local tried=0
  while :; do
    # token 缺失直接失败（下发/关闭必须带 token）
    [ -z "$KP_TOKEN" ] && { ERRNO="no_token"; MSG="缺少 access_token，请先导入登录凭证"; return 1; }
    r=$(curl -s --max-time 20 -X POST -A "$UA" \
      -H "Content-Type: application/json" -H "Platform: web" \
      -H "Origin: $ORIGIN" -H "Referer: $REFERER" \
      -H "x-device-id: $DEVICE_ID" -H "Channel: " \
      -H "Authorization: Bearer $KP_TOKEN" \
      --data "$body" "$url" 2>/dev/null)
    ret=$(_jget ret "$r")
    if [ "$ret" = "16" ] && [ "$tried" = "0" ]; then
      tried=1
      _note "$ep 返回 ret=16（登录失效），尝试续期后重试"
      _renew && continue
      _note "续期失败（${MSG}），放弃重试"
    fi
    printf '%s' "$r"
    return 0
  done
}

# ------------------------------- 状态文件 ------------------------------------
_inherit_last_up() {
  # 强制停止期间、或 do_down/do_force_down 显式清零时，不得把旧 last_up 继承回来：
  # 否则「停止」写下的仍然是旧记录，服务端一旦仍报 is_speedup=true，
  # _boost_confirmed 立即为真，下一轮又显示「提速中」，关不掉。
  [ -f "$FORCE_DOWN_FILE" ] && return 0
  [ "${KPN_RESET_LAST_UP:-0}" = "1" ] && return 0
  [ "${LAST_UP:-0}" = "0" ] && [ -f "$ST_FILE" ] || return 0
  local prev
  prev=$(sed -n 's/.*"last_up":\([0-9][0-9]*\).*/\1/p' "$ST_FILE" 2>/dev/null | head -1)
  [ -n "$prev" ] && LAST_UP="$prev"
  return 0
}
_inherit_state() {
  [ -f "$ST_FILE" ] || return 0
  local prev st
  prev=$(sed -n 's/.*"last_up":\([0-9][0-9]*\).*/\1/p' "$ST_FILE" 2>/dev/null | head -1)
  [ -n "$prev" ] && LAST_UP="$prev"
  [ "${BOOST_OK:-0}" = "0" ] || return 0
  st=$(sed -n 's/.*"state":"\([^"]*\)".*/\1/p' "$ST_FILE" 2>/dev/null | head -1)
  [ "$st" = "running" ] && BOOST_OK=1
  return 0
}
_state_write() {
  local state="$1" msg="${2:-}" ttl exp
  _inherit_last_up
  # 续期能力：refresh（有长期凭证）> rotate（自轮换滚下去）> none
  if [ -n "${KP_REFRESH_TOKEN:-}" ]; then RENEW_MODE=refresh
  elif [ -n "${KP_TOKEN:-}" ]; then RENEW_MODE=rotate
  else RENEW_MODE=none; fi
  msg=$(printf '%s' "$msg" | tr -d '"\\' | tr '\n' ' ')
  # token 剩余寿命（秒）；无法解析写 -1，供 LuCI 展示「还有多久过期」
  ttl=$(_token_ttl 2>/dev/null)
  case "$ttl" in ''|*[!0-9-]*) ttl=-1 ;; esac
  # token 绝对过期时刻（epoch）。前端要用它做秒级倒计时：
  # 只给 ttl 的话，状态文件每 interval 秒才写一次，倒计时会卡住不动。
  exp=$(_jwt_exp "${KP_TOKEN:-}" 2>/dev/null)
  case "$exp" in ''|*[!0-9]*) exp=0 ;; esac
  mkdir -p "$RUN_DIR"
  cat > "$ST_FILE.$$" <<EOF
{"ts":$(date +%s),"state":"${state}","renew":"${RENEW_MODE}","cur_down":${CUR_DOWN:-0},"max_down":${MAX_DOWN:-0},"up_cur":${UP_CUR:-0},"up_supported":${UP_SUPPORTED:-0},"errno":"${ERRNO}","msg":"${msg}","province":"${PROVINCE}","sp":"${SP}","dial":"","userid":"${KP_USERID:-}","has_session":"$([ -n "${KP_TOKEN:-}" ] && echo 1 || echo 0)","has_refresh":"$([ -n "${KP_REFRESH_TOKEN:-}" ] && echo 1 || echo 0)","token_ttl":${ttl},"token_exp":${exp},"last_up":${LAST_UP:-0},"boost_ok":${BOOST_OK:-0}}
EOF
  mv "$ST_FILE.$$" "$ST_FILE" 2>/dev/null
  chmod 644 "$ST_FILE" 2>/dev/null
}
do_state() {
  _load_cred
  [ -f "$ST_FILE" ] && cat "$ST_FILE" || echo '{"ts":0,"state":"unknown","cur_down":0,"max_down":0,"up_cur":0,"up_supported":0,"errno":"","msg":"","province":"","sp":"","dial":"","userid":"","has_session":0,"has_refresh":0,"token_ttl":-1,"token_exp":0,"last_up":0,"boost_ok":0}'
}

# --------------------------- 新协议业务 -------------------------------------
# 查状态：设置 SPEED_OPEN / IS_SPEEDUP / CUR_DOWN(Kbps) / MAX_DOWN(Kbps) 等
#
# 接口选择（2026-12-05 以官方前端 bundle 为准复核）：
#   官方页面 index-*.js 里 `md=()=>Ze("v2/check_status")` 是状态机的主数据源，
#   「当前宽带已提速」分支由 `checkStatusData.is_speedup` 决定；v1 只在两个地方
#   出现：非会员试用分支的倒计时（checkStatusDataV1.start_time/end_time），以及
#   用户点「提速」后的轮询（pollCheckStatus 先查 v1 直到 is_speedup 为真）。
#   → 状态判定只用 v2 的 is_speedup，与官网一致，不混查 v1。
#   v1/check_status 的 ret=5（msg=用户已经主动关闭加速）是「主动关闭」标记，
#   本插件 stop 时下发 v1/close 也会把它置位，因此它反映的是历史操作而非实时
#   状态；拿它当权威会误判为「未提速」（1.3.7-5 曾据此错判，勿再引用）。
SPEED_OPEN=0; IS_SPEEDUP=0
_query_status() {
  local r ret tries=0
  # 查询本身对 token 依赖较弱（可按源 IP 反查），但 token 过期后服务端会退化成
  # ret=16，daemon 既判断不了状态也下发不了 open —— 所以查询前先保证 token 新鲜。
  _ensure_token "$RENEW_BEFORE" || _warn "凭证续期失败：${MSG}（改用现有 token 尝试查询）"
  while :; do
    r=$(_api_get "v2/check_status" "user_id=${KP_USERID}")
    _vraw "$r"
    ret=$(_jget ret "$r")
    if [ "$ret" = "16" ] && [ "$tries" = "0" ] && _renew; then
      tries=1; continue
    fi
    break
  done
  if [ "$ret" != "0" ]; then
    if [ -z "$ret" ]; then
      # curl 没拿到响应（断网 / DNS / 超时）：与「服务端明确报错」区分开
      ERRNO="net"; MSG="状态查询无响应（网络不通或接口超时），稍后自动重试"
    else
      ERRNO="${ret}"; MSG="check_status 失败（ret=${ret}）：$(_jget msg "$r")"
    fi
    _warn "$MSG"
    return 1
  fi
  # 命名对齐语义：IS_SPEEDUP 才是「是否已在提速」，SPEED_OPEN 是 v1 的开关字段
  # （v2 下恒 false，仅作参考；1.3.1 修正了此前两者互换导致的误读）
  IS_SPEEDUP=$(_jget is_speedup "$r")
  SPEED_OPEN=$(_jget speed_open "$r")
  # 注意：v2 不返回会话时段；官方页面也不展示已提速状态的时段，这里不再补查
  # v1/check_status（1.3.7-6 移除）——那次多出来的请求只会制造矛盾读数。
  local basic target basic_up target_up
  basic=$(printf '%s' "$r" | sed -n 's/.*"basic_rate_down":\([0-9]*\).*/\1/p' | head -1)
  target=$(printf '%s' "$r" | sed -n 's/.*"target_rate_down":\([0-9]*\).*/\1/p' | head -1)
  basic_up=$(printf '%s' "$r" | sed -n 's/.*"basic_rate_up":\([0-9]*\).*/\1/p' | head -1)
  target_up=$(printf '%s' "$r" | sed -n 's/.*"target_rate_up":\([0-9]*\).*/\1/p' | head -1)
  # 状态文件与旧版一致，用 Kbps
  CUR_DOWN=$(( ${basic:-0} * 1024 ))
  MAX_DOWN=$(( ${target:-0} * 1024 ))
  UP_CUR=$(( ${basic_up:-0} * 1024 ))
  UP_SUPPORTED=$([ "${target_up:-0}" -gt "${basic_up:-0}" ] 2>/dev/null && echo 1 || echo 0)
  # 线路信息（新协议：region/isp）
  PROVINCE=$(_jget region_name "$r"); [ -z "$PROVINCE" ] && PROVINCE=$(_jget region "$r")
  SP=$(_jget isp_name "$r"); [ -z "$SP" ] && SP=$(_jget isp "$r")
  ERRNO=""; MSG=""
  return 0
}

# 下发提速：ret=0 成功。错误码映射：16=登录失效
_do_open() {
  local body; body="{\"exp_ver\":\"\",\"user_id\":\"${KP_USERID}\"}"
  local r; r=$(_api_post "v1/open" "$body" "user_id=${KP_USERID}")
  _vraw "$r"
  local ret; ret=$(_jget ret "$r")
  if [ "$ret" = "0" ]; then
    ERRNO=""; MSG=""; return 0
  fi
  ERRNO="${ret}"
  case "$ret" in
    16) MSG="access_token 已失效，请重新从官方页面导出凭证（import-token）" ;;
    11) MSG="运营商试用时段限制（2:00-14:00），正式会员请检查 token 是否为登录态" ;;
    720) MSG="账号已在其它宽带网络提速（额度被云端会话占用）：请按 README「errno=720」处理——官网暂停加速并退出登录 → 等 1-2 小时 → 官网开启并测速确认接近提速后的理论值 → 再导出 token 导入" ;;
    *)  MSG="$(_jget msg "$r")" ;;
  esac
  return 1
}
_do_close() {
  local body; body="{\"user_id\":\"${KP_USERID}\"}"
  local r; r=$(_api_post "v1/close" "$body" "user_id=${KP_USERID}")
  _vraw "$r"
  local ret; ret=$(_jget ret "$r")
  if [ "$ret" = "0" ]; then ERRNO=""; MSG=""; return 0; fi
  ERRNO="${ret}"; MSG="$(_jget msg "$r")"; return 1
}
_do_bind() {
  local body; body="{\"user_id\":\"${KP_USERID}\"}"
  local r; r=$(_api_post "v1/bind" "$body" "user_id=${KP_USERID}")
  local ret; ret=$(_jget ret "$r")
  [ "$ret" = "0" ] && { ERRNO=""; MSG=""; return 0; }
  ERRNO="${ret}"; MSG="$(_jget msg "$r")"; return 1
}

# ------------------------------- 命令 ----------------------------------------
# 登录态彻底过期时，errno=16 对用户毫无信息量；页面 auth_expired / query_fail
# 分支直接展示状态文件的 msg，这里把它换成可操作的提示（否则只剩「登录失败」四个字）。
_cred_hint() {
  local ttl_now
  ttl_now=$(_token_ttl)
  case "$ttl_now" in
    ''|*[!0-9-]*) printf '%s' "${MSG}" ;;
    *) if [ "$ttl_now" -le 30 ]; then
         printf '%s' "登录态已过期（剩余 ${ttl_now}s），令牌无法自行续期：请在已登录的迅雷页面重新导出凭证后导入"
       else
         printf '%s' "${MSG}"
       fi ;;
  esac
}

# 查询失败写哪个状态：登录态失效与「网络 / 接口异常」必须分开。
# 以前一律写 no_upgrade，页面显示「不支持提速」，与真实原因不符——令牌过期、
# 断网都会让用户误以为线路不支持提速。旧协议 kpn.sh 仍用 no_upgrade。
_query_fail_state() {
  case "${ERRNO:-}" in
    16|token_expired|no_token) printf 'auth_expired' ;;
    *) printf 'query_fail' ;;
  esac
}

# 「已提速」的判定：服务端 is_speedup=true **且**本机确有下发记录（LAST_UP>0）。
# 断电/重启后 /var/run 被清空，status.json 里的 last_up 归零，而服务端可能仍报
# is_speedup=true（云端会话挂在旧 IP 上）。此时若照样写 running，界面会显示
# 「提速中」却没有任何实际下发，点「提速」也被跳过——2026-12-05 实测到的正是这种
# 「假提速」。所以缺少本机记录时只写 stale，交给用户点「立即提速」重新下发。
STALE_MSG="服务端报已提速，但本机没有提速记录（断电/重启后常见）。要恢复提速请点「立即提速」；要彻底关闭请点「强制停止」"
FORCE_STOP_MSG="已强制停止：守护不会自动提速，点「立即提速」可恢复"
_boost_confirmed() {
  [ "$IS_SPEEDUP" = "true" ] && [ "${LAST_UP:-0}" -gt 0 ]
}

do_status() {
  _load_cred
  if [ -f "$FORCE_DOWN_FILE" ]; then
    LAST_UP=0; BOOST_OK=0
    _state_write "disabled" "$FORCE_STOP_MSG"
    return 0
  fi
  [ -z "$KP_USERID" ] && { _warn "未导入凭证"; _state_write "no_cred" "未导入凭证"; return 1; }
  _ensure_token "$RENEW_BEFORE" || _warn "凭证续期失败：${MSG}（改用现有 token 查询）"
  _query_status || { _state_write "$(_query_fail_state)" "$(_cred_hint)"; return 1; }
  if _boost_confirmed; then
    _state_write "running" ""
    _log "提速中：下行 $((CUR_DOWN/1024))M → 上限 $((MAX_DOWN/1024))M"
  elif [ "$IS_SPEEDUP" = "true" ]; then
    # 服务端说已提速，但本机没有下发记录：不谎报「提速中」
    _state_write "stale" "$STALE_MSG"
    _log "服务端报已提速但本机无提速记录（last_up=0），不标记为提速中"
  else
    _state_write "down" "当前未提速"
    _log "未提速：下行 $((CUR_DOWN/1024))M → 上限 $((MAX_DOWN/1024))M"
  fi
  return 0
}
do_up() {
  _load_cred
  # 用户显式点「立即提速」= 解除强制停止，恢复守护自动维护
  rm -f "$FORCE_DOWN_FILE" 2>/dev/null
  _inherit_state
  [ -z "$KP_USERID" ] && _die "未导入凭证"
  if ! _ensure_token "$RENEW_BEFORE" && [ -z "$KP_TOKEN" ]; then
    _warn "缺少可用 access_token（且无 refresh_token 可续期）"
    _state_write "no_cred" "缺少 access_token，请 import-token"; return 1
  fi
  _query_status >/dev/null 2>&1
  # 只有「服务端已提速 + 本机有下发记录」才跳过；last_up=0（重启后）必须真下发一次，
  # 否则点「提速」什么也不做，界面也永远没有「最近提速」。
  if _boost_confirmed && [ "${BOOST_OK:-0}" = "1" ]; then
    _log "已在提速状态，跳过重复下发"
    _state_write "running" ""; return 0
  fi
  if ! _do_open; then
    _state_write "up_fail" "${MSG}"
    _log "下发失败：errno=${ERRNO} ${MSG}"
    return 1
  fi
  LAST_UP=$(date +%s); BOOST_OK=1
  _state_write "up" ""
  _log "提速已下发（新协议 v1/open）"
  return 0
}
do_down() {
  _load_cred
  [ -z "$KP_USERID" ] && { _warn "未导入凭证"; return 1; }
  LAST_UP=0; BOOST_OK=0; KPN_RESET_LAST_UP=1
  [ -z "$KP_TOKEN" ] && { _state_write "down" "已恢复带宽（无 token，未下发 close）"; return 0; }
  if _do_close; then
    _state_write "down" "已下发 v1/close 恢复带宽"
    _log "已下发 v1/close（恢复带宽）"
  else
    _state_write "up_fail" "关闭失败：${MSG}"
    return 1
  fi
  return 0
}
# 强制停止：不依赖界面当前状态（stale/running/up/up_fail 均可执行）。
# 1) 落 force_down 标记，阻止守护进程继续报「提速中」或自动重新下发；
# 2) 清零本机 last_up/boost_ok，不再把旧记录继承回状态文件；
# 3) 无条件下发一次 v1/close；失败也保持本地停止状态并明确报错。
do_force_down() {
  _load_cred
  [ -z "$KP_USERID" ] && { _warn "未导入凭证，无法强制停止"; return 1; }
  mkdir -p "$RUN_DIR"
  date +%s > "$FORCE_DOWN_FILE" 2>/dev/null
  LAST_UP=0; BOOST_OK=0; KPN_RESET_LAST_UP=1
  _ensure_token "$RENEW_BEFORE" || _warn "凭证续期失败：${MSG}（改用现有 token 尝试关闭）"
  if [ -z "${KP_TOKEN:-}" ]; then
    ERRNO="no_token"; MSG="缺少 access_token，无法下发 v1/close"
    _state_write "stop_fail" "强制停止：${MSG}（本机提速标记已清除，守护不再自动提速）"
    _warn "强制停止：${MSG}"
    return 1
  fi
  if _do_close; then
    _state_write "disabled" "已强制停止：已下发 v1/close 恢复带宽；守护不会自动提速，点「立即提速」可恢复"
    _log "已强制停止：v1/close 下发成功，本机提速标记已清除"
    return 0
  fi
  _state_write "stop_fail" "强制停止：v1/close 失败：${MSG}（本机提速标记已清除，守护不再自动提速）"
  _warn "强制停止失败：v1/close 未成功：${MSG}"
  return 1
}
do_renew() {
  # 1.3.2：优先 refresh_token；该客户端不发放 refresh_token，故主力是「自轮换」
  # （当前 token → 授权码 → 新 token），不再需要用户在浏览器重新导出。
  _load_cred
  local old_rf="${KPN_REFRESH_FORCE:-0}" old_rt="${KPN_ROTATE_FORCE:-0}"
  KPN_REFRESH_FORCE=1; KPN_ROTATE_FORCE=1
  if [ -n "${KP_REFRESH_TOKEN:-}" ] && _do_refresh; then
    KPN_REFRESH_FORCE="$old_rf"; KPN_ROTATE_FORCE="$old_rt"
    _log "凭证续期成功（refresh_token），剩余 $(_token_ttl)s"
    return 0
  fi
  if _do_rotate; then
    KPN_REFRESH_FORCE="$old_rf"; KPN_ROTATE_FORCE="$old_rt"
    _log "凭证续期成功（自轮换），剩余 $(_token_ttl)s"
    return 0
  fi
  KPN_REFRESH_FORCE="$old_rf"; KPN_ROTATE_FORCE="$old_rt"
  _warn "凭证续期失败：${MSG}"
  return 1
}
do_run_once() {
  _load_cred
  if [ -f "$FORCE_DOWN_FILE" ]; then
    # 强制停止期间：不查询、不下发、不写 running；恢复只能由用户点「立即提速」
    LAST_UP=0; BOOST_OK=0
    _state_write "disabled" "$FORCE_STOP_MSG"
    _log "处于强制停止状态，跳过本轮检查与提速"
    return 0
  fi
  _inherit_state
  [ -z "$KP_USERID" ] && { _state_write "no_cred" "未导入凭证"; return 1; }
  if ! _query_status; then
    _state_write "$(_query_fail_state)" "$(_cred_hint)"
    _log "状态查询失败：${MSG}"
    return 1
  fi
  if _boost_confirmed; then
    BOOST_OK=1
    _state_write "running" ""
    _log "已在提速状态，无需下发"
    return 0
  fi
  if [ "$IS_SPEEDUP" = "true" ]; then
    # 服务端说已提速、本机无记录：不自动重下发（可能再造一条占用额度的会话），
    # 也不谎报提速中，等用户手动点「立即提速」
    _state_write "stale" "$STALE_MSG"
    _log "服务端报已提速但本机无提速记录（last_up=0），等待手动下发"
    return 0
  fi
  do_up
}
# 分片等待（1.3.5）：把一次长等待拆成 30 秒一片，每片之后复查配置。
# 旧实现把 interval 在守护启动时读进内存、之后不再重读，用户在 LuCI 里改
# 「检查间隔」后必须等下一次重启才生效——表现就是「改成多少秒都还是 5 分钟」。
# 现在 interval / enabled 任一变化都会让本轮等待提前结束，下一轮立即使用新值；
# 即使保存动作没有触发服务重启（例如只保存不应用），配置也会在 30 秒内生效。
_WAIT_SLICE=30
_wait_tick() {
  local total="${1:-300}" left step cur
  case "$total" in ''|*[!0-9]*) total=300 ;; esac
  left=$total
  while [ "$left" -gt 0 ]; do
    step=$_WAIT_SLICE
    [ "$left" -lt "$step" ] && step=$left
    sleep "$step"
    left=$(( left - step ))
    cur=$(_interval)
    if [ "$cur" != "$total" ]; then
      _log "检查间隔已变更（${total}s → ${cur}s），立即应用新间隔"
      return 0
    fi
    _enabled || return 0
  done
  return 0
}

do_daemon() {
  _log "新协议守护启动（speedup.xunlei.com，间隔 $(_interval)s）"
  while :; do
    INTERVAL=$(_interval)
    if ! _enabled; then
      # 关闭状态：短周期轮询，便于在 LuCI 里一启用就立刻检查
      sleep "$_WAIT_SLICE"; continue
    fi
    do_run_once
    _wait_tick "$INTERVAL"
  done
}
do_import_token() {
  local json="${1:-}"
  [ -z "$json" ] && _die "用法：$0 import-token '<浏览器导出的 JSON>'"
  KP_TOKEN=$(printf '%s' "$json" | sed -n 's/.*"access_token"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -1)
  local rt uid
  rt=$(printf '%s' "$json" | sed -n 's/.*"refresh_token"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -1)
  uid=$(printf '%s' "$json" | sed -n 's/.*"user_id"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -1)
  [ -z "$KP_TOKEN" ] && _die "JSON 中未找到 access_token"
  [ -n "$uid" ] && KP_USERID="$uid"
  [ -z "$KP_USERID" ] && _die "JSON/配置中未找到 user_id"
  KP_REFRESH_TOKEN="$rt"
  _save_cred_fields
  rm -f "$FORCE_DOWN_FILE" 2>/dev/null
  _log "凭证已导入（user_id=${KP_USERID}, token 长度=${#KP_TOKEN}, 剩余 $(_token_ttl)s）"
  if [ -n "$rt" ]; then
    _log "refresh_token 已保存（长度=${#rt}）→ 续期走 refresh 通道"
  else
    _log "无 refresh_token（该客户端属公开客户端，本就不发放）→ 续期走自轮换，token 未过期前会自动滚下去"
  fi
}
do_token_set() {
  local tok="${1:-}"
  [ -z "$tok" ] && _die "用法：$0 token-set '<access_token>'"
  _load_cred
  KP_TOKEN="$tok"
  _save_cred_fields
  _log "access_token 已更新（长度=${#KP_TOKEN}）"
}
# 只做自轮换（不碰 refresh_token），用于排障定位是哪条路径生效
do_rotate_cmd() {
  local old="${KPN_ROTATE_FORCE:-0}"
  KPN_ROTATE_FORCE=1
  if _do_rotate; then
    KPN_ROTATE_FORCE="$old"
    _log "自轮换成功，access_token 剩余 $(_token_ttl)s"
    return 0
  fi
  KPN_ROTATE_FORCE="$old"
  _warn "自轮换失败：${MSG}"
  return 1
}

# ------------------------------- 入口 ----------------------------------------
# 库模式：KPN2_LIB=1 时只加载函数、不执行入口（供单元测试 source）
[ "${KPN2_LIB:-0}" = "1" ] && return 0 2>/dev/null || true

cmd="${1:-status}"
case "$cmd" in
  status|up|down|force-down|renew|run-once|daemon|state) "do_$(echo "$cmd" | tr '-' '_')" ;;
  refresh)       do_renew ;;   # 别名：与 renew 同一动作（静默续期）
  rotate)        _load_cred; do_rotate_cmd ;;   # 只做自轮换（排障用）
  import-token)  do_import_token "${2:-}" ;;
  token-set)     do_token_set "${2:-}" ;;
  *)
    echo "用法: $0 {status|up|down|force-down|renew|refresh|rotate|run-once|daemon|state}"
    echo "      $0 import-token '<浏览器导出的 JSON>'"
    echo "      $0 token-set '<access_token>'"
    exit 1 ;;
esac
