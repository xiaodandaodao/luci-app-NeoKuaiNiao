#!/usr/bin/env node
/* 「强制停止」按钮显示与只读状态回归测试（1.3.11）。
 * 关键点：stale（状态待确认）下普通「停止提速」按设计隐藏，但「强制停止」
 * 必须仍然可见；running/up/disabled/stop_fail 以及状态文件缺失但凭证存在时
 * 也要能看到/保持合理按钮组合。
 * 用法：node tests/test_force_button_ui.js
 */
'use strict';

const fs = require('fs');
const path = require('path');
const vm = require('vm');

const SRC = path.join(__dirname, '..', 'luci-app-neokuainiao', 'htdocs', 'luci-static', 'resources', 'view',
	'neokuainiao', 'overview.js');

let src = fs.readFileSync(SRC, 'utf8').replace(/^'require [^']*';\n/gm, '');
src = '(function () {\n' + src + '\n})();';

const stateHolder = { state: null, cred: '' };
let execCalls = [];
let els = [];

function makeEl(tag, attrs, children) {
	const el = {
		tag: tag,
		attrs: attrs || {},
		style: {},
		className: '',
		textContent: '',
		value: '',
		placeholder: '',
		children: []
	};
	if (typeof children === 'string' || children instanceof String) el.textContent = String(children);
	else if (Array.isArray(children)) el.children = children;
	els.push(el);
	return el;
}

function MapCtor() {
	this.section = function () {
		return {
			option: function () { return {}; }
		};
	};
	this.render = function () { return Promise.resolve(makeEl('form')); };
}

const sandbox = {
	view: { extend: (o) => o },
	form: { Map: MapCtor, NamedSection: {}, Flag: 'f', Value: 'v' },
	fs: {
		read: (p) => Promise.resolve(
			p.indexOf('status.json') >= 0
				? (stateHolder.state ? JSON.stringify(stateHolder.state) : '')
				: (stateHolder.cred || '')
		),
		exec: (cmd, args) => { execCalls.push([String(cmd)].concat(args || []).map(String)); return Promise.resolve({ code: 0, stdout: '', stderr: '' }); }
	},
	uci: { get: () => undefined, load: () => Promise.resolve(), set: () => {}, save: () => Promise.resolve() },
	ui: { createHandlerFn: (ctx, fn) => fn, addNotification: () => {} },
	poll: { add: () => {}, start: () => {} },
	E: makeEl,
	_: (s) => String(s),
	Promise: Promise,
	console: console,
	setInterval: () => 1,
	clearInterval: () => {}
};

const ctx = vm.createContext(sandbox);
/* LuCI 会给字符串挂 format；vm 沙箱有独立的 String.prototype，需在沙箱内补 */
vm.runInContext(
	"String.prototype.format = function () {" +
	"  var args = Array.prototype.slice.call(arguments), i = 0;" +
	"  return String(this).replace(/%s/g, function () {" +
	"    return i < args.length ? String(args[i++]) : '';" +
	"  });" +
	"};",
	ctx);
const mod = vm.runInContext(src, ctx, { filename: 'overview.js' });

const now = Math.floor(Date.now() / 1000);
const base = {
	ts: now, cur_down: 204800, max_down: 512000, up_cur: 40960,
	userid: '104766191', has_session: '1', has_refresh: '0',
	token_ttl: 7000, token_exp: now + 7000, boost_ok: 0, msg: ''
};
const CRED = "KP_TOKEN='abc.def.ghi'\nKP_USERID='104766191'\n";

let pass = 0;
const fail = [];

function check(name, cond, detail) {
	if (cond) { pass++; console.log('  ok   ' + name); }
	else { fail.push(name); console.log('  FAIL ' + name + (detail ? '  ' + detail : '')); }
}

function button(label) {
	return els.find((e) => e.tag === 'button' && String(e.textContent) === label);
}

function visible(el) {
	return !!el && el.style.display !== 'none';
}

async function scenario(state, cred) {
	stateHolder.state = state;
	stateHolder.cred = cred === undefined ? CRED : cred;
	els = [];
	execCalls = [];
	await mod.render([ null, stateHolder.cred ]);
}

