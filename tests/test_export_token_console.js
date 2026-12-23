#!/usr/bin/env node
/* docs/export-token-console.js 的回归测试（v6）。
 *
 * 历史故障：v4 用「找到 refresh_token 才输出 IMPORT_LINE」做门控，而公开客户端
 * 从不发 refresh_token，导致官方页面 100% 只能拿到脱敏诊断，用户反复导入失败。
 * 这里用 vm 伪造 localStorage/sessionStorage，验证脚本输出的就是可直接粘贴的 JSON。
 *
 * 用法：node tests/test_export_token_console.js
 */
'use strict';

const fs = require('fs');
const path = require('path');
const vm = require('vm');

const SRC = path.join(__dirname, '..', 'docs', 'export-token-console.js');
const src = fs.readFileSync(SRC, 'utf8');

function b64url(obj) {
	return Buffer.from(JSON.stringify(obj)).toString('base64')
		.replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

function mkJwt(payload) {
	return b64url({ alg: 'HS256', typ: 'JWT' }) + '.' + b64url(payload) + '.' + 's'.repeat(43);
}

function mkStore(obj) {
	const keys = Object.keys(obj);
	return {
		get length() { return keys.length; },
		key: (i) => (i >= 0 && i < keys.length ? keys[i] : null),
		getItem: (k) => (k in obj ? obj[k] : null)
	};
}

function run(localData, sessionData) {
	const logs = [];
	const doc = {
		createElement: () => ({ style: {}, value: '', select() {}, focus() {} }),
		body: { appendChild() {}, removeChild() {} },
		execCommand: () => false
	};
	const local = mkStore(localData || {});
	const session = mkStore(sessionData || {});
	const sandbox = {
		console: {
			log: (...a) => logs.push(a.join(' ')),
			warn: (...a) => logs.push(a.join(' ')),
			error: (...a) => logs.push(a.join(' '))
		},
		atob: (s) => Buffer.from(s, 'base64').toString('binary'),
		Date, JSON, Math, String, Object, Array, Number,
		navigator: {},
		document: doc,
		localStorage: local,
		sessionStorage: session,
		window: { localStorage: local, sessionStorage: session }
	};
	vm.createContext(sandbox);
	vm.runInContext(src, sandbox);
	return { logs, sandbox };
}

let pass = 0, fail = 0;
function check(name, cond, extra) {
	if (cond) { pass++; console.log('  ✓ ' + name); }
	else { fail++; console.log('  ✗ ' + name + (extra ? '  → ' + extra : '')); }
}

const NOW = Date.now();
const liveJwt = mkJwt({ sub: '104766191', exp: Math.floor(NOW / 1000) + 7000 });
const staleJwt = mkJwt({ sub: '104766191', exp: Math.floor(NOW / 1000) - 60 });

/* 场景 1：真实的官方页面结构（公开客户端，无 refresh_token） */
console.log('[1] 官方页面真实结构：credentials_* 里是 JSON 对象');
{
	const { logs, sandbox } = run({
		'credentials_ZN3CT_2NLl6a5Q7n': JSON.stringify({
			token_type: 'Bearer',
			access_token: liveJwt,
			expires_in: 7200,
			sub: '104766191',
			user_id: '104766191',
			expires_at: '2026-11-30 20:47:43'
		})
	}, { '__imt_handshake_page_id': 'abc' });

	check('输出了 __kpnImportLine', typeof sandbox.window.__kpnImportLine === 'string',
		String(sandbox.window.__kpnImportLine));
	let obj = null;
	try { obj = JSON.parse(sandbox.window.__kpnImportLine); } catch (e) {}
	check('输出可被 JSON.parse', !!obj);
	check('access_token 与存储一致', obj && obj.access_token === liveJwt);
	check('user_id = 104766191', obj && obj.user_id === '104766191');
	check('不输出 refresh_token 字段', obj && !('refresh_token' in obj));
	check('没有出现「未找到 access_token」', logs.join('\n').indexOf('未找到 access_token') < 0);
}

/* 场景 2：凭证是嵌套的 JSON 字符串（有的版本把对象再包一层） */
console.log('[2] 双层 JSON 字符串');
{
	const inner = JSON.stringify({ access_token: liveJwt, user_id: '104766191' });
	const { sandbox } = run({ k: JSON.stringify({ v: inner }) }, {});
	let obj = null;
	try { obj = JSON.parse(sandbox.window.__kpnImportLine || ''); } catch (e) {}
	check('能穿透双层 JSON 找到 token', obj && obj.access_token === liveJwt);
}

/* 场景 3：只有脱敏串（本次故障的直接原因） */
console.log('[3] 只有脱敏串 eyJhbGciOi…(len=788)');
{
	const { logs, sandbox } = run({
		'credentials_x': JSON.stringify({ access_token: 'eyJhbGciOi…(len=788)', user_id: '104766191' })
	}, {});
	check('不产出可粘贴行', !sandbox.window.__kpnImportLine);
	check('明确报「未找到 access_token」', logs.join('\n').indexOf('未找到 access_token') >= 0);
}

/* 场景 4：完全没有凭证 */
console.log('[4] 空存储');
{
	const { logs, sandbox } = run({}, {});
	check('不产出可粘贴行', !sandbox.window.__kpnImportLine);
	check('给出排障提示', logs.join('\n').indexOf('未找到 access_token') >= 0);
}

/* 场景 5：同时存在过期与未过期 token，必须选未过期的 */
console.log('[5] 过期 + 未过期共存');
{
	const { sandbox } = run({
		a: JSON.stringify({ access_token: liveJwt, user_id: '104766191' }),
		b: JSON.stringify({ access_token: staleJwt, user_id: '104766191' })
	}, {});
	let obj = null;
	try { obj = JSON.parse(sandbox.window.__kpnImportLine || ''); } catch (e) {}
	check('选中未过期的那条', obj && obj.access_token === liveJwt);
}

/* 场景 6：HTML 阅读页（解决裸 .js 无 charset 被浏览器按 GBK 解码导致中文乱码） */
console.log('[6] export-token-console.html 阅读页');
{
	const htmlPath = path.join(__dirname, '..', 'luci-app-neokuainiao', 'htdocs', 'luci-static', 'resources',
		'view', 'neokuainiao', 'export-token-console.html');
	check('阅读页存在', fs.existsSync(htmlPath));
	let html = '';
	try { html = fs.readFileSync(htmlPath, 'utf8'); } catch (e) {}
	check('声明 UTF-8 charset', /<meta charset="utf-8">/i.test(html));
	const escaped = src.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
	check('内嵌脚本与 docs 源逐字一致', html.indexOf(escaped) >= 0);
	check('提供一键复制按钮', /id="copy"/.test(html) && /execCommand\('copy'\)/.test(html));
	check('页面链接已指向 html 阅读页', fs.readFileSync(
		path.join(__dirname, '..', 'luci-app-neokuainiao', 'htdocs', 'luci-static', 'resources', 'view',
			'neokuainiao', 'overview.js'), 'utf8').indexOf('export-token-console.html') >= 0);
}

console.log('\n' + (fail === 0 ? '全部通过' : '有失败项') + '：' + pass + ' 通过 / ' + fail + ' 失败');
process.exit(fail === 0 ? 0 : 1);
