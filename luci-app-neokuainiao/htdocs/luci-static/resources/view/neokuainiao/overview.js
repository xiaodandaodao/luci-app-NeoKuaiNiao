'use strict';
'require view';
'require form';
'require fs';
'require uci';
'require ui';
'require poll';

var CRED_PATH  = '/etc/neokuainiao/cred.env';
/* 注意：必须用 /var/run 路径读取，但 rpcd 鉴权时会 realpath 展开成 /tmp/run，
   所以 acl.d 里除了 /var/run/neokuainiao/* 还必须授权 /tmp/run/neokuainiao/*，
   否则 fs.read 会返回 permission denied（前端表现为「凭证 未登录 / 暂无状态数据」）。*/
var STATE_PATH = '/var/run/neokuainiao/status.json';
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
	'auth_expired': [ '登录已过期', 'cbi-button-negative' ],
	'query_fail':  [ '状态查询失败', 'cbi-button-negative' ],
	'up_fail':    [ '提速失败', 'cbi-button-negative' ],
	'stop_fail':  [ '停止失败', 'cbi-button-negative' ],
	'stale':      [ '状态待确认', '' ],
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

return view.extend({
	load: function () {
		return Promise.all([
			uci.load('neokuainiao'),
			fs.read(CRED_PATH).catch(function () { return ''; })
		]);
	},

	render: function (data) {
		var credText = data[1] || '';

		/* ================= 状态卡 ================= */
		var badge   = E('span', { 'class': 'label' }, _('读取中'));
		var speed   = E('div', { 'style': 'font-size:22px;font-weight:600;line-height:1.3;margin:.15em 0 .35em' }, '—');
		var tokenBox = E('div', { 'style': 'font-size:14px;margin:0 0 .25em' }, '');
		var metaBox = E('div', { 'class': 'cbi-section-descr', 'style': 'margin:0' }, '');
		var hintBox = E('p', { 'class': 'cbi-section-descr', 'style': 'margin:.5em 0 0;color:#d9534f;display:none' }, '');
		var toast   = E('div', { 'class': 'cbi-section-descr', 'style': 'min-height:1.2em;margin:.2em 0 0' }, '');

		var btnUp   = E('button', {
			'class': 'btn cbi-button cbi-button-apply',
			/* 必须走 up 而不是 run-once：run-once 在强制停止标记存在时按设计跳过
			   查询与下发并返回 0，会导致点「立即提速」只弹「完成」却仍停在已停止；
			   do_up 会先清除 force_down.flag 再真正下发 v1/open。 */
			'click': ui.createHandlerFn(this, function () { return act('up', _('立即提速')); })
		}, _('立即提速'));
		var btnDown = E('button', {
			'class': 'btn cbi-button cbi-button-reset',
			'click': ui.createHandlerFn(this, function () { return act('down', _('停止提速')); })
		}, _('停止提速'));
		/* 强制停止：不依赖当前显示状态（stale / running / up / up_fail 都能点）。
		   清除本机提速记录并通知守护停止自动提速，解决重启后界面卡在
		   「已提速」、普通「停止提速」按钮被隐藏或停止后又被守护写回的状态。 */
		var btnForce = E('button', {
			'class': 'btn cbi-button cbi-button-negative',
			'click': ui.createHandlerFn(this, function () { return act('force-down', _('强制停止')); })
		}, _('强制停止'));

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

		/* 只要本机存过凭证（状态文件缺失时也看 cred.env）就允许强制停止 */
		function canForceStop() {
			return !!(credStored() || (credText && /KP_|access_token/.test(credText)));
		}

		function paint(st) {
			state = st; stateAt = Date.now();
			paintCredNote();

			// 「已提速」必须有本机下发记录（last_up>0）。断电/重启会清空
			// /var/run 下的状态文件，服务端却仍可能报 is_speedup=true，
			// 此时不能显示「提速中」，否则用户看到的是一个没有实际下发的状态。
			var raw = (st && st.state) || 'unknown';
			var confirmed = (parseInt(st && st.last_up, 10) || 0) > 0;
			var eff = ((raw === 'running' || raw === 'up') && !confirmed) ? 'stale' : raw;

			var t = STATE_TEXT[eff] || STATE_TEXT['unknown'];
			badge.className = 'label ' + t[1];
			badge.textContent = t[0];

			if (!st) {
				speed.textContent = '—';
				metaBox.textContent = _('暂无状态数据，服务可能未启动');
				hintBox.style.display = 'none';
				tokenBox.textContent = _('凭证 未登录');
				btnUp.style.display = 'none';
				btnDown.style.display = 'none';
				btnForce.style.display = canForceStop() ? '' : 'none';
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
				hintBox.textContent = _('尚未导入凭证：请展开下方「导入提速凭证」，粘贴浏览器导出的令牌。');
				hintBox.style.display = '';
			} else if (eff === 'stale') {
				hintBox.textContent = st.msg || _('服务端报已提速，但本机没有提速记录（断电/重启后常见）。要恢复提速请点「立即提速」；要彻底关闭请点「强制停止」。');
				hintBox.style.display = '';
			} else if (eff === 'up_fail' || eff === 'no_upgrade' || eff === 'auth_expired' || eff === 'query_fail') {
				hintBox.textContent = st.msg || _('提速未成功，请查看日志');
				hintBox.style.display = '';
			} else if (eff === 'stop_fail') {
				hintBox.textContent = st.msg || _('强制停止未成功下发，请查看日志后重试。');
				hintBox.style.display = '';
			} else if (eff === 'disabled') {
				hintBox.textContent = st.msg || '';
				hintBox.style.display = st.msg ? '' : 'none';
			} else {
				hintBox.style.display = 'none';
			}

			btnUp.style.display = logged && eff !== 'running' && eff !== 'up' ? '' : 'none';
			btnDown.style.display = logged && (eff === 'running' || eff === 'up') ? '' : 'none';
			btnForce.style.display = (logged || canForceStop()) ? '' : 'none';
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
			E('div', { 'style': 'margin-top:.9em;display:flex;gap:.6em;flex-wrap:wrap' }, [ btnUp, btnDown, btnForce ]),
			toast
		]);

		/* 每秒刷新倒计时；离开页面后自动停表 */
		var ticker = setInterval(function () {
			var alive = (typeof statusPanel.isConnected === 'boolean')
				? statusPanel.isConnected
				: !!(document.body && document.body.contains(statusPanel));
			if (!alive) { clearInterval(ticker); return; }
			paintToken();
			var l = tokenRemain(), nv = (l === null) ? null : (l > 0);
			if (nv !== credValid) paintCredNote();	/* 只在「有效↔过期」切换时重绘，避免每秒重写 */
		}, 1000);

		/* ================= 高级：粘贴令牌 ================= */
		var credArea = E('textarea', {
			'class': 'cbi-input-textarea',
			'style': 'width:100%;min-height:7em;font-family:monospace;font-size:12px',
			'placeholder': '{"access_token":"...","user_id":"..."}'
		});
		credArea.value = isV1() ? credText : '';

		/* 凭证状态框：导入成功后输入框会被清空（不把 bearer token 留在页面里），
		   用户刷新后看到空框，容易误以为凭证没保存而反复导入。这里用带颜色的
		   状态框明确交代「已保存 + 当前是否有效」，过期时直接转红提醒重新导入。
		   颜色只用于左侧色条与圆点，文字沿用主题色，浅色/深色主题都可读。 */
		var credDot = E('span', {
			'style': 'display:inline-block;width:.55em;height:.55em;border-radius:50%;margin-right:.5em;vertical-align:middle;background:#78909c'
		}, '');
		var credTitleText = E('span', {}, '');
		var credNoteBody = E('div', { 'style': 'margin-top:.2em;opacity:.88' }, '');
		var credNote = E('div', {
			'style': 'margin:.55em 0 0;padding:.55em .7em;border-radius:4px;border-left:4px solid #78909c;background:rgba(127,127,127,.08);font-size:13px;line-height:1.5'
		}, [ E('div', { 'style': 'font-weight:600' }, [ credDot, credTitleText ]), credNoteBody ]);
		var credSaved = false;
		var credValid = null;		/* null=未知 true=有效 false=已过期，供倒计时仅在切换时重绘 */

		function credStored() {
			return credSaved ||
				!!(state && (state.has_session == 1 || state.has_session === '1')) ||
				/KP_TOKEN='?[^'\s]/.test(credText || '');
		}

		function credPaint(color, title, body) {
			credDot.style.background = color;
			credNote.style.borderLeftColor = color;
			credTitleText.textContent = title;
			credNoteBody.textContent = body;
		}

		function paintCredNote() {
			var stored = credStored();
			var uid = (state && state.userid) ? String(state.userid)
				: ((/KP_USERID='?(\d+)/.exec(credText || '') || [])[1] || '');
			var who = uid ? _('账号 %s').format(uid) : _('已登录');

			if (isV1()) {
				credValid = null;
				if (stored) credPaint('#43a047', _('凭证已保存'),
					_('文件 %s，刷新页面会重新显示在此框中，可直接编辑。').format(CRED_PATH));
				else credPaint('#78909c', _('尚未保存凭证'), _('请粘贴完整 cred.env 后点「保存」。'));
				return;
			}
			if (!stored) {
				credValid = null;
				credPaint('#78909c', _('未导入凭证'), _('粘贴浏览器导出的 JSON 后点「保存」。'));
				credArea.placeholder = '{"access_token":"...","user_id":"..."}';
				return;
			}

			/* 已保存时把「当前是否有效」一并说清：令牌过期后必须人工重新导出，
			   这里是最容易被忽略的提醒点。 */
			var left = tokenRemain();
			var exp  = parseInt(state && state.token_exp, 10) || 0;
			credValid = (left === null) ? null : (left > 0);

			if (credValid === false) {
				credPaint('#e53935', _('凭证已过期'),
					_('%s · 令牌已过期，需重新导出并导入。凭证文件仍在 %s，重新导入会覆盖。').format(who, CRED_PATH));
			} else if (credValid === true) {
				credPaint('#43a047', _('凭证已保存 · 当前有效'),
					_('%s · 有效期至 %s（到期前自动续期）。文件 %s，刷新页面或重启都不会丢失；此输入框只显示本次粘贴的内容，导入成功后自动清空属正常现象。')
						.format(who, exp > 0 ? fmtTime(exp) : _('未知'), CRED_PATH));
			} else {
				credPaint('#fb8c00', _('凭证已保存 · 有效性待确认'),
					_('%s · 状态文件暂无有效期信息，稍后会自动刷新。文件 %s，刷新页面不会丢失。').format(who, CRED_PATH));
			}
			credArea.placeholder = _('已保存凭证；如需更换账号，粘贴新的导出 JSON 覆盖');
		}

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
					var kids = [ E('pre', { 'style': 'white-space:pre-wrap;margin:0' }, r.text) ];
					if (r.ok) {
						/* 导入成功后主动清空：token 不留在页面里，同时用提示说清「清空≠丢失」 */
						credArea.value = '';
						credSaved = true;
						kids.push(E('p', { 'style': 'margin:.4em 0 0' },
							_('凭证已保存到路由器（%s），输入框清空属正常现象：刷新页面不会再显示令牌，但凭证不会丢失。').format(CRED_PATH)));
					}
					ui.addNotification(null, E('div', {}, kids), r.ok ? 'info' : 'warning');
					if (!r.ok) return;
					/* 必须 apply（保存并提交），不能只 save：save 只把 enabled=1 写进
					   /tmp/.uci 暂存区，守护当下读得到，但路由器重启后暂存丢失，
					   服务会悄悄回到未启用、从此不再自动维护。 */
					uci.set('neokuainiao', 'main', 'enabled', '1');
					return Promise.resolve()
						.then(function () { return uci.apply('neokuainiao'); })
						.catch(function () {})
						.then(function () { return fs.exec(INITD, [ 'restart' ]).catch(function () {}); })
						.then(function () { return refresh(); });
				});
			}
			return fs.write(CRED_PATH, txt + '\n', 384).then(function () {
				credSaved = true;
				ui.addNotification(null, E('p', {}, _('凭证已保存到路由器（%s）').format(CRED_PATH)), 'info');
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

		var advPanel = E('details', { 'class': 'cbi-section', 'open': 'open' }, [
			E('summary', { 'style': 'cursor:pointer;font-weight:600' }, _('导入提速凭证')),
			E('p', { 'class': 'cbi-section-descr' }, [
				_('1. 用 Chrome / Edge 打开 '),
				E('code', {}, 'vip.xunlei.com/pages/2023/broadband-speed/m/'),
				_(' 并登录，保持这个标签页开着。')
			]),
			E('p', { 'class': 'cbi-section-descr' }, [
				_('2. 点开 '),
				E('a', {
					'href': '/luci-static/resources/view/neokuainiao/export-token-console.html',
					'target': '_blank',
					'style': 'text-decoration:underline'
				}, _('导出脚本')),
				_('（新标签页）→「复制脚本」。')
			]),
			E('p', { 'class': 'cbi-section-descr' }, [
				_('3. 切回第 1 步的迅雷快鸟标签页，按 F12 切到 Console；首次粘贴先原样输入 allow pasting 回车，再粘贴脚本并回车。脚本只读取这个页面的登录态，在本页或导出脚本页运行会报「未找到 access_token」。')
			]),
			E('p', { 'class': 'cbi-section-descr' }, [
				_('4. 控制台会打印一行 {"access_token":"..."} 并自动复制到剪贴板，粘贴到下方输入框后点「保存」。导入一次即可长期有效（到期前自动轮换），只有令牌彻底过期才需要重来。')
			]),
			credArea,
			credNote,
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
			return E('div', {}, [ statusPanel, node, advPanel ]);
		}).then(function (node) {
			return refresh().then(function () { return node; });
		});
	}
});