async function main() {
	console.log('[A] stale（重启后本机无记录）：普通停止被隐藏，但强制停止必须可见');
	await scenario(Object.assign({}, base, { state: 'running', last_up: 0, msg: '' }));
	check('立即提速可见', visible(button('立即提速')));
	check('停止提速隐藏', !visible(button('停止提速')));
	check('强制停止可见', visible(button('强制停止')));
	let hint = els.find((e) => e.tag === 'p' && /立即提速/.test(String(e.textContent)) && /强制停止/.test(String(e.textContent)));
	check('提示同时给出「立即提速 / 强制停止」', !!hint, els.map((e) => e.textContent).join(' | ').slice(0, 200));

	console.log('[B] running（已提速）：两个停止按钮都在');
	await scenario(Object.assign({}, base, { state: 'running', last_up: now, boost_ok: 1 }));
	check('立即提速隐藏', !visible(button('立即提速')));
	check('停止提速可见', visible(button('停止提速')));
	check('强制停止可见', visible(button('强制停止')));

	console.log('[C] disabled（已强制停止）：显示 已停止 + 提示，可立即提速或再次强制停止');
	await scenario(Object.assign({}, base, {
		state: 'disabled', last_up: 0,
		msg: '已强制停止：已下发 v1/close 恢复带宽；守护不会自动提速，点「立即提速」可恢复'
	}));
	check('立即提速可见', visible(button('立即提速')));
	check('停止提速隐藏', !visible(button('停止提速')));
	check('强制停止可见', visible(button('强制停止')));
	let badge = els.find((e) => String(e.className).indexOf('label') === 0);
	check('状态徽标=已停止', badge && String(badge.textContent) === '已停止', badge && badge.textContent);
	hint = els.find((e) => e.tag === 'p' && /已强制停止/.test(String(e.textContent)));
	check('提示显示强制停止说明', !!hint);

	console.log('[D] stop_fail（close 失败）：红色失败态 + 原因，仍可重试强制停止');
	await scenario(Object.assign({}, base, {
		state: 'stop_fail', last_up: 0,
		msg: '强制停止：v1/close 失败：mock close fail（本机提速标记已清除，守护不再自动提速）'
	}));
	check('立即提速可见', visible(button('立即提速')));
	check('强制停止可见', visible(button('强制停止')));
	badge = els.find((e) => String(e.className).indexOf('label') === 0);
	check('状态徽标=停止失败', badge && String(badge.textContent) === '停止失败', badge && badge.textContent);
	hint = els.find((e) => e.tag === 'p' && /mock close fail/.test(String(e.textContent)));
	check('提示显示失败原因', !!hint);

	console.log('[E] 状态文件缺失但 cred.env 有凭证：强制停止仍可见');
	await scenario(null, CRED);
	check('立即提速隐藏', !visible(button('立即提速')));
	check('停止提速隐藏', !visible(button('停止提速')));
	check('强制停止可见', visible(button('强制停止')));

	console.log('[C2] 点「立即提速」实际下发 up（解除强制停止），而不是被跳过的 run-once');
	await scenario(Object.assign({}, base, { state: 'disabled', last_up: 0, msg: '已强制停止' }));
	var upBtn = button('立即提速');
	await upBtn.attrs.click();
	var upArgs = execCalls.filter(function (c) { return c[1] === 'up' || c[1] === 'run-once'; });
	check('执行了 up', upArgs.length === 1 && upArgs[0][1] === 'up', JSON.stringify(execCalls));

	console.log('[F] 既无状态文件也无凭证：强制停止隐藏');
	await scenario(null, '');
	check('立即提速隐藏', !visible(button('立即提速')));
	check('停止提速隐藏', !visible(button('停止提速')));
	check('强制停止隐藏', !visible(button('强制停止')));

	console.log('');
	if (fail.length) {
		console.log('失败 ' + fail.length + ' 项：' + fail.join('、'));
		process.exit(1);
	}
	console.log('通过 ' + pass + ' 项，全部通过');
}

main().catch((e) => { console.error(e); process.exit(2); });
