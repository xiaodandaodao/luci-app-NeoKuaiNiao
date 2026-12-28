/*
 * 迅雷快鸟新协议凭证导出（v6，2026-11-30）
 *
 * 设计目标：控制台里的「正式输出」只有一样东西 —— 可直接粘贴的凭证 JSON。
 *   - 成功：打印一行 {"access_token":"...","user_id":"..."} 并自动复制到剪贴板
 *   - 失败：才打印诊断（脱敏），且明确标注「不要粘贴到插件」
 *
 * 用法：
 *   1. Chrome / Edge 打开 https://vip.xunlei.com/pages/2023/broadband-speed/m/ 并登录，保持该标签页打开
 *   2. 在 LuCI 插件页点「导出脚本」→ 本页「复制脚本」
 *   3. 切回迅雷快鸟标签页，F12（macOS：Cmd+Option+I）→ Console；首次粘贴先原样输入
 *      allow pasting 回车，再粘贴本脚本全部内容并回车
 *      脚本只读取该页面的登录态，在插件页或导出脚本页运行会报「未找到 access_token」
 *   4. 已自动进剪贴板，直接粘到 LuCI「导入提速凭证」下方的输入框（粘贴内容必须以 { 开头）
 *      若提示剪贴板不可用，手动选中控制台里那行以 {"access_token": 开头的 JSON
 *
 * 说明：
 *   - 公开客户端不发 refresh_token，插件侧 import-token 允许为空，走自轮换续期
 *   - access_token 等同登录授权（约 2 小时），只输出到你自己的控制台，勿外传
 */
(function () {
  'use strict';

  var MIN_LEN = 50;      // 真实 JWT 通常 700+ 字符，10 位的脱敏串会被这道门槛挡掉
  var cands = [];

  function jwtPayload(tok) {
    try {
      var seg = String(tok).split('.')[1];
      if (!seg) return null;
      seg = seg.replace(/-/g, '+').replace(/_/g, '/');
      while (seg.length % 4) seg += '=';
      return JSON.parse(atob(seg));
    } catch (e) { return null; }
  }

  function addCand(tok, uid) {
    tok = String(tok || '');
    if (tok.length < MIN_LEN) return;
    if (tok.indexOf('.') < 0) return;
    for (var i = 0; i < cands.length; i++) if (cands[i].token === tok) return;
    var p = jwtPayload(tok);
    cands.push({
      token: tok,
      uid: String(uid || (p && p.sub) || ''),
      exp: (p && p.exp) ? p.exp * 1000 : 0
    });
  }

  // 从任意字符串里找凭证：既支持「整段 JSON 字符串」，也支持「值本身就是 JWT」
  function scanValue(v, depth) {
    if (typeof v !== 'string' || !v || depth > 4) return;
    if (v.indexOf('access_token') >= 0) {
      var m = v.match(/"access_token"\s*:\s*"([A-Za-z0-9_\-\.]+)"/);
      if (m) {
        var u = v.match(/"user_?id"\s*:\s*"?(\d{4,})"?/i);
        addCand(m[1], u ? u[1] : '');
      }
      try { walk(JSON.parse(v), depth + 1); } catch (e) {}
    }
    if (/^eyJ[\w-]{8,}\.[\w-]{8,}\./.test(v)) addCand(v);
  }

  function walk(node, depth) {
    if (!node || typeof node !== 'object' || depth > 4) return;
    if (typeof node.access_token === 'string') {
      addCand(node.access_token, node.user_id || node.userid || node.sub);
    }
    for (var k in node) {
      var v = node[k];
      if (v && typeof v === 'object') walk(v, depth + 1);
      else scanValue(v, depth);
    }
  }

  function scanStore(store) {
    var n = 0;
    try {
      for (var i = 0; i < store.length; i++) {
        scanValue(store.getItem(store.key(i)), 0);
        n++;
      }
    } catch (e) {}
    return n;
  }

  var scanned = scanStore(window.localStorage) + scanStore(window.sessionStorage);

  // 多条时取有效期最晚的；优先未过期的那条
  cands.sort(function (a, b) { return (b.exp || 0) - (a.exp || 0); });
  var now = Date.now();
  var best = cands[0];
  for (var i = 0; i < cands.length; i++) {
    if (!cands[i].exp || cands[i].exp > now) { best = cands[i]; break; }
  }

  function copyLine(line) {
    if (typeof copy === 'function') { try { copy(line); return 'devtools'; } catch (e) {} }
    try {
      var ta = document.createElement('textarea');
      ta.value = line;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.focus();
      ta.select();
      var ok = document.execCommand('copy');
      document.body.removeChild(ta);
      if (ok) return 'execCommand';
    } catch (e) {}
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(line);
        return 'clipboard';
      }
    } catch (e) {}
    return '';
  }

  if (!best) {
    console.error('✗ 未找到 access_token：请确认已登录该页面，再重新运行本脚本。');
    console.log('%c以下为排障信息，不要粘贴到插件。', 'color:#c00;font-weight:bold');
    var keys = [];
    try { for (var j = 0; j < localStorage.length; j++) keys.push(localStorage.key(j)); } catch (e) {}
    console.log(JSON.stringify({ scanned_keys: scanned, candidates: cands.length, keys: keys }, null, 2));
    return;
  }

  var line = JSON.stringify({ access_token: best.token, user_id: best.uid });
  window.__kpnImportLine = line;   // 需要重新取用：console.log(__kpnImportLine)

  var how = copyLine(line);
  var ttl = best.exp ? Math.round((best.exp - now) / 60000) : null;
  var expired = ttl !== null && ttl <= 0;

  console.log('%c✓ 凭证已生成' + (how ? '并复制到剪贴板' : '（剪贴板不可用，请手动复制下一行）') +
              ' → 直接粘到 LuCI「凭证」框', 'color:#0a0;font-weight:bold;font-size:13px');
  console.log(line);
  console.log('%c长度 ' + line.length + ' 字符｜user_id ' + (best.uid || '未知') +
              (ttl !== null ? '｜剩余 ' + ttl + ' 分钟' : '') +
              (expired ? '（已过期，请重新登录该页面后再导出）' : ''), 'color:#666');
})();
