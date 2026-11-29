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
#   /etc/neokuainiao/cred.env 增加：
#     KP_TOKEN='<access_token>'     # 从官方页面登录态导出，2 小时有效
#     KP_USERID='<user_id>'         # 与旧协议 userid 相同
#   token 不落盘到项目文件、不进配置备份（cred.env 权限 600）。
#
# 子命令（与 kpn.sh 完全一致，LuCI / init.d 零改动）
#   status | up | down | renew | run-once | daemon | state
#   import-token <json>   从浏览器导出的凭证 JSON 中提取 token/user_id 写入
#   token-set <token>     直接设置 access_token
# =============================================================================

set -u

CONF=neokuainiao
CRED_DIR="${KPN_CRED_DIR:-/etc/neokuainiao}"
CRED="$CRED_DIR/cred.env"
RUN_DIR="${KPN_RUN_DIR:-/var/run/neokuainiao}"
ST_FILE="$RUN_DIR/status.json"
LOG_TAG=neokuainiao

# 新协议常量
API_BASE="https://speedup.xunlei.com"
DEVICE_ID="${KP_DEVICE_ID:-0011223344556677}"
UA="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/120 Safari/537.36"
ORIGIN="https://vip.xunlei.com"
REFERER="https://vip.xunlei.com/pages/2023/broadband-speed/m/"

