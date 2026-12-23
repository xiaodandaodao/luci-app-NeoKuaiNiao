#!/usr/bin/env node
/* overview.js 线路代码转中文的回归测试（1.3.4）。
 * 服务端 check_status 的 region/isp 返回的是代码（js / ctjs），不是中文；
 * 页面要显示「线路 江苏 · 电信」。这里用 vm 把视图文件跑一遍，只测纯函数。
 * 用法：node tests/test_ui_line_map.js
 */
'use strict';

const fs = require('fs');
const path = require('path');
const vm = require('vm');

const SRC = path.join(__dirname, '..', 'luci-app-neokuainiao', 'htdocs', 'luci-static', 'resources', 'view',
	'neokuainiao', 'overview.js');

let src = fs.readFileSync(SRC, 'utf8').replace(/^'require [^']*';\n/gm, '');
// LuCI 会把模块包在函数里执行（文件末尾是 return view.extend(...)），这里照样包一层；
// 导出要插在 return 之前，否则那行永远执行不到。
src = '(function () {\n' + src +
	'\n;globalThis.lineText = lineText;\n})();';
src = src.replace('return view.extend({', 'globalThis.lineText = lineText;\n\treturn view.extend({');
// 只取到 view.extend 之前的部分也够，但整段跑更贴近真实；给最小桩
const sandbox = {
	view: { extend: (o) => o },
	form: { Map: function () {}, NamedSection: {}, Flag: 'f', Value: 'v' },
	fs: {}, uci: { get: () => null, load: () => Promise.resolve() },
	ui: {}, poll: { add: () => {}, start: () => {} },
	E: () => ({}), _: (s) => String(s), Promise, console
};
vm.createContext(sandbox);
vm.runInContext(src, sandbox, { filename: 'overview.js' });

const cases = [
	['js', 'ctjs', '线路 江苏 · 电信'],
	['gd', 'ctgd', '线路 广东 · 电信'],
	['zj', 'cu', '线路 浙江 · 联通'],
	['sc', 'cm', '线路 四川 · 移动'],
	['js', 'cbn', '线路 江苏 · 广电'],
	['xx', '', '线路 XX'],
	['', '', '']
];

let pass = 0;
const fail = [];
for (const [prov, isp, want] of cases) {
	const got = sandbox.lineText({ province: prov, sp: isp });
	const text = got ? '线路 ' + got : '';
	if (text === want) { pass++; console.log(`  ok   ${prov || '(空)'}/${isp || '(空)'} -> ${text || '(不显示)'}`); }
	else { fail.push(`${prov}/${isp}`); console.log(`  FAIL ${prov}/${isp}  want="${want}" got="${text}"`); }
}

// 未传字段时不能崩、也不能显示 undefined
const guard = sandbox.lineText({});
if (guard === '') { pass++; console.log('  ok   字段缺失时返回空串'); }
else { fail.push('missing-fields'); console.log(`  FAIL 字段缺失返回 "${guard}"`); }

if (fail.length) {
	console.log(`\n失败 ${fail.length} 项：${fail.join('、')}`);
	process.exit(1);
}
console.log(`\n通过 ${pass} 项，全部通过`);
