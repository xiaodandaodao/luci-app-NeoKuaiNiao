/*
 * 在自己电脑的 Chrome 上导出迅雷快鸟新协议 OAuth token
 *
 * 用法：
 *   1. Chrome 打开  https://vip.xunlei.com/pages/2023/broadband-speed/m/
 *   2. 点页面上的「登录」，用账号 10******75 完成登录（含图形验证码）
 *   3. 登录成功后，按 F12 打开开发者工具 → Console（控制台）
 *   4. 把本文件全部内容粘贴进控制台，回车
 *   5. 控制台会打印一段 JSON，把它整段复制发回给我
 *
 * 说明：token 等同账号密码，只在你本机浏览器的控制台里读取，不上传任何第三方。
 *       发给我后我只会写入路由器的 /etc/neokuainiao/cred.env，不落盘到项目文件。
 */
(function () {
  var found = {};

  function scan(store, label) {
    try {
      for (var i = 0; i < store.length; i++) {
        var k = store.key(i);
        var v = store.getItem(k);
        if (!v) continue;
        // 匹配 token/凭证相关键，或值里含 access_token / refresh_token
        if (/token|credential|sso|xbase|xluser|user|auth|session/i.test(k) ||
            /access_token|refresh_token|"user_id"|"userID"/i.test(v)) {
          found[label + ":" + k] = v;
        }
      }
    } catch (e) {}
  }

  scan(localStorage, "LS");
  scan(sessionStorage, "SS");

  // cookie 里也找一遍
  try {
    document.cookie.split(";").forEach(function (c) {
      var p = c.trim().split("=");
      if (/token|auth|sso|user|session/i.test(p[0])) found["COOKIE:" + p[0]] = p.slice(1).join("=");
    });
  } catch (e) {}

  // 从所有值里再提取一遍嵌套的 access_token / refresh_token，确保不漏
  var tokens = {};
  Object.keys(found).forEach(function (k) {
    var v = found[k];
    try {
      var o = JSON.parse(v);
      var stack = [o];
      while (stack.length) {
        var cur = stack.pop();
        if (!cur || typeof cur !== "object") continue;
        Object.keys(cur).forEach(function (kk) {
          if (/^(access_token|refresh_token|user_id|userID|id_token|expires_in|token_type)$/i.test(kk)) {
            tokens[kk] = cur[kk];
          }
          if (typeof cur[kk] === "object") stack.push(cur[kk]);
        });
      }
    } catch (e) {}
  });

  var result = { _note: "复制下面全部 JSON 发回给我", raw: found, tokens: tokens };
  var text = JSON.stringify(result, null, 2);
  console.log(text);
  // 尝试自动复制到剪贴板（失败也无妨，手动复制控制台输出即可）
  try {
    var ta = document.createElement("textarea");
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    document.body.removeChild(ta);
    console.log("%c[已尝试自动复制到剪贴板]", "color:green");
  } catch (e) {}
  return text;
})();