KP_USERID="${KP_USERID:-}"
KP_TOKEN="${KP_TOKEN:-}"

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
}
_save_cred_fields() {
  # 仅重写凭证文件里我们管理的字段，保留旧协议字段供回退
  mkdir -p "$CRED_DIR"; umask 077
  local tmp="$CRED.tmp.$$"
  if [ -f "$CRED" ]; then
    grep -v -E '^(KP_TOKEN|KP_USERID|OAUTH_TOKEN|TOKEN|USERID)=' "$CRED" > "$tmp" 2>/dev/null || true
  fi
  printf "KP_TOKEN='%s'\nKP_USERID='%s'\n" "$KP_TOKEN" "$KP_USERID" >> "$tmp"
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
_api_post() {
  local ep="$1" body="$2" params="${3:-}" url
  url="$API_BASE/$ep"
  [ -n "$params" ] && url="$url?$params"
  # token 缺失直接失败（下发/关闭必须带 token）
  [ -z "$KP_TOKEN" ] && { ERRNO="no_token"; MSG="缺少 access_token，请先导入登录凭证"; return 1; }
  # shellcheck disable=SC2086
  curl -s --max-time 20 -X POST -A "$UA" \
    -H "Content-Type: application/json" -H "Platform: web" \
    -H "Origin: $ORIGIN" -H "Referer: $REFERER" \
    -H "x-device-id: $DEVICE_ID" -H "Channel: " \
    -H "Authorization: Bearer $KP_TOKEN" \
    --data "$body" "$url" 2>/dev/null
}

# ------------------------------- 状态文件 ------------------------------------
_inherit_last_up() {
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
  local state="$1" msg="${2:-}"
  _inherit_last_up
  msg=$(printf '%s' "$msg" | tr -d '"\\' | tr '\n' ' ')
  mkdir -p "$RUN_DIR"
  cat > "$ST_FILE.$$" <<EOF
{"ts":$(date +%s),"state":"${state}","cur_down":${CUR_DOWN:-0},"max_down":${MAX_DOWN:-0},"up_cur":${UP_CUR:-0},"up_supported":${UP_SUPPORTED:-0},"errno":"${ERRNO}","msg":"${msg}","province":"${PROVINCE}","sp":"${SP}","dial":"","userid":"${KP_USERID:-}","has_session":"$([ -n "${KP_TOKEN:-}" ] && echo 1 || echo 0)","last_up":${LAST_UP:-0},"boost_ok":${BOOST_OK:-0}}
EOF
  mv "$ST_FILE.$$" "$ST_FILE" 2>/dev/null
  chmod 644 "$ST_FILE" 2>/dev/null
}
do_state() {
  _load_cred
  [ -f "$ST_FILE" ] && cat "$ST_FILE" || echo '{"ts":0,"state":"unknown","cur_down":0,"max_down":0,"up_cur":0,"up_supported":0,"errno":"","msg":"","province":"","sp":"","dial":"","userid":"","has_session":0,"last_up":0,"boost_ok":0}'
}

# --------------------------- 新协议业务 -------------------------------------
# 查状态：设置 SPEED_OPEN / IS_SPEEDUP / CUR_DOWN(Kbps) / MAX_DOWN(Kbps) 等
#
# 接口选择（2026-11-29 实测）：
#   v1/check_status 在「用户主动关闭加速」时返回 ret=5（msg=用户已经主动关闭加速），
#     但 data 里字段仍完整（speed_open=false / is_speedup=false / 带宽档位）——
#     这恰恰是需要下发提速的状态，不能当失败跳过；
#   v2/check_status 同一状态下 ret=0 且字段完整，更适合做状态查询。
#   提速状态以 is_speedup 为准（两个接口都准确）：true=已提速，false=未提速。
#   speed_open 在 v2 下恒为 false、不可用于判断；v1 下准确但关闭时 ret=5。
SPEED_OPEN=0; IS_SPEEDUP=0; START_TIME=""; END_TIME=""
_query_status() {
  local r
  r=$(_api_get "v2/check_status" "user_id=${KP_USERID}")
  _vraw "$r"
  local ret; ret=$(_jget ret "$r")
  if [ "$ret" != "0" ]; then
    ERRNO="${ret}"; MSG="check_status 失败：$(_jget msg "$r")"
    _warn "$MSG"
    return 1
  fi
  SPEED_OPEN=$(_jget is_speedup "$r")
  IS_SPEEDUP=$(_jget speed_open "$r")
  # v2 无 start_time/end_time：已提速时补查 v1 取会话时段（仅用于日志展示）
  if [ "$SPEED_OPEN" = "true" ]; then
    local r1; r1=$(_api_get "v1/check_status" "user_id=${KP_USERID}")
    START_TIME=$(_jget start_time "$r1")
    END_TIME=$(_jget end_time "$r1")
  fi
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
do_status() {
  _load_cred
  [ -z "$KP_USERID" ] && { _warn "未导入凭证"; _state_write "no_cred" "未导入凭证"; return 1; }
  _query_status || { _state_write "no_upgrade" "${MSG}"; return 1; }
  if [ "$SPEED_OPEN" = "true" ]; then
    _state_write "running" ""
    _log "提速中：下行 $((CUR_DOWN/1024))M → 上限 $((MAX_DOWN/1024))M  会话 ${START_TIME} ~ ${END_TIME}"
  else
    _state_write "down" "当前未提速"
    _log "未提速：下行 $((CUR_DOWN/1024))M → 上限 $((MAX_DOWN/1024))M"
  fi
  return 0
}
do_up() {
  _load_cred; _inherit_state
  [ -z "$KP_USERID" ] && _die "未导入凭证"
  [ -z "$KP_TOKEN" ] && { _warn "缺少 access_token"; _state_write "no_cred" "缺少 access_token，请 import-token"; return 1; }
  _query_status >/dev/null 2>&1
  if [ "$SPEED_OPEN" = "true" ] && [ "${BOOST_OK:-0}" = "1" ]; then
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
do_renew() {
  # 新协议无 loginKey 续期：token 由用户在页面重新导出。
  # 这里查一次状态，若 token 失效给出明确提示。
  _load_cred
  [ -z "$KP_TOKEN" ] && { _warn "新协议 token 需从官方页面重新导出（import-token）"; return 1; }
  _query_status && { _log "凭证有效（token 未过期）"; return 0; }
  _warn "凭证检查失败：${MSG}"
  return 1
}
do_run_once() {
  _load_cred; _inherit_state
  [ -z "$KP_USERID" ] && { _state_write "no_cred" "未导入凭证"; return 1; }
  if ! _query_status; then
    _state_write "no_upgrade" "${MSG}"
    _log "状态查询失败：${MSG}"
    return 1
  fi
  if [ "$SPEED_OPEN" = "true" ]; then
    BOOST_OK=1
    _state_write "running" ""
    _log "已在提速状态（会话 ${START_TIME} ~ ${END_TIME}），无需下发"
    return 0
  fi
  do_up
}
do_daemon() {
  INTERVAL=$(_interval)
  _log "新协议守护启动（speedup.xunlei.com，间隔 ${INTERVAL}s）"
  while :; do
    if ! _enabled; then
      sleep "$INTERVAL"; continue
    fi
    do_run_once
    sleep "$INTERVAL"
  done
}
do_import_token() {
  local json="${1:-}"
  [ -z "$json" ] && _die "用法：$0 import-token '<浏览器导出的 JSON>'"
  KP_TOKEN=$(printf '%s' "$json" | sed -n 's/.*"access_token"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -1)
  local uid; uid=$(printf '%s' "$json" | sed -n 's/.*"user_id"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -1)
  [ -z "$KP_TOKEN" ] && _die "JSON 中未找到 access_token"
  [ -n "$uid" ] && KP_USERID="$uid"
  [ -z "$KP_USERID" ] && _die "JSON/配置中未找到 user_id"
  _save_cred_fields
  _log "凭证已导入（user_id=${KP_USERID}, token 长度=${#KP_TOKEN}）"
}
do_token_set() {
  local tok="${1:-}"
  [ -z "$tok" ] && _die "用法：$0 token-set '<access_token>'"
  _load_cred
  KP_TOKEN="$tok"
  _save_cred_fields
  _log "access_token 已更新（长度=${#KP_TOKEN}）"
}
# 兼容 init.d 调用：新协议无临时登录会话，此命令为空操作
do_login_cancel() { return 0; }

# ------------------------------- 入口 ----------------------------------------
# 库模式：KPN2_LIB=1 时只加载函数、不执行入口（供单元测试 source）
[ "${KPN2_LIB:-0}" = "1" ] && return 0 2>/dev/null || true

cmd="${1:-status}"
case "$cmd" in
  status|up|down|renew|run-once|daemon|state|login-cancel) "do_$(echo "$cmd" | tr '-' '_')" ;;
  import-token)  do_import_token "${2:-}" ;;
  token-set)     do_token_set "${2:-}" ;;
  *)
    echo "用法: $0 {status|up|down|renew|run-once|daemon|state}"
    echo "      $0 import-token '<浏览器导出的 JSON>'"
    echo "      $0 token-set '<access_token>'"
    exit 1 ;;
esac
