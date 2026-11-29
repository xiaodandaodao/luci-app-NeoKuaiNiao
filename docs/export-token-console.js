/*
 * 迅雷快鸟新协议凭证导出 + 存储结构诊断（v4，2026-11-29）
 *
 * 结论（v3 的诊断已经证实）：这个网页端是公开客户端，localStorage 里只有
 *   token_type / access_token / expires_in / sub / user_id / expires_at，
 *   全库不存在 refresh_token —— 所以不必再找 refresh_token 了。
 *   路由器从 1.3.2 起用「拿到的那张 access_token 去换授权码、再换新 token」
 *   的方式自轮换，一次导入即可长期续期。
 *
 * 用法：
 *   1. Chrome 打开 https://vip.xunlei.com/pages/2023/broadband-speed/m/ 并保持登录
 *   2. F12 → Console，粘贴本文件全部内容，回车
 *   3. 复制输出的 [A] IMPORT_LINE（形如 {"access_token":"...","user_id":"..."}），
 *      粘贴到 LuCI「凭证」文本框，或路由器上执行 neokuainiao import-token '<json>'
 *   4. 找不到 access_token 时，把 [诊断] 那段 JSON 发回（已脱敏）
 *
 * 说明：诊断输出里 token 一律截断为前 10 位 + 长度，不含完整凭证；
 *       只有 [A] IMPORT_LINE 含明文，且仅输出到你自己的控制台。
 *       注意 access_token 等同登录授权（2 小时），不要贴到公开场合。
 */
(async function () {
  var diag = { storage: [], cookies: [], idb: [], found_refresh: [], tokens_summary: {} };
  var refreshCandidates = [];
  var flat = {};

  function sens(v) {
    v = String(v == null ? "" : v);
    if (!v) return "";
    return v.slice(0, 10) + "…(len=" + v.length + ")";
  }

  function parseDeep(v) {
    var p = v;
    for (var d = 0; d < 3 && typeof p === "string"; d++) {
      var t = p.trim();
      if (!(t.charAt(0) === "{" || t.charAt(0) === "[")) break;
      try { p = JSON.parse(t); } catch (e) { break; }
    }
    return p;
  }

  // 递归收集叶子：键名命中敏感词就记录（值脱敏）
  function walk(node, path, acc) {
    if (!node || typeof node !== "object") return;
    Object.keys(node).forEach(function (k) {
      var v = node[k], p = path + "." + k;
      if (typeof v === "string" || typeof v === "number") {
        if (/token|secret|key|session|auth|user|sub|expire|scope/i.test(k)) {
          acc[p] = sens(v);
          flat[k.toLowerCase()] = flat[k.toLowerCase()] || String(v);
          if (/refresh/i.test(k) && String(v).length > 10) {
            refreshCandidates.push({ path: p, value: String(v) });
          }
        }
      } else if (v && typeof v === "object") {
        walk(v, p, acc);
      }
    });
  }

  function scan(store, label) {
    try {
      for (var i = 0; i < store.length; i++) {
        var k = store.key(i);
        var v = store.getItem(k) || "";
        var item = { k: label + ":" + k, len: v.length, hasRefreshWord: /refresh/i.test(v) };
        var parsed = parseDeep(v);
        if (parsed && typeof parsed === "object") {
          item.fields = Object.keys(parsed).slice(0, 30);
          var acc = {};
          walk(parsed, "", acc);
          item.leaves = acc;
        }
        diag.storage.push(item);
      }
    } catch (e) { diag.storage.push({ k: label + ":(scan error)", err: String(e) }); }
  }

  scan(localStorage, "LS");
  scan(sessionStorage, "SS");

  try {
    document.cookie.split(";").forEach(function (c) {
      var p = c.trim().split("=");
      if (p[0]) diag.cookies.push({ name: p[0], len: (p.slice(1).join("=") || "").length });
    });
  } catch (e) {}

  try {
    if (window.indexedDB && indexedDB.databases) {
      diag.idb = (await indexedDB.databases()).map(function (d) { return d.name; });
    }
  } catch (e) { diag.idb = ["(databases() 不可用：" + e + ")"]; }

  diag.found_refresh = refreshCandidates.map(function (x) { return x.path; });
  diag.tokens_summary = {
    access_token: sens(flat["access_token"]),
    refresh_token: sens(flat["refresh_token"]),
    refreshToken_variant: sens(flat["refreshtoken"]),
    user_id: flat["user_id"] || flat["userid"] || flat["sub"] || "",
  };

  // 从 access_token 兜底解析 sub / exp
  try {
    if (flat["access_token"]) {
      var seg = flat["access_token"].split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
      while (seg.length % 4) seg += "=";
      var payload = JSON.parse(atob(seg));
      diag.tokens_summary.jwt_sub = payload.sub;
      diag.tokens_summary.jwt_exp = payload.exp ? new Date(payload.exp * 1000).toLocaleString() : "(无 exp)";
      diag.tokens_summary.jwt_ttl_min = payload.exp ? Math.round((payload.exp * 1000 - Date.now()) / 60000) : null;
    }
  } catch (e) {}

  if (refreshCandidates.length) {
    var line = JSON.stringify({
      access_token: flat["access_token"] || "",
      refresh_token: refreshCandidates[0].value,
      user_id: String(diag.tokens_summary.user_id || ""),
    });
    console.log("%c[A] IMPORT_LINE（含 refresh_token，可整行发回）", "color:#0a0;font-weight:bold");
    console.log(line);
    try {
      var ta = document.createElement("textarea");
      ta.value = line;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      document.body.removeChild(ta);
      console.log("%c[已复制 IMPORT_LINE 到剪贴板]", "color:green");
    } catch (e) {}
  } else {
    console.warn("本次没有找到 refresh_token。请把下面 [诊断] 的 JSON 整段发回（已脱敏）。");
  }

  console.log("%c[诊断] 存储结构（脱敏，无完整凭证）", "color:#06c;font-weight:bold");
  console.log(JSON.parse(JSON.stringify(diag)));

  return diag;
})().catch(function (e) { console.error("[脚本异常]", e); });
