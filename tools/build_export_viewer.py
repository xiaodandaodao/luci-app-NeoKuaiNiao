#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 docs/export-token-console.js 包成 htdocs 里的独立 HTML 阅读页。

为什么要多这一层：
    浏览器直接打开裸 .js 文件时，uhttpd 只回 `Content-Type: text/javascript`（没有
    charset），而文件是 UTF-8 无 BOM。中文浏览器/系统会把未声明编码的文本按 GBK 或
    windows-1252 猜，页面上注释和提示就全是乱码。HTML 页带 <meta charset="utf-8">，
    且脚本正文嵌在页面里（不依赖再 fetch），体积小、离线可用，还能一键复制。

唯一源仍然是 docs/export-token-console.js；改完脚本后运行本工具重新生成：
    python3 tools/build_export_viewer.py
tests/test_export_token_console.js 会校验生成物与源文件一致。
"""

import html
import os

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.dirname(HERE)
SRC = os.path.join(REPO_DIR, "docs", "export-token-console.js")
DST = os.path.join(REPO_DIR, "luci-app-neokuainiao", "htdocs", "luci-static",
                   "resources", "view", "neokuainiao", "export-token-console.html")

TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>迅雷快鸟 · 凭证导出脚本</title>
<style>
  :root {{ color-scheme: light dark; }}
  body {{ margin: 0 auto; max-width: 960px; padding: 16px 18px 40px;
          font: 14px/1.6 -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; }}
  h1 {{ font-size: 18px; margin: 4px 0 10px; }}
  ol {{ margin: 0 0 12px; padding-left: 22px; }}
  li {{ margin: 2px 0; }}
  .bar {{ display: flex; align-items: center; gap: 10px; margin: 10px 0 8px; flex-wrap: wrap; }}
  button {{ font: inherit; padding: 6px 14px; border-radius: 6px; cursor: pointer;
            border: 1px solid #1976d2; background: #1976d2; color: #fff; }}
  button:active {{ opacity: .8; }}
  #msg {{ color: #2e7d32; }}
  #msg.warn {{ color: #c62828; }}
  textarea {{ width: 100%; box-sizing: border-box; min-height: 52vh; padding: 10px;
              font: 12px/1.5 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
              white-space: pre; overflow: auto; resize: vertical;
              border: 1px solid #b0bec5; border-radius: 6px; background: #fafafa; color: #212121; }}
  .hint {{ color: #607d8b; font-size: 12.5px; }}
</style>
</head>
<body>
<h1>迅雷快鸟 · 凭证导出脚本</h1>
<ol>
  <li>确认 <code>https://vip.xunlei.com/pages/2023/broadband-speed/m/</code> 那个标签页已登录、并且还开着；</li>
  <li>点下方「复制脚本」（或点一下代码框，按 Ctrl/Cmd+A 全选后再按 Ctrl/Cmd+C 复制）；</li>
  <li>切回<b>迅雷快鸟标签页</b>，按 <b>F12</b>（macOS：Cmd+Option+I）打开开发者工具并切到 <b>Console</b>。不要在本页或 LuCI 页按 F12：脚本只读取迅雷快鸟页面里的登录态；</li>
  <li>首次粘贴会被浏览器拦截，先在 Console 里原样输入 <code>allow pasting</code> 回车，再 Ctrl/Cmd+V 粘贴脚本并回车；</li>
  <li>控制台打印一行 <code>{{"access_token":"..."}}</code> 并自动复制到剪贴板 → 回到 LuCI 页面，粘贴到「导入提速凭证」下方的输入框，点「保存」。若打印 <code>✗ 未找到 access_token</code>，说明不是在已登录的迅雷快鸟页面里运行的，回到第 3 步重做。</li>
</ol>
<div class="bar">
  <button id="copy" type="button">复制脚本</button>
  <span id="msg"></span>
</div>
<textarea id="code" readonly spellcheck="false" autocomplete="off" autocapitalize="off">{script}</textarea>
<p class="hint">脚本只在你自己的浏览器里读取迅雷快鸟页面的登录凭证，不会上传任何数据；输出的令牌等同登录授权（约 2 小时有效），请勿外传。</p>
<script>
(function () {{
  var ta = document.getElementById('code');
  var msg = document.getElementById('msg');
  function say(t, warn) {{ msg.textContent = t; msg.className = warn ? 'warn' : ''; }}
  document.getElementById('copy').addEventListener('click', function () {{
    ta.focus();
    ta.select();
    var ok = false;
    try {{ ok = document.execCommand('copy'); }} catch (e) {{}}
    if (ok) {{ say('已复制，去迅雷快鸟页面的 Console 粘贴回车'); return; }}
    if (navigator.clipboard && navigator.clipboard.writeText) {{
      navigator.clipboard.writeText(ta.value).then(function () {{
        say('已复制，去迅雷快鸟页面的 Console 粘贴回车');
      }}, function () {{
        say('浏览器不允许自动复制，代码框已全选，请按 Ctrl/Cmd+C');
      }});
      return;
    }}
    say('浏览器不允许自动复制，代码框已全选，请按 Ctrl/Cmd+C', true);
  }});
  ta.addEventListener('click', function () {{
    if (document.activeElement !== ta) ta.focus();
  }});
}})();
</script>
</body>
</html>
"""


def render(js_text):
    # textarea 里只需转义 & < >；保留原文换行与缩进
    body = html.escape(js_text.replace("\r\n", "\n"), quote=False)
    return TEMPLATE.format(script=body)


def main():
    with open(SRC, "r", encoding="utf-8") as f:
        js_text = f.read()
    out = render(js_text)
    os.makedirs(os.path.dirname(DST), exist_ok=True)
    with open(DST, "w", encoding="utf-8", newline="\n") as f:
        f.write(out)
    print("generated %s (%d bytes)" % (os.path.relpath(DST, REPO_DIR), len(out.encode("utf-8"))))


if __name__ == "__main__":
    main()