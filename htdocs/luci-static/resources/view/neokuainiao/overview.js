'use strict';
'require view';
'require form';
'require fs';
'require uci';
'require ui';
'require poll';

var CRED_PATH  = '/etc/neokuainiao/cred.env';
var STATE_PATH = '/var/run/neokuainiao/status.json';
var LOGIN_PW   = '/var/run/neokuainiao/login.pw';
var KPN_V1     = '/usr/libexec/neokuainiao/kpn.sh';
var KPN_V2     = '/usr/libexec/neokuainiao/kpn2.sh';
var INITD      = '/etc/init.d/neokuainiao';

/* proto=v1 为旧协议回退模式（默认 v2 新协议） */
function isV1()  { return uci.get('neokuainiao', 'main', 'proto') === 'v1'; }
function kpnBin() { return isV1() ? KPN_V1 : KPN_V2; }

var STATE_TEXT = {
	'running':    [ '提速中',   'cbi-button-positive' ],
	'up':         [ '已提速',   'cbi-button-positive' ],
	'ok':         [ '可提速',   'cbi-button-positive' ],
	'down':       [ '未提速',   '' ],
	'disabled':   [ '已停止',   '' ],
	'no_cred':    [ '未登录',   'cbi-button-negative' ],
	'no_upgrade': [ '不支持提速', 'cbi-button-negative' ],
	'up_fail':    [ '提速失败', 'cbi-button-negative' ],
	'unknown':    [ '未知',     '' ]
};

function mbps(kbps) {
	var v = parseInt(kbps, 10) || 0;
	if (v <= 0) return '—';
	return (v / 1024).toFixed(0) + ' Mbps';
}

function fmtTime(ts) {
	var t = parseInt(ts, 10) || 0;
	if (t <= 0) return '—';
	var d = new Date(t * 1000);
	var p = function (n) { return (n < 10 ? '0' : '') + n; };
	return p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + p(d.getHours()) + ':' + p(d.getMinutes());
}

/* 服务端 region/isp 返回的是代码（如 js / ctjs），这里翻成中文 */
var REGION_CN = {
	bj: '北京', tj: '天津', he: '河北', sx: '山西', nm: '内蒙古',
	ln: '辽宁', jl: '吉林', hl: '黑龙江', sh: '上海', js: '江苏',
	zj: '浙江', ah: '安徽', fj: '福建', jx: '江西', sd: '山东',
	ha: '河南', hb: '湖北', hn: '湖南', gd: '广东', gx: '广西',
	hi: '海南', cq: '重庆', sc: '四川', gz: '贵州', yn: '云南',
	xz: '西藏', sn: '陕西', gs: '甘肃', qh: '青海', nx: '宁夏',
	xj: '新疆', tw: '台湾', hk: '香港', mo: '澳门'
};
var ISP_CN = { ct: '电信', cu: '联通', cm: '移动', cbn: '广电', cr: '铁通' };

function regionCn(code) {
	var c = String(code || '').toLowerCase();
	if (!c) return '';
	return REGION_CN[c] || String(code).toUpperCase();
}
function ispCn(code) {
	var c = String(code || '').toLowerCase();
	if (!c) return '';
	if (ISP_CN[c]) return ISP_CN[c];
	var m = c.match(/^(cbn|ct|cu|cm|cr)/);
	return (m && ISP_CN[m[1]]) ? ISP_CN[m[1]] : String(code).toUpperCase();
}
function lineText(st) {
	var r = regionCn(st.province), i = ispCn(st.sp);
	if (!r && !i) return '';
	return [ r, i ].filter(function (x) { return !!x; }).join(' · ');
}

/* 秒级倒计时：1:59:32 / 59:32 */
function fmtHMS(sec) {
	var s = Math.max(0, Math.floor(sec));
	var h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), x = s % 60;
	var p = function (n) { return (n < 10 ? '0' : '') + n; };
	return h > 0 ? (h + ':' + p(m) + ':' + p(x)) : (m + ':' + p(x));
}

function readState() {
	return fs.read(STATE_PATH).then(function (s) {
		try { return JSON.parse(s); } catch (e) { return null; }
	}).catch(function () { return null; });
}

function runKpn(cmd, args) {
	return fs.exec(kpnBin(), [ cmd ].concat(args || [])).then(function (res) {
		var out = (res.stdout || '').trim();
		if (res.code !== 0 && !out)
			out = (res.stderr || '').trim() || ('返回码 ' + res.code);
		// rc=2 = 服务端限流（errno=711），稍后自动恢复，不算失败
		return { ok: res.code === 0 || res.code === 2, code: res.code, text: out };
	}).catch(function (e) {
		return { ok: false, code: -1, text: e.message || String(e) };
	});
}

function parseKV(txt) {
	var o = {};
	(txt || '').split('\n').forEach(function (line) {
		var i = line.indexOf('=');
		if (i > 0) o[line.substring(0, i)] = line.substring(i + 1);
	});
	return o;
}

return view.extend({
	load: function () {
		return Promise.all([
			uci.load('neokuainiao'),
			fs.read(CRED_PATH).catch(function () { return ''; })
		]);
	},

	render: function (data) {
		var credText = data[1] || '';
		var hasCred = credText.indexOf('KP_TOKEN=') >= 0 || credText.indexOf('access_token') >= 0;

		/* ================= 状态卡 ================= */
		var badge   = E('span', { 'class': 'label' }, _('读取中'));
		var speed   = E('div', { 'style': 'font-size:22px;font-weight:600;line-height:1.3;margin:.15em 0 .35em' }, '—');
		var tokenBox = E('div', { 'style': 'font-size:14px;margin:0 0 .25em' }, '');
		var metaBox = E('div', { 'class': 'cbi-section-descr', 'style': 'margin:0' }, '');
		var hintBox = E('p', { 'class': 'cbi-section-descr', 'style': 'margin:.5em 0 0;color:#d9534f;display:none' }, '');
		var toast   = E('div', { 'class': 'cbi-section-descr', 'style': 'min-height:1.2em;margin:.2em 0 0' }, '');

		var btnUp   = E('button', {
			'class': 'btn cbi-button cbi-button-apply',
			'click': ui.createHandlerFn(this, function () { return act('run-once', _('立即提速')); })
		}, _('立即提速'));
		var btnDown = E('button', {
			'class': 'btn cbi-button cbi-button-reset',
			'click': ui.createHandlerFn(this, function () { return act('down', _('停止提速')); })
		}, _('停止提速'));

		/* 最近一次读到的状态与读取时刻。倒计时按「绝对过期时刻 - 状态写入时刻」算，
		   用本地流逝时间补偿，既不受路由器/浏览器时钟差影响，也不用等 daemon
		   每 interval 秒重写状态文件才走一格。 */
		var state = null, stateAt = 0;

		function tokenRemain() {
			var st = state;
			if (!st || !(parseInt(st.has_session, 10))) return null;
			var exp = parseInt(st.token_exp, 10) || 0;
			var ts  = parseInt(st.ts, 10) || 0;
			var ttl = parseInt(st.token_ttl, 10);
			var elapsed = (Date.now() - stateAt) / 1000;
			if (exp > 0 && ts > 0) return Math.max(0, exp - ts - elapsed);
			if (ttl >= 0) return Math.max(0, ttl - elapsed);	/* 旧状态文件没有 token_exp */
			return null;
		}

		function paintToken() {
			var st = state;
			if (!st || !(parseInt(st.has_session, 10))) {
				tokenBox.textContent = _('凭证 未登录');
				return;
			}
			var left = tokenRemain(), txt;
			if (left === null) {
				txt = _('凭证 有效期未知');
			} else if (left <= 0) {
				txt = _('凭证 已过期（需重新登录）');
			} else {
				txt = _('凭证 剩余 %s').format(fmtHMS(left));
				if (st.renew === 'refresh' || st.renew === 'rotate') txt += _(' · 自动续期');
			}
			tokenBox.textContent = txt;
		}

		function paint(st) {
			state = st; stateAt = Date.now();

			var t = STATE_TEXT[(st && st.state) || 'unknown'] || STATE_TEXT['unknown'];
			badge.className = 'label ' + t[1];
			badge.textContent = t[0];

			if (!st) {
				speed.textContent = '—';
				metaBox.textContent = _('暂无状态数据，服务可能未启动');
				hintBox.style.display = 'none';
				tokenBox.textContent = _('凭证 未登录');
				loginDetailsOpen(!hasCred, null);
				return;
			}

			var cur = parseInt(st.cur_down, 10) || 0;
			var max = parseInt(st.max_down, 10) || 0;
			speed.textContent = (max > cur && max > 0)
				? (mbps(cur) + '  →  ' + mbps(max))
				: mbps(cur || max);

			paintToken();

			var logged = (st.has_session == 1 || st.has_session === '1');
			var parts = [];
			var line = lineText(st);
			if (line) parts.push(_('线路 %s').format(line));
			if (logged) {
				parts.push(_('账号 %s').format(st.userid || '—'));
				if (st.last_up > 0) parts.push(_('最近提速 %s').format(fmtTime(st.last_up)));
			}
			metaBox.textContent = logged ? parts.join(' · ')
				: (parts.length ? parts.join(' · ') + ' · ' : '') + _('尚未登录迅雷账号');

			if (!logged) {
				hintBox.textContent = _('在下方输入迅雷账号和密码即可开始提速。');
				hintBox.style.display = '';
			} else if (st.state === 'up_fail' || st.state === 'no_upgrade') {
				hintBox.textContent = st.msg || _('提速未成功，请查看日志');
				hintBox.style.display = '';
			} else {
				hintBox.style.display = 'none';
			}

			btnUp.style.display = logged && st.state !== 'running' && st.state !== 'up' ? '' : 'none';
			btnDown.style.display = logged && (st.state === 'running' || st.state === 'up') ? '' : 'none';

			loginDetailsOpen(!st.has_session, st.userid);
		}

		function refresh() {
			return readState().then(function (st) { paint(st); return st; });
		}

		function act(cmd, label) {
			toast.textContent = _('正在执行：%s …').format(label);
			return runKpn(cmd).then(function (r) {
				toast.textContent = label + '：' + (r.ok ? _('完成') : _('失败'));
				if (!r.ok)
					ui.addNotification(null,
						E('pre', { 'style': 'white-space:pre-wrap;margin:0' }, r.text || _('无输出')), 'warning');
				return refresh();
			});
		}

		var statusPanel = E('div', { 'class': 'cbi-section' }, [
			E('h3', {}, [ _('运行状态'), ' ', badge ]),
			speed,
			tokenBox,
			metaBox,
			hintBox,
			E('div', { 'style': 'margin-top:.9em;display:flex;gap:.6em;flex-wrap:wrap' }, [ btnUp, btnDown ]),
			toast
		]);

		/* 每秒刷新倒计时；离开页面后自动停表 */
		var ticker = setInterval(function () {
			var alive = (typeof statusPanel.isConnected === 'boolean')
				? statusPanel.isConnected
				: !!(document.body && document.body.contains(statusPanel));
			if (!alive) { clearInterval(ticker); return; }
			paintToken();
		}, 1000);

		/* ================= 登录卡 ================= */
		var userIn = E('input', {
			'class': 'cbi-input-text', 'type': 'text', 'autocomplete': 'username',
			'placeholder': _('迅雷账号 / 手机号'), 'style': 'width:15em'
		});
		var passIn = E('input', {
			'class': 'cbi-input-password', 'type': 'password', 'autocomplete': 'current-password',
			'placeholder': _('密码'), 'style': 'width:15em'
		});
		var loginMsg = E('div', { 'class': 'cbi-section-descr', 'style': 'min-height:1.2em' }, '');
		var loginSummary = E('summary', { 'style': 'cursor:pointer;font-weight:600' }, _('登录迅雷账号'));
		var loginBody = E('div', { 'style': 'margin-top:.8em' }, [
			E('div', { 'style': 'display:flex;flex-wrap:wrap;gap:.6em;align-items:center' }, [
				userIn, passIn,
				E('button', {
					'class': 'btn cbi-button cbi-button-apply',
					'click': ui.createHandlerFn(this, function () { return doLogin(); })
				}, _('登录'))
			]),
			loginMsg,
			E('p', { 'class': 'cbi-section-descr', 'style': 'margin:.4em 0 0;opacity:.85' }, [
				_('密码只用于本次登录：经内存（tmpfs）交给本机脚本，登录完成立即删除，不写入 flash。'),
				isV1() ? E('span', {}, _(' 旧协议模式下此处不可用，请用下方「粘贴令牌」。')) : ''
			])
		]);
		var loginDetails = E('details', { 'class': 'cbi-section' }, [ loginSummary, loginBody ]);

		function loginDetailsOpen(open, userid) {
			if (open) {
				loginDetails.setAttribute('open', 'open');
				loginSummary.textContent = _('登录迅雷账号');
			} else {
				loginDetails.removeAttribute('open');
				loginSummary.textContent = _('已登录 %s · 重新登录').format(userid || '');
			}
		}

		function doLogin() {
			if (isV1()) {
				loginMsg.textContent = _('旧协议模式不支持在此登录，请使用下方「粘贴令牌」。');
				return Promise.resolve();
			}
			var u = (userIn.value || '').trim(), p = passIn.value || '';
			if (!u) { loginMsg.textContent = _('请填写迅雷账号'); userIn.focus(); return Promise.resolve(); }
			if (!p) { loginMsg.textContent = _('请填写密码'); passIn.focus(); return Promise.resolve(); }

			loginMsg.textContent = _('正在登录…');
			return fs.write(LOGIN_PW, p, 384).then(function () {
				passIn.value = '';
				return runKpn('login-password', [ u ]);
			}).then(function (r) {
				var kv = parseKV(r.text);
				if (kv.STAGE === 'ok') {
					loginMsg.textContent = _('登录成功，正在开启服务并提速…');
					passIn.value = '';
					uci.set('neokuainiao', 'main', 'enabled', '1');
					return Promise.resolve()
						.then(function () { return uci.save('neokuainiao'); })
						.catch(function () {})
						.then(function () { return fs.exec(INITD, [ 'restart' ]).catch(function () {}); })
						.then(function () { return fs.exec(kpnBin(), [ 'run-once' ]).catch(function () {}); })
						.then(function () {
							return refresh().then(function () {
								loginMsg.textContent = _('登录成功，提速已开启');
							});
						});
				}
				loginMsg.textContent = (kv.MSG || _('登录失败')) +
					(kv.ERRORCODE ? _('（错误码 %s）').format(kv.ERRORCODE) : '');
				return Promise.resolve();
			}).catch(function (e) {
				loginMsg.textContent = _('登录失败：') + (e.message || e);
			});
		}

		passIn.addEventListener('keydown', function (ev) {
			if (ev.key === 'Enter') { ev.preventDefault(); doLogin(); }
		});

		/* ================= 高级：粘贴令牌 ================= */
		var credArea = E('textarea', {
			'class': 'cbi-input-textarea',
			'style': 'width:100%;min-height:7em;font-family:monospace;font-size:12px',
			'placeholder': '{"access_token":"...","user_id":"..."}'
		});
		credArea.value = isV1() ? credText : '';

		function saveCred() {
			var txt = (credArea.value || '').trim();
			if (!txt) { ui.addNotification(null, E('p', {}, _('内容为空')), 'warning'); return Promise.resolve(); }

			var ok = isV1()
				? (txt.indexOf('KP_USERID') >= 0 && txt.indexOf('KP_PEERID') >= 0)
				: (txt.indexOf('KP_TOKEN') >= 0 || txt.indexOf('access_token') >= 0);
			if (!ok) {
				ui.addNotification(null, E('p', {},
					isV1() ? _('缺少 KP_USERID / KP_PEERID，请粘贴完整 cred.env')
					       : _('缺少 access_token，请粘贴导出结果')), 'error');
				return Promise.resolve();
			}

			// 粘贴的是 JSON（浏览器导出的登录态）时必须走 import-token 解析，
			// 直接写 cred.env 会因不是 shell 变量格式导致 source 失败、token 变空。
			var asJson = (!isV1() && txt.charAt(0) === '{');

			// 兜底：既不是以 { 开头的 JSON，也不是 cred.env 那种 KP_* 赋值，一律拒绝。
			// 否则会把脱敏诊断之类的文本直接覆盖进 cred.env —— 语法合法但值为空，
			// 之后所有读取都报「缺少 access_token」，且 grep -v 增量写还会把垃圾行留着。
			if (!isV1() && !asJson && txt.indexOf('KP_') !== 0 && txt.indexOf('\nKP_') < 0) {
				ui.addNotification(null, E('p', {},
					_('粘贴内容既不是 JSON（应以 { 开头），也不是 cred.env（KP_* 赋值）。' +
					  '请粘贴控制台输出的 {"access_token":"...","user_id":"..."}，避免直接覆盖凭证文件。')), 'error');
				return Promise.resolve();
			}
			if (asJson) {
				return runKpn('import-token', [ txt ]).then(function (r) {
					ui.addNotification(null,
						E('pre', { 'style': 'white-space:pre-wrap;margin:0' }, r.text), r.ok ? 'info' : 'warning');
					if (!r.ok) return;
					uci.set('neokuainiao', 'main', 'enabled', '1');
					return Promise.resolve()
						.then(function () { return uci.save('neokuainiao'); })
						.catch(function () {})
						.then(function () { return fs.exec(INITD, [ 'restart' ]).catch(function () {}); })
						.then(function () { return refresh(); });
				});
			}
			return fs.write(CRED_PATH, txt + '\n', 384).then(function () {
				ui.addNotification(null, E('p', {}, _('凭证已保存')), 'info');
				return runKpn('renew').then(function (r) {
					if (!r.ok && r.text)
						ui.addNotification(null,
							E('pre', { 'style': 'white-space:pre-wrap;margin:0' }, r.text), 'warning');
					return refresh();
				});
			}).catch(function (e) {
				ui.addNotification(null, E('p', {}, _('保存失败：') + (e.message || e)), 'error');
			});
		}

		var advPanel = E('details', { 'class': 'cbi-section' }, [
			E('summary', { 'style': 'cursor:pointer;font-weight:600' }, _('高级：粘贴令牌导入')),
			E('p', { 'class': 'cbi-section-descr' }, [
				_('浏览器打开 '),
				E('code', {}, 'vip.xunlei.com/pages/2023/broadband-speed/m/'),
				_(' 登录后，在控制台运行仓库里的 '),
				E('code', {}, 'docs/export-token-console.js'),
				_('，控制台会打印一行 {"access_token":"..."} 并自动复制，直接粘贴到这里。导入一次即可长期有效（到期前自动轮换），只有令牌彻底过期才需要重来。')
			]),
			credArea,
			E('div', { 'style': 'margin-top:.6em' },
				E('button', {
					'class': 'btn cbi-button cbi-button-action',
					'click': ui.createHandlerFn(this, saveCred)
				}, _('保存')))
		]);

		/* ================= 设置 ================= */
		var m = new form.Map('neokuainiao', _('服务设置'),
			_('开启后由路由器常驻维护：定时检查提速状态，掉速或换 IP 时自动重新下发；宽带账号的令牌到期前自动续期。'));

		var s = m.section(form.NamedSection, 'main', 'neokuainiao', _('基本设置'));
		s.anonymous = true;

		var o = s.option(form.Flag, 'enabled', _('启用服务'), _('开启后开机自启，并每小时检查一次提速状态。'));
		o.rmempty = false;

		o = s.option(form.Value, 'interval', _('检查间隔（秒）'), _('多久检查一次状态，建议 300~900。'));
		o.datatype = 'range(60,3600)';
		o.placeholder = '300';
		o.rmempty = false;

		/* 以下三项仅旧协议使用，默认隐藏 */
		if (isV1()) {
			o = s.option(form.Value, 'fail_retry', _('失败重试间隔（秒）'), _('旧协议专用，默认 130。'));
			o.datatype = 'range(0,3600)'; o.placeholder = '130'; o.rmempty = true;

			o = s.option(form.Value, 'heal_after', _('连续失败清理阈值'), _('旧协议专用，默认 2，填 0 关闭。'));
			o.datatype = 'range(0,20)'; o.placeholder = '2'; o.rmempty = true;

			o = s.option(form.Value, 'iface', _('出口接口'), _('旧协议专用，如 pppoe-wan。'));
			o.placeholder = 'pppoe-wan'; o.rmempty = true;
		}

		var map = m;
		map.handleSaveApply = ui.createHandlerFn(this, function () {
			return map.save().then(function () {
				return fs.exec(INITD, [ 'restart' ]).catch(function () {});
			}).then(function () {
				ui.addNotification(null, E('p', {}, _('已保存并重启服务')), 'info');
				return refresh();
			}).catch(function (e) {
				ui.addNotification(null, E('p', {}, _('保存失败：') + (e.message || e)), 'error');
			});
		});

		poll.add(function () { return refresh(); }, 10);
		poll.start();

		return map.render().then(function (node) {
			return E('div', {}, [ statusPanel, loginDetails, node, advPanel ]);
		}).then(function (node) {
			return refresh().then(function () { return node; });
		});
	}
});
