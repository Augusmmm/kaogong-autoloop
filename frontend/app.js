/* 公考闭环 · 浙江省考 A 类复盘与知识点整理台 */

const STATE = {
  tab: 'overview',
  dashboard: null,
  papers: [],
  formulas: [],
  errorTree: {
    '知识': ['公式盲区', '时政/法律缺口', '概念混淆'],
    '方法': ['没找对题型', '排他验证缺失', '未列式/未画图'],
    '执行': ['口径/审题失误', '计算粗心', '单位/时间看错'],
    '策略': ['超时蒙题', '未及时止损', '陷阱选项诱导'],
    '待归因': ['待归因'],
  },
  bank: { offset: 0, limit: 20, total: 0 },
  wrong: { offset: 0, limit: 20, total: 0, status: 'untagged', items: [], focusMode: false, focusIdx: 0, formula_slug: '', error_tag: '', qStartAt: Date.now() },
  reviews: [],
  timerHandle: null,
};

const ALL_MODULES = ['政治理论', '常识判断', '言语理解与表达', '数量关系', '判断推理', '资料分析', '申论'];
const XINGCE_MODULES = ['政治理论', '常识判断', '言语理解与表达', '数量关系', '判断推理', '资料分析'];

const TAB_META = {
  overview: ['复盘总览', '刷题在粉笔完成，这里专做复盘、归因与知识点沉淀（浙江省考 A 类）。'],
  knowledge: ['知识点与公式库', '覆盖行测六模块 + 浙江省情 + 行政复议法 + 申论 A 类框架，支持遮挡自测。'],
  wrong: ['错题归档', '两级错因 + FSRS-5 记忆调度 + 触发口诀 + 纯题二刷试卷。'],
  bank: ['粉笔导入库', '检索已导出的粉笔真题/收藏、查看原图切片，一键收录进错题归档。'],
  reviews: ['复盘报告', '单卷 ROI 性价比、题号段疲劳趋势与 agent-autoloop 深度复盘归档。'],
  shenlun: ['申论采分点 AI 批改', '按浙江省考 A 类按点给分标准核对采分点、补全缺失关键词并提炼规范公文表述。'],
};

const BAIHUAFEN = [
  ['1/2', '50%'], ['1/3', '33.3%'], ['1/4', '25%'], ['1/5', '20%'],
  ['1/6', '16.7%'], ['1/7', '14.3%'], ['1/8', '12.5%'], ['1/9', '11.1%'],
  ['1/11', '9.1%'], ['1/12', '8.3%'], ['1/13', '7.7%'], ['1/14', '7.1%'],
  ['1/15', '6.7%'], ['1/16', '6.25%'], ['1/17', '5.9%'], ['1/18', '5.6%'],
  ['1/19', '5.3%'], ['2/7', '28.6%'], ['3/8', '37.5%'], ['5/8', '62.5%'],
];

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
}

function toast(msg) {
  const el = $('#toast');
  el.textContent = msg;
  el.classList.remove('hidden');
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.add('hidden'), 3000);
}

function pctClass(pct) {
  if (pct < 30) return 'neutral';
  if (pct < 70) return 'warn';
  return 'good';
}

async function api(url, opts = {}) {
  const res = await fetch(url, {
    headers: { 'Content-Type': 'application/json' },
    credentials: 'same-origin',
    ...opts,
  });
  const ct = (res.headers.get('content-type') || '').toLowerCase();
  if (res.status === 401 || res.redirected || (!ct.includes('application/json') && url.startsWith('/api/'))) {
    toast('登录状态已过期，点击刷新重新验证');
    setTimeout(() => { if (confirm('登录状态已过期，是否立即刷新页面重新验证？')) location.reload(); }, 100);
    throw new Error('登录已过期');
  }
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

function openModal(id) { $('#' + id).classList.remove('hidden'); }
function closeModal(id) { $('#' + id).classList.add('hidden'); }

/* ==================== 主题切换（暗色夜班友好） ==================== */
function applyTheme(theme) {
  const root = document.documentElement;
  if (theme === 'dark' || theme === 'light') {
    root.setAttribute('data-theme', theme);
  } else {
    root.removeAttribute('data-theme');
  }
  const isDark = theme === 'dark' || (!theme && window.matchMedia('(prefers-color-scheme: dark)').matches);
  $('#btn-theme-toggle').textContent = isDark ? '☀ 亮色' : '◐ 暗色';
}

function toggleTheme() {
  const cur = localStorage.getItem('kg-theme');
  const prefersDark = window.matchMedia('(prefers-color-scheme: dark)').matches;
  const next = (cur === 'dark' || (!cur && prefersDark)) ? 'light' : 'dark';
  localStorage.setItem('kg-theme', next);
  applyTheme(next);
}

/* ==================== 导航 ==================== */
function switchTab(tab) {
  STATE.tab = tab;
  $$('.nav-item').forEach((b) => b.classList.toggle('active', b.dataset.tab === tab));
  $$('.tab-panel').forEach((p) => p.classList.toggle('active', p.id === `tab-${tab}`));
  const [title, sub] = TAB_META[tab] || ['', ''];
  $('#page-title').textContent = title;
  $('#page-sub').textContent = sub;

  if (tab === 'overview') loadDashboard();
  if (tab === 'knowledge') loadFormulas();
  if (tab === 'wrong') loadWrong();
  if (tab === 'bank') loadBank();
  if (tab === 'reviews') loadReviews();
  if (tab === 'shenlun') loadShenlunHistory();
}

function elapsedSec() {
  return Math.max(0, Math.floor((Date.now() - STATE.wrong.qStartAt) / 1000));
}

function startFocusTimerTick() {
  if (STATE.timerHandle) return;
  STATE.timerHandle = setInterval(() => {
    if (STATE.tab !== 'wrong' || !STATE.wrong.focusMode) return;
    const el = $('#focus-timer');
    if (!el) return;
    const s = elapsedSec();
    const mm = String(Math.floor(s / 60)).padStart(2, '0');
    const ss = String(s % 60).padStart(2, '0');
    el.textContent = `本题 ${mm}:${ss}`;
    el.className = 'timer-inline' + (s >= 120 ? ' danger' : (s >= 90 ? ' warn' : ''));
  }, 1000);
}

/* ==================== Tab 1: 复盘总览 ==================== */
async function loadDashboard() {
  try {
    const d = await api('/api/dashboard');
    STATE.dashboard = d;
    STATE.papers = d.papers || [];
    if (d.error_tree) STATE.errorTree = d.error_tree;
    fillPaperSelects();
    fillCatSelect();

    const ov = d.overview;
    const hibernationStats = $('#hibernation-stats');
    if (hibernationStats) {
      hibernationStats.textContent = `历史数据已安全保留：${ov.paper_count} 套试卷（${ov.total_questions} 题）· ${ov.wrong_active} 道活跃错题 · ${ov.review_count} 份复盘报告`;
    }
    const badge = $('#nav-untagged-badge');
    badge.textContent = ov.wrong_untagged;
    badge.classList.toggle('hidden', ov.wrong_untagged === 0);

    const kPct = ov.formula_total ? Math.round((ov.formula_mastered * 100) / ov.formula_total) : 0;
    const wTotal = ov.wrong_active + ov.wrong_mastered;
    const wPct = wTotal ? Math.round((ov.wrong_mastered * 100) / wTotal) : 0;

    $('#focus-module-tag').textContent = `ROI 第一：${ov.focus_module}`;
    $('#latest-paper-label').textContent = ov.latest_paper_title ? `蓝细条=${ov.latest_paper_title}` : '';

    $('#kpi-grid').innerHTML = `
      <div class="kpi">
        <div class="kpi-label">知识点掌握进度</div>
        <div class="kpi-val ${pctClass(kPct)}">${ov.formula_mastered}/${ov.formula_total}</div>
        <div class="kpi-sub">已掌握 ${kPct}% · 模糊 ${ov.formula_fuzzy} 张</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">粉笔历史正确率</div>
        <div class="kpi-val accent">${ov.history_accuracy}%</div>
        <div class="kpi-sub">已判分 ${ov.history_answered} 题 · 总库 ${ov.total_questions} 题</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">错题归档进度</div>
        <div class="kpi-val ${pctClass(wPct)}">${ov.wrong_mastered}/${wTotal}</div>
        <div class="kpi-sub">待归因 ${ov.wrong_untagged} · 已写笔记 ${ov.wrong_with_note}</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">复盘报告档案</div>
        <div class="kpi-val neutral">${ov.review_count}</div>
        <div class="kpi-sub">${ov.exam_paper_count} 套真题/模考 · ${ov.paper_count - ov.exam_paper_count} 套收藏</div>
      </div>
    `;

    // ROI Top 3
    $('#roi-top-cards').innerHTML = (d.roi_ranked || []).map((m, i) => `
      <div class="roi-box">
        <div class="roi-rank">TOP ${i + 1} · ROI ${m.roi_score}</div>
        <div class="roi-title">${esc(m.module)}</div>
        <div class="roi-meta">${m.accuracy}% → 目标 ${m.target}% · 约可追回 <b>${m.gain_questions}</b> 题</div>
        <div class="btn-group" style="margin-top:4px">
          <button class="btn btn-outline btn-xs" data-jump-wrong-mod="${esc(m.module)}">看错题</button>
          <button class="btn btn-ghost btn-xs" data-jump-formula-mod="${esc(m.module)}">看知识点 →</button>
        </div>
      </div>
    `).join('') || '<div class="muted">暂无分析数据</div>';

    // 六模块条形图（最新卷放在下方细条，不与目标线重叠）
    $('#module-bars').innerHTML = (d.module_stats || []).map((m) => {
      const cls = m.accuracy >= m.target ? 'good' : (m.accuracy >= m.target - 12 ? 'warn' : 'bad');
      const gapTag = `<span class="tag ${m.gap >= 0 ? 'tag-good' : (m.gap >= -12 ? 'tag-warn' : 'tag-bad')}">${m.gap >= 0 ? '+' : ''}${m.gap}pp</span>`;
      return `
        <div class="bar-row">
          <div class="bar-top">
            <span class="bar-name">${esc(m.module)} <span class="bar-weight">约${m.avg_q}题</span></span>
            <span class="bar-nums">${m.accuracy}% → ${m.target}% ${gapTag}</span>
          </div>
          <div class="bar-track">
            <div class="bar-fill ${cls}" style="width:${Math.min(100, m.accuracy)}%"></div>
            <div class="bar-target" style="left:${Math.min(100, m.target)}%"></div>
          </div>
          ${m.latest_accuracy !== null ? `<div class="bar-subtrack" title="最新卷：${m.latest_accuracy}%"><div class="bar-subfill" style="width:${Math.min(100, m.latest_accuracy)}%"></div></div>` : ''}
        </div>
      `;
    }).join('');

    // 两级错因分布（无 inline onclick 引号风险，全部用 data-*）
    $('#error-cat-bars').innerHTML = (d.error_cat_stats || []).map((c) => `
      <span class="tag clickable ${c.category === '待归因' ? 'tag-warn' : 'tag-accent'}" data-jump-cat="${esc(c.category)}">
        ${esc(c.category)} <b>${c.count}</b>
      </span>
    `).join('') || '<span class="muted small">暂无错题</span>';

    $('#error-tag-cloud').innerHTML = (d.error_tag_stats || []).map((t) => `
      <span class="tag clickable" data-jump-tag="${esc(t.tag)}">
        ${esc(t.tag)} <b>${t.count}</b>
      </span>
    `).join('');

    // 历次真题走势
    $('#trend-strip').innerHTML = (d.exam_trends || []).map((p) => `
      <div class="trend-cell">
        <div class="trend-val">${p.accuracy}%</div>
        <div class="trend-name" title="${esc(p.title)}">${esc(p.title.replace('省考行测', '').replace('国考行测', '国').replace('20', ''))}</div>
      </div>
    `).join('') || '<div class="muted small">暂无真题走势</div>';

    renderAutoloopStatus(d.autoloop);
  } catch (e) {
    if (e.message !== '登录已过期') toast('加载总览失败：' + e.message);
  }
}

function renderAutoloopStatus(al) {
  const dot = $('#al-dot');
  const txt = $('#al-text');
  if (al && al.online) {
    dot.className = 'dot online';
    txt.textContent = `中台在线 · 等待 ${al.waiting_count || 0}`;
  } else {
    dot.className = 'dot offline';
    txt.textContent = '中台未连接';
  }
  if (!al || !al.online) {
    $('#autoloop-panel').innerHTML = `<div class="al-box"><h4>连接状态</h4><div class="muted small">${esc(al?.reason || '未连接')}</div></div>`;
    return;
  }
  const runsHtml = (al.runs || []).slice(0, 5).map((r) => `
    <div class="al-item">
      <b>#${esc(r.id)} ${esc(r.rule || r.agent)}</b>
      <span class="tag ${String(r.status).includes('done') || r.status === 'ok' ? 'tag-good' : 'tag-accent'}">${esc(r.status || '运行中')}</span>
      <div class="muted small">${esc(r.summary || '')}</div>
    </div>
  `).join('') || '<div class="muted small">暂无近期运行记录</div>';
  const cardsHtml = (al.cards || []).slice(0, 4).map((c) => `
    <div class="al-item">
      <b>${esc(c.title)}</b> <span class="tag tag-warn">${esc(c.status)}</span>
      <div class="muted small">${esc(c.text)}</div>
    </div>
  `).join('') || '<div class="muted small">当前没有待你拍板的卡片</div>';
  $('#autoloop-panel').innerHTML = `
    <div class="al-box"><h4>近期中台轮次</h4>${runsHtml}</div>
    <div class="al-box"><h4>待处理卡片</h4>${cardsHtml}</div>
  `;
}

/* ==================== Tab 2: 知识点与公式库 ==================== */
async function loadFormulas() {
  const mod = $('#formula-module-pills .pill.active')?.dataset.module || '';
  const mastery = $('#formula-mastery-filter').value;
  const q = $('#formula-search').value.trim();
  const params = new URLSearchParams();
  if (mod) params.set('module', mod);
  if (mastery) params.set('mastery', mastery);
  if (q) params.set('q', q);

  const data = await api('/api/formulas?' + params.toString());
  STATE.formulas = data.formulas || [];
  $('#formula-meta').textContent = `当前筛选共 ${STATE.formulas.length} 张卡片`;
  renderFormulas();
}

function renderFormulas() {
  const blind = $('#toggle-blind-mode').checked;
  const grid = $('#formula-grid');
  if (!STATE.formulas.length) {
    grid.innerHTML = '<div class="card muted">没有匹配的知识点卡，试试清空筛选条件。</div>';
    return;
  }
  grid.innerHTML = STATE.formulas.map((f) => `
    <article class="formula-card ${esc(f.mastery)}">
      <div class="formula-head">
        <div>
          <span class="tag tag-accent">${esc(f.module)}</span>
          <span class="tag">${esc(f.category)}</span>
          <div class="formula-title">${esc(f.title)}</div>
        </div>
        <span class="muted small">${'★'.repeat(f.priority || 3)}</span>
      </div>
      <div class="blind-wrap ${blind ? 'blurred' : ''}" data-unblur="1">
        <div class="formula-expr">${esc(f.expression)}</div>
        ${f.mnemonic ? `<div class="formula-row" style="margin-top:8px"><b>口诀：</b>${esc(f.mnemonic)}</div>` : ''}
      </div>
      ${f.signal_words ? `<div class="formula-row"><b>信号词：</b>${esc(f.signal_words)}</div>` : ''}
      ${f.pitfalls ? `<div class="formula-row pitfall"><b>避坑：</b>${esc(f.pitfalls)}</div>` : ''}
      ${f.example ? `<div class="formula-row muted"><b>例：</b>${esc(f.example)}</div>` : ''}
      <div class="formula-foot">
        <div class="btn-group">
          <button class="btn btn-xs ${f.mastery === 'unseen' ? 'btn-primary' : 'btn-outline'}" data-fid="${f.id}" data-mastery="unseen">未掌握</button>
          <button class="btn btn-xs ${f.mastery === 'fuzzy' ? 'btn-warn' : 'btn-outline'}" data-fid="${f.id}" data-mastery="fuzzy">模糊</button>
          <button class="btn btn-xs ${f.mastery === 'mastered' ? 'btn-good' : 'btn-outline'}" data-fid="${f.id}" data-mastery="mastered">已掌握</button>
        </div>
        <button class="btn btn-ghost btn-xs" data-jump-formula-slug="${esc(f.slug)}">关联错题 (${f.wrong_count || 0}) →</button>
      </div>
    </article>
  `).join('');
}

async function setFormulaMastery(id, mastery) {
  await api(`/api/formulas/${id}/mastery`, { method: 'POST', body: JSON.stringify({ mastery }) });
  const f = STATE.formulas.find((x) => x.id === id);
  if (f) f.mastery = mastery;
  renderFormulas();
  toast(mastery === 'mastered' ? '已标记掌握' : mastery === 'fuzzy' ? '已标记模糊' : '已重置');
}

async function showFormulaModal(slug) {
  if (!slug) return;
  const data = await api('/api/formulas?slug=' + encodeURIComponent(slug));
  const f = (data.formulas || [])[0];
  if (!f) return toast('未找到关联知识点卡');
  $('#fv-title').textContent = `${f.module} · ${f.title}`;
  $('#fv-body').innerHTML = `
    <div class="formula-expr">${esc(f.expression)}</div>
    ${f.mnemonic ? `<p style="margin-top:10px"><b>口诀：</b>${esc(f.mnemonic)}</p>` : ''}
    ${f.pitfalls ? `<div class="formula-row pitfall" style="margin-top:8px"><b>避坑：</b>${esc(f.pitfalls)}</div>` : ''}
    ${f.example ? `<p class="muted small" style="margin-top:8px"><b>例：</b>${esc(f.example)}</p>` : ''}
  `;
  openModal('modal-formula-view');
}

/* ==================== Tab 3: 错题归档（含一题一屏 + 键盘快捷键） ==================== */
async function loadWrong() {
  const params = new URLSearchParams({
    status: STATE.wrong.status,
    limit: STATE.wrong.limit,
    offset: STATE.wrong.offset,
  });
  if ($('#wrong-cat-filter').value) params.set('error_category', $('#wrong-cat-filter').value);
  if ($('#wrong-module-filter').value) params.set('module', $('#wrong-module-filter').value);
  if ($('#wrong-search').value.trim()) params.set('q', $('#wrong-search').value.trim());
  if (STATE.wrong.error_tag) params.set('error_tag', STATE.wrong.error_tag);
  if (STATE.wrong.formula_slug) params.set('formula_slug', STATE.wrong.formula_slug);

  const data = await api('/api/wrong?' + params.toString());
  STATE.wrong.total = data.total;
  STATE.wrong.items = data.items || [];
  if (data.error_tree) STATE.errorTree = data.error_tree;
  if (!STATE.formulas.length) {
    try {
      const fd = await api('/api/formulas');
      STATE.formulas = fd.formulas || [];
    } catch (_) {}
  }
  if (STATE.wrong.focusIdx >= STATE.wrong.items.length) STATE.wrong.focusIdx = 0;
  STATE.wrong.qStartAt = Date.now();

  const notes = [];
  if (STATE.wrong.error_tag) notes.push(`二级错因：${esc(STATE.wrong.error_tag)}`);
  if (STATE.wrong.formula_slug) notes.push(`关联卡片：${esc(STATE.wrong.formula_slug)}`);
  $('#wrong-meta').innerHTML = `共 ${data.total} 道错题${notes.length ? ` · ${notes.join(' · ')} <button class="btn btn-ghost btn-xs" id="btn-clear-wrong-extra">清除筛选</button>` : ''}`;

  renderWrongView();
}

function renderWrongView() {
  const list = $('#wrong-list');
  const items = STATE.wrong.items;
  $('#shortcut-bar').classList.toggle('hidden', !STATE.wrong.focusMode);
  $('#btn-toggle-focus').textContent = STATE.wrong.focusMode ? '切回列表视图' : '一题一屏';

  if (!items.length) {
    list.innerHTML = '<div class="card muted">当前筛选下没有错题，换个标签看看吧。</div>';
    $('#wrong-pagination').innerHTML = '';
    return;
  }

  if (STATE.wrong.focusMode) {
    const w = items[STATE.wrong.focusIdx] || items[0];
    startFocusTimerTick();
    list.innerHTML = `
      <div class="focus-nav">
        <button class="btn btn-outline btn-sm" id="btn-focus-prev" ${STATE.wrong.focusIdx <= 0 ? 'disabled' : ''}>← 上一题 (J)</button>
        <span class="muted small">本页第 ${STATE.wrong.focusIdx + 1} / ${items.length} 题 · <span id="focus-timer" class="timer-inline">本题 00:00</span></span>
        <button class="btn btn-outline btn-sm" id="btn-focus-next" ${STATE.wrong.focusIdx >= items.length - 1 ? 'disabled' : ''}>下一题 (K) →</button>
      </div>
      ${renderWrongCard(w, true)}
    `;
    $('#wrong-pagination').innerHTML = '';
  } else {
    list.innerHTML = items.map((w) => renderWrongCard(w, false)).join('');
    renderPagination('wrong-pagination', STATE.wrong.total, STATE.wrong.offset, STATE.wrong.limit, (newOff) => {
      STATE.wrong.offset = newOff;
      loadWrong();
      window.scrollTo({ top: 0, behavior: 'smooth' });
    });
  }
}

function buildTagOptionsHtml(selectedTag) {
  return Object.entries(STATE.errorTree).map(([cat, tags]) =>
    `<optgroup label="${esc(cat)}">${tags.map((t) =>
      `<option value="${esc(t)}" ${t === selectedTag ? 'selected' : ''}>${esc(t)}</option>`
    ).join('')}</optgroup>`
  ).join('');
}

function buildFormulaOptionsHtml(selectedSlug, moduleHint) {
  const list = STATE.formulas || [];
  const primary = list.filter((f) => f.module === moduleHint);
  const rest = list.filter((f) => f.module !== moduleHint);
  const renderOpts = (arr) => arr.map((f) =>
    `<option value="${esc(f.slug)}" ${f.slug === selectedSlug ? 'selected' : ''}>${esc(f.title)}</option>`
  ).join('');
  return `<option value="">未关联卡片</option>` +
    (primary.length ? `<optgroup label="${esc(moduleHint || '本模块')}">${renderOpts(primary)}</optgroup>` : '') +
    (rest.length ? `<optgroup label="其他模块">${renderOpts(rest)}</optgroup>` : '');
}

function renderMaterialBlock(q, labelPrefix) {
  if (!q.material || !String(q.material).startsWith('/images/')) return '';
  return `
    <div class="mat-bar">
      <button class="btn btn-outline btn-xs" data-toggle-mat="${esc(q.id)}">查看本组资料分析材料</button>
      <button class="btn btn-ghost btn-xs" data-zoom-src="${esc(q.material)}" data-zoom-title="${esc(labelPrefix)} 资料材料">放大原图</button>
    </div>
    <div class="mat-preview hidden" id="mat-${esc(q.id)}">
      <img src="${esc(q.material)}" loading="lazy" data-zoom-src="${esc(q.material)}" data-zoom-title="${esc(labelPrefix)} 资料材料" />
    </div>
  `;
}

function renderWrongCard(w, focused) {
  const opts = w.options || {};
  const optHtml = ['A', 'B', 'C', 'D'].filter((k) => opts[k] !== undefined).map((k) => `
    <button class="opt-btn" data-w-opt="${k}" data-wid="${w.id}" data-qid="${w.question_id}" data-correct="${esc(w.correct_answer)}">
      <span class="opt-key">${k}.</span>
      <span>${esc(opts[k] || '（见原题图）')}</span>
    </button>
  `).join('');

  return `
    <article class="q-card ${focused ? 'focused' : ''}" id="wcard-${w.id}">
      <div class="q-head">
        <div class="q-tags">
          <span class="tag tag-accent">${esc(w.paper_title)} #${w.q_num}</span>
          <span class="tag">${esc(w.module)}</span>
          <span class="tag ${w.error_category === '待归因' ? 'tag-warn' : ''}">${esc(w.error_category)} / ${esc(w.error_tag)}</span>
          <span class="tag">错 ${w.wrong_count} 次</span>
          ${w.status === 'mastered' ? '<span class="tag tag-good">已掌握</span>' : `<span class="tag">下次 ${esc(w.next_review_date)}</span>`}
        </div>
        <div class="btn-group">
          <button class="btn btn-ghost btn-xs" data-pdf-id="${w.question_id}" data-pdf-title="${esc(w.paper_title)} #${w.q_num}">原题PDF</button>
          <button class="btn btn-ghost btn-xs" data-star-id="${w.question_id}">${w.is_starred ? '★ 已藏' : '☆ 收藏'}</button>
          <button class="btn btn-outline btn-xs" data-reveal-wid="${w.id}" data-correct="${esc(w.correct_answer)}">揭晓 (Space)</button>
        </div>
      </div>

      ${renderMaterialBlock({ id: 'w' + w.id, material: w.material }, `${w.paper_title} #${w.q_num}`)}
      <div class="q-stem">${esc(w.stem)}</div>
      ${w.image_path ? `<div class="q-visual"><img src="${esc(w.image_path)}" loading="lazy" data-zoom-src="${esc(w.image_path)}" data-zoom-title="${esc(w.paper_title)} #${w.q_num}" /></div>` : ''}
      <div class="q-options">${optHtml}</div>
      <div id="wans-${w.id}" class="q-result-bar hidden">
        <span>上次误选：<b style="color:var(--bad)">${esc(w.last_user_answer || '无')}</b> ｜ 正确答案：<b style="color:var(--good)">${esc(w.correct_answer)}</b></span>
        <span class="muted small">连续答对：${w.streak_ok || 0}/2（≥7天自动掌握）</span>
      </div>

      ${w.formula_title ? `
        <div class="formula-hint">
          <span><b>关联卡片 · ${esc(w.formula_title)}</b>：${esc(w.formula_mnemonic || w.formula_expr)}</span>
          <button class="btn btn-ghost btn-xs" data-show-formula="${esc(w.formula_slug)}">展开 (F)</button>
        </div>` : ''}

      <div class="wrong-controls">
        <div class="wc-row">
          <span class="muted small">错因：</span>
          <select class="select" data-wtag-id="${w.id}">${buildTagOptionsHtml(w.error_tag)}</select>
          <span class="muted small">关联卡片：</span>
          <select class="select" style="max-width:220px" data-wformula-id="${w.id}">${buildFormulaOptionsHtml(w.formula_slug, w.module)}</select>
        </div>
        <div class="wc-row">
          <input class="input" style="flex:1;min-width:190px" value="${esc(w.trigger_rule || '')}" data-wtrigger-id="${w.id}" placeholder="下次看到___，就___（触发口诀）" />
          <input class="input" style="flex:1;min-width:190px" value="${esc(w.user_note || '')}" data-wnote-id="${w.id}" placeholder="补充笔记 / 坑点（失焦保存）…" />
        </div>
        <div class="wc-row">
          <span class="muted small">回顾自评：</span>
          <button class="btn btn-bad btn-xs" data-rate-wid="${w.id}" data-q="1">1 又错了</button>
          <button class="btn btn-warn btn-xs" data-rate-wid="${w.id}" data-q="3">2 勉强</button>
          <button class="btn btn-outline btn-xs" data-rate-wid="${w.id}" data-q="4">3 会了</button>
          <button class="btn btn-good btn-xs" data-rate-wid="${w.id}" data-q="5">4 秒杀</button>
        </div>
      </div>
    </article>
  `;
}

async function updateWrong(wid, payload) {
  await api(`/api/wrong/${wid}/update`, { method: 'POST', body: JSON.stringify(payload) });
  toast('已保存归档');
}

async function rateWrong(wid, quality) {
  const dur = STATE.wrong.focusMode ? elapsedSec() : 0;
  const res = await api(`/api/wrong/${wid}/review`, {
    method: 'POST',
    body: JSON.stringify({ quality, duration_sec: dur }),
  });
  let msg = res.status === 'mastered'
    ? '已达客观掌握门槛，归入「已掌握」'
    : `已安排下次 ${res.next_review_date}（间隔 ${res.interval_days} 天）`;
  if (res.slow_downgraded) msg += ' · 用时>90s 按「勉强」计';
  toast(msg);
  if (STATE.wrong.focusMode && STATE.wrong.focusIdx < STATE.wrong.items.length - 1) {
    STATE.wrong.focusIdx += 1;
    STATE.wrong.qStartAt = Date.now();
    renderWrongView();
  } else {
    setTimeout(loadWrong, 280);
  }
}

/* ==================== Tab 4: 粉笔导入库 ==================== */
async function loadBank() {
  const params = new URLSearchParams({ limit: STATE.bank.limit, offset: STATE.bank.offset });
  if ($('#bank-paper-filter').value) params.set('paper_id', $('#bank-paper-filter').value);
  if ($('#bank-module-filter').value) params.set('module', $('#bank-module-filter').value);
  if ($('#bank-status-filter').value) params.set('status', $('#bank-status-filter').value);
  if ($('#bank-search').value.trim()) params.set('q', $('#bank-search').value.trim());

  const data = await api('/api/questions?' + params.toString());
  STATE.bank.total = data.total;
  $('#bank-meta').textContent = `共 ${data.total} 题 · 显示 ${data.offset + 1}–${Math.min(data.offset + data.questions.length, data.total)}`;

  const list = $('#bank-list');
  if (!data.questions.length) {
    list.innerHTML = '<div class="card muted">没有符合条件的题目。</div>';
    $('#bank-pagination').innerHTML = '';
    return;
  }

  list.innerHTML = data.questions.map((q) => {
    const opts = q.options || {};
    const badge = q.fenbi_is_correct === 1
      ? '<span class="tag tag-good">粉笔答对</span>'
      : q.fenbi_is_correct === 0
        ? `<span class="tag tag-bad">粉笔答错（选${esc(q.fenbi_user_answer)}/对${esc(q.correct_answer)}）</span>`
        : '<span class="tag">收藏集</span>';
    const optHtml = ['A', 'B', 'C', 'D'].filter((k) => opts[k] !== undefined).map((k) => `
      <div class="opt-btn ${q.correct_answer && k === q.correct_answer ? 'reveal-correct' : ''}" style="cursor:default">
        <span class="opt-key">${k}.</span><span>${esc(opts[k] || '（见原题图）')}</span>
      </div>
    `).join('');
    return `
      <article class="q-card">
        <div class="q-head">
          <div class="q-tags">
            <span class="tag tag-accent">${esc(q.paper_title)} #${q.q_num}</span>
            <span class="tag">${esc(q.module)}</span>
            ${badge}
            ${q.wrong_id ? '<span class="tag tag-warn">已在错题归档</span>' : ''}
          </div>
          <div class="btn-group">
            <button class="btn btn-ghost btn-xs" data-pdf-id="${q.id}" data-pdf-title="${esc(q.paper_title)} #${q.q_num}">原题PDF</button>
            <button class="btn btn-ghost btn-xs" data-star-id="${q.id}">${q.is_starred ? '★ 已藏' : '☆ 收藏'}</button>
            ${!q.wrong_id ? `<button class="btn btn-outline btn-xs" data-add-wrong="${q.id}">+ 收入错题归档</button>` : ''}
          </div>
        </div>
        ${renderMaterialBlock({ id: 'b' + q.id, material: q.material }, `${q.paper_title} #${q.q_num}`)}
        <div class="q-stem">${esc(q.stem)}</div>
        ${q.image_path ? `<div class="q-visual"><img src="${esc(q.image_path)}" loading="lazy" data-zoom-src="${esc(q.image_path)}" data-zoom-title="${esc(q.paper_title)} #${q.q_num}" /></div>` : ''}
        <div class="q-options">${optHtml}</div>
      </article>
    `;
  }).join('');

  renderPagination('bank-pagination', data.total, data.offset, data.limit, (newOff) => {
    STATE.bank.offset = newOff;
    loadBank();
    window.scrollTo({ top: 0, behavior: 'smooth' });
  });
}

/* ==================== Tab 5: 复盘报告 ==================== */
async function loadReviews() {
  if (!STATE.papers.length) {
    const pdata = await api('/api/papers');
    STATE.papers = pdata.papers || [];
    fillPaperSelects();
  }
  const sel = $('#review-paper-select');
  if (sel.value) loadPaperAnalytics(sel.value);

  const data = await api('/api/reviews');
  STATE.reviews = data.reviews || [];
  $('#review-archive-list').innerHTML = STATE.reviews.map((r, idx) => `
    <div class="archive-item ${idx === 0 ? 'active' : ''}" data-rev-idx="${idx}">
      <div class="archive-title">${esc(r.title)}</div>
      <div class="archive-sub">${esc(r.review_type)} · ${esc(r.created_at)}</div>
    </div>
  `).join('') || '<div class="muted">暂无复盘报告</div>';
  if (STATE.reviews.length) openReview(0);
}

async function loadPaperAnalytics(pid) {
  if (!pid) return;
  const data = await api(`/api/papers/${pid}/analytics`);
  if (data.error) { $('#paper-analytics').innerHTML = esc(data.error); return; }
  const alerts = (data.guess_alerts || []).map((a) => `<div class="alert-box">${esc(a)}</div>`).join('');
  const est = data.estimate_score || {};
  const rows = (data.modules || []).map((m) => `
    <tr>
      <td><b>${esc(m.module)}</b></td>
      <td>${m.correct}/${m.answered}</td>
      <td style="font-family:var(--mono);color:${m.accuracy >= m.target ? 'var(--good)' : (m.accuracy >= m.target - 12 ? 'var(--warn)' : 'var(--bad)')}"><b>${m.accuracy}%</b></td>
      <td>${m.target}%</td>
      <td>${m.gap >= 0 ? '+' : ''}${m.gap}pp</td>
      <td style="font-family:var(--mono)">${m.roi_score}</td>
      <td class="muted small">${esc((m.wrong_nums || []).slice(0, 14).join(', ') || '-')}</td>
    </tr>
  `).join('');

  const qd = ['A', 'B', 'C', 'D'].map((k) => `
    <div class="dist-cell">
      <div class="muted small">${k}</div>
      <div><b>选 ${data.quant_user_dist?.[k] || 0}</b></div>
      <div class="muted small">对 ${data.quant_correct_dist?.[k] || 0}</div>
    </div>
  `).join('');

  const segs = (data.segments || []).map((s) => `
    <div class="dist-cell">
      <div class="muted small">${esc(s.label)}</div>
      <div style="font-weight:700;color:${s.accuracy >= 75 ? 'var(--good)' : (s.accuracy >= 60 ? 'var(--warn)' : 'var(--bad)')}">${s.accuracy}%</div>
      <div class="muted small">${s.correct}/${s.answered}</div>
    </div>
  `).join('');

  $('#paper-analytics').innerHTML = `
    ${alerts}
    <p class="small muted" style="margin-bottom:8px">卷面折算参考估分区间：<b style="color:var(--ink);font-family:var(--mono)">${est.low} – ${est.high}</b> 分（实得正确率 ${est.raw_pct}%）</p>
    <div class="md-view">
      <table>
        <thead><tr><th>模块</th><th>正确/作答</th><th>正确率</th><th>目标</th><th>差距</th><th>ROI</th><th>错题号</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>
    </div>
    <div class="grid-2" style="margin-top:12px">
      <div>
        <div class="small muted">题号段正确率（排查后段疲劳塌方）：</div>
        <div class="seg-grid">${segs}</div>
      </div>
      <div>
        <div class="small muted">数量关系选项分布（检测集中蒙题）：</div>
        <div class="dist-grid">${qd}</div>
      </div>
    </div>
  `;
}

function openReview(idx) {
  const r = STATE.reviews[idx];
  if (!r) return;
  $$('.archive-item').forEach((x) => x.classList.toggle('active', Number(x.dataset.revIdx) === idx));
  $('#review-viewer-title').textContent = r.title;
  $('#review-viewer-meta').textContent = r.created_at;
  $('#review-viewer-body').innerHTML = renderMarkdown(r.content_md || r.summary || '');
}

function renderMarkdown(md) {
  const lines = String(md || '').split('\n');
  let html = '';
  let inList = false;
  let inTable = false;
  for (const raw of lines) {
    const line = raw.trim();
    if (!line) {
      if (inList) { html += '</ul>'; inList = false; }
      if (inTable) { html += '</tbody></table>'; inTable = false; }
      continue;
    }
    if (line.startsWith('|')) {
      if (/^\|[\s\-:|]+\|$/.test(line)) continue;
      const cells = line.split('|').slice(1, -1).map((c) => inlineMd(c.trim()));
      if (!inTable) {
        html += '<table><thead><tr>' + cells.map((c) => `<th>${c}</th>`).join('') + '</tr></thead><tbody>';
        inTable = true;
      } else {
        html += '<tr>' + cells.map((c) => `<td>${c}</td>`).join('') + '</tr>';
      }
      continue;
    }
    if (inTable) { html += '</tbody></table>'; inTable = false; }
    if (line.startsWith('### ')) html += `<h3>${inlineMd(line.slice(4))}</h3>`;
    else if (line.startsWith('## ')) html += `<h2>${inlineMd(line.slice(3))}</h2>`;
    else if (line.startsWith('# ')) html += `<h1>${inlineMd(line.slice(2))}</h1>`;
    else if (line.startsWith('> ')) html += `<blockquote>${inlineMd(line.slice(2))}</blockquote>`;
    else if (/^[-*]\s+/.test(line) || /^\d+\.\s+/.test(line)) {
      if (!inList) { html += '<ul>'; inList = true; }
      html += `<li>${inlineMd(line.replace(/^([-*]|\d+\.)\s+/, ''))}</li>`;
    } else {
      if (inList) { html += '</ul>'; inList = false; }
      html += `<p>${inlineMd(line)}</p>`;
    }
  }
  if (inList) html += '</ul>';
  if (inTable) html += '</tbody></table>';
  return html;
}

function inlineMd(s) {
  return esc(s).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/`(.+?)`/g, '<code>$1</code>');
}

/* ==================== 辅助 & 弹窗 ==================== */
function fillPaperSelects() {
  const bankSel = $('#bank-paper-filter');
  const revSel = $('#review-paper-select');
  const curBank = bankSel.value;
  bankSel.innerHTML = '<option value="">全部已导入粉笔试卷/收藏</option>' + STATE.papers.map((p) => {
    const label = p.has_answer_key ? `${p.short_title}（${p.correct_count}/${p.answered_count}）` : `${p.short_title}（${p.question_count}题收藏）`;
    return `<option value="${p.id}">${esc(label)}</option>`;
  }).join('');
  bankSel.value = curBank;

  const exams = STATE.papers.filter((p) => p.source_type === 'exam');
  const curRev = revSel.value;
  revSel.innerHTML = exams.map((p) => `<option value="${p.id}">${esc(p.short_title)}（${p.correct_count}/${p.answered_count}）</option>`).join('');
  if (curRev) revSel.value = curRev;
}

function fillCatSelect() {
  const sel = $('#wrong-cat-filter');
  const cur = sel.value;
  sel.innerHTML = '<option value="">全部一级错因</option>' + Object.keys(STATE.errorTree).map((c) => `<option value="${esc(c)}">${esc(c)}</option>`).join('');
  sel.value = cur;
}

function showImg(url, title) {
  $('#modal-image-src').src = url;
  $('#modal-image-title').textContent = title || '原题预览';
  openModal('modal-image');
}

async function viewPdfPage(qid, title) {
  toast('正在渲染原题 PDF 页面…');
  try {
    const res = await api(`/api/questions/render-page?id=${qid}`);
    showImg(res.url, `${title}（原 PDF 整页）`);
  } catch (e) { toast('渲染失败：' + e.message); }
}

function renderPagination(elId, total, offset, limit, onPage) {
  const pages = Math.max(1, Math.ceil(total / limit));
  const cur = Math.floor(offset / limit) + 1;
  const el = $('#' + elId);
  el.innerHTML = `
    <button class="btn btn-outline btn-sm" ${cur <= 1 ? 'disabled' : ''} id="${elId}-prev">← 上一页</button>
    <span class="muted small">第 ${cur} / ${pages} 页</span>
    <button class="btn btn-outline btn-sm" ${cur >= pages ? 'disabled' : ''} id="${elId}-next">下一页 →</button>
  `;
  if ($('#' + elId + '-prev')) $('#' + elId + '-prev').onclick = () => onPage(Math.max(0, offset - limit));
  if ($('#' + elId + '-next')) $('#' + elId + '-next').onclick = () => onPage(offset + limit);
}

let drillScore = { ok: 0, total: 0 };
function startDrill() {
  const [frac, pct] = BAIHUAFEN[Math.floor(Math.random() * BAIHUAFEN.length)];
  const opts = new Set([frac]);
  while (opts.size < 4) opts.add(BAIHUAFEN[Math.floor(Math.random() * BAIHUAFEN.length)][0]);
  const choices = Array.from(opts).sort(() => Math.random() - 0.5);
  $('#drill-body').innerHTML = `
    <div style="text-align:center;padding:8px 0 18px">
      <div class="muted small">已答对 ${drillScore.ok}/${drillScore.total}</div>
      <div style="font-size:44px;font-weight:800;font-family:var(--mono);color:var(--accent);margin:10px 0">${pct}</div>
      <div class="muted">≈ 哪个分数？（资料分析百化分）</div>
    </div>
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px">
      ${choices.map((c) => `<button class="btn btn-outline" style="padding:14px;font-family:var(--mono);font-size:16px" data-drill-pick="${c}" data-drill-right="${frac}">${c}</button>`).join('')}
    </div>
    <div id="drill-msg" style="text-align:center;margin-top:14px;font-weight:700"></div>
  `;
  openModal('modal-drill');
}

function jumpWrong(opts = {}) {
  STATE.wrong.status = opts.status || 'unmastered';
  STATE.wrong.offset = 0;
  STATE.wrong.error_tag = opts.error_tag || '';
  STATE.wrong.formula_slug = opts.formula_slug || '';
  STATE.wrong.focusIdx = 0;
  $('#wrong-cat-filter').value = opts.error_category || '';
  $('#wrong-module-filter').value = opts.module || '';
  $$('#wrong-status-pills .pill').forEach((p) => p.classList.toggle('active', p.dataset.status === STATE.wrong.status));
  switchTab('wrong');
}

/* ==================== 全局事件委托（彻底杜绝 onclick 引号转义 Bug） ==================== */
function bindDelegation() {
  document.addEventListener('click', async (e) => {
    const t = e.target;
    // Modal backdrop / close
    if (t.matches('[data-close-modal]') && t.classList.contains('modal')) return closeModal(t.dataset.closeModal);
    const closeBtn = t.closest('[data-close-btn]');
    if (closeBtn) return closeModal(closeBtn.dataset.closeBtn);

    const jumpTab = t.closest('[data-jump-tab]');
    if (jumpTab) return switchTab(jumpTab.dataset.jumpTab);

    const jwMod = t.closest('[data-jump-wrong-mod]');
    if (jwMod) return jumpWrong({ status: 'unmastered', module: jwMod.dataset.jumpWrongMod });

    const jfMod = t.closest('[data-jump-formula-mod]');
    if (jfMod) {
      $$('#formula-module-pills .pill').forEach((p) => p.classList.toggle('active', p.dataset.module === jfMod.dataset.jumpFormulaMod));
      return switchTab('knowledge');
    }

    const jCat = t.closest('[data-jump-cat]');
    if (jCat) return jumpWrong({ status: 'unmastered', error_category: jCat.dataset.jumpCat });

    const jTag = t.closest('[data-jump-tag]');
    if (jTag) return jumpWrong({ status: 'unmastered', error_tag: jTag.dataset.jumpTag });

    const jfSlug = t.closest('[data-jump-formula-slug]');
    if (jfSlug) return jumpWrong({ status: 'all', formula_slug: jfSlug.dataset.jumpFormulaSlug });

    const unblur = t.closest('[data-unblur]');
    if (unblur && unblur.classList.contains('blurred')) return unblur.classList.remove('blurred');

    const mBtn = t.closest('[data-fid][data-mastery]');
    if (mBtn) return setFormulaMastery(Number(mBtn.dataset.fid), mBtn.dataset.mastery);

    const showF = t.closest('[data-show-formula]');
    if (showF) return showFormulaModal(showF.dataset.showFormula);

    const pdfBtn = t.closest('[data-pdf-id]');
    if (pdfBtn) return viewPdfPage(Number(pdfBtn.dataset.pdfId), pdfBtn.dataset.pdfTitle);

    const zoomImg = t.closest('[data-zoom-src]');
    if (zoomImg) return showImg(zoomImg.dataset.zoomSrc, zoomImg.dataset.zoomTitle);

    const starBtn = t.closest('[data-star-id]');
    if (starBtn) {
      const r = await api(`/api/questions/${starBtn.dataset.starId}/star`, { method: 'POST' });
      starBtn.textContent = r.is_starred ? '★ 已藏' : '☆ 收藏';
      return;
    }

    const addW = t.closest('[data-add-wrong]');
    if (addW) {
      await api('/api/wrong/add', { method: 'POST', body: JSON.stringify({ question_id: Number(addW.dataset.addWrong) }) });
      addW.outerHTML = '<span class="tag tag-warn">已收入归档</span>';
      toast('已收入错题归档');
      return;
    }

    const toggleMat = t.closest('[data-toggle-mat]');
    if (toggleMat) {
      const box = $('#mat-' + toggleMat.dataset.toggleMat);
      if (box) {
        const hidden = box.classList.toggle('hidden');
        toggleMat.textContent = hidden ? '查看本组资料分析材料' : '收起资料分析材料';
      }
      return;
    }

    const wOpt = t.closest('[data-w-opt]');
    if (wOpt) {
      const wid = Number(wOpt.dataset.wid);
      const qid = Number(wOpt.dataset.qid);
      const chosen = wOpt.dataset.wOpt;
      const correct = wOpt.dataset.correct;
      const card = $('#wcard-' + wid);
      card.querySelectorAll('.opt-btn').forEach((b) => {
        b.classList.remove('chosen-wrong', 'reveal-correct');
        if (b.dataset.wOpt === correct) b.classList.add('reveal-correct');
        if (b.dataset.wOpt === chosen && chosen !== correct) b.classList.add('chosen-wrong');
      });
      $('#wans-' + wid)?.classList.remove('hidden');
      if (qid) {
        api(`/api/questions/${qid}/attempt`, {
          method: 'POST',
          body: JSON.stringify({ user_answer: chosen, duration_sec: STATE.wrong.focusMode ? elapsedSec() : 0, mode: 'wrong_retry' }),
        }).catch(() => {});
      }
      return;
    }

    const revBtn = t.closest('[data-reveal-wid]');
    if (revBtn) {
      const wid = revBtn.dataset.revealWid;
      const correct = revBtn.dataset.correct;
      $('#wans-' + wid)?.classList.toggle('hidden');
      $('#wcard-' + wid)?.querySelectorAll('.opt-btn').forEach((b) => {
        if (b.dataset.wOpt === correct) b.classList.add('reveal-correct');
      });
      return;
    }

    const rateBtn = t.closest('[data-rate-wid]');
    if (rateBtn) return rateWrong(Number(rateBtn.dataset.rateWid), Number(rateBtn.dataset.q));

    const revItem = t.closest('[data-rev-idx]');
    if (revItem) return openReview(Number(revItem.dataset.revIdx));

    const drillBtn = t.closest('[data-drill-pick]');
    if (drillBtn) {
      drillScore.total += 1;
      const ok = drillBtn.dataset.drillPick === drillBtn.dataset.drillRight;
      if (ok) drillScore.ok += 1;
      $('#drill-msg').innerHTML = ok
        ? `<span style="color:var(--good)">正确！${drillBtn.dataset.drillRight}</span>`
        : `<span style="color:var(--bad)">正确答案：${drillBtn.dataset.drillRight}</span>`;
      setTimeout(startDrill, 600);
      return;
    }

    if (t.id === 'btn-clear-wrong-extra') {
      STATE.wrong.error_tag = '';
      STATE.wrong.formula_slug = '';
      return loadWrong();
    }
    if (t.id === 'btn-focus-prev' && STATE.wrong.focusIdx > 0) {
      STATE.wrong.focusIdx -= 1; STATE.wrong.qStartAt = Date.now(); return renderWrongView();
    }
    if (t.id === 'btn-focus-next' && STATE.wrong.focusIdx < STATE.wrong.items.length - 1) {
      STATE.wrong.focusIdx += 1; STATE.wrong.qStartAt = Date.now(); return renderWrongView();
    }
  });

  document.addEventListener('change', (e) => {
    const t = e.target;
    if (t.matches('[data-wtag-id]')) {
      updateWrong(Number(t.dataset.wtagId), { error_tag: t.value });
    }
    if (t.matches('[data-wformula-id]')) {
      updateWrong(Number(t.dataset.wformulaId), { formula_slug: t.value });
    }
  });

  document.addEventListener('blur', (e) => {
    const t = e.target;
    if (t.matches('[data-wnote-id]')) {
      updateWrong(Number(t.dataset.wnoteId), { user_note: t.value });
    }
    if (t.matches('[data-wtrigger-id]')) {
      updateWrong(Number(t.dataset.wtriggerId), { trigger_rule: t.value });
    }
  }, true);

  // 键盘快捷键（仅在一题一屏聚焦错题复盘时生效，且不在输入框中触发）
  document.addEventListener('keydown', (e) => {
    if (STATE.tab !== 'wrong' || !STATE.wrong.focusMode) return;
    if (['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement?.tagName)) return;
    const w = STATE.wrong.items[STATE.wrong.focusIdx];
    if (!w) return;
    const k = e.key.toUpperCase();
    if (['A', 'B', 'C', 'D'].includes(k)) {
      const btn = document.querySelector(`#wcard-${w.id} .opt-btn[data-w-opt="${k}"]`);
      if (btn) btn.click();
    } else if (e.code === 'Space') {
      e.preventDefault();
      document.querySelector(`[data-reveal-wid="${w.id}"]`)?.click();
    } else if (k === '1') rateWrong(w.id, 1);
    else if (k === '2') rateWrong(w.id, 3);
    else if (k === '3') rateWrong(w.id, 4);
    else if (k === '4') rateWrong(w.id, 5);
    else if (k === 'J' && STATE.wrong.focusIdx > 0) {
      STATE.wrong.focusIdx -= 1; STATE.wrong.qStartAt = Date.now(); renderWrongView();
    } else if (k === 'K' && STATE.wrong.focusIdx < STATE.wrong.items.length - 1) {
      STATE.wrong.focusIdx += 1; STATE.wrong.qStartAt = Date.now(); renderWrongView();
    } else if (k === 'F' && w.formula_slug) showFormulaModal(w.formula_slug);
    else if (k === 'S') document.querySelector(`#wcard-${w.id} [data-star-id]`)?.click();
  });
}

async function generateReview(notifyAgent) {
  const pid = $('#review-paper-select').value;
  try {
    const res = await api('/api/reviews/generate', {
      method: 'POST',
      body: JSON.stringify({ paper_id: pid ? Number(pid) : null, notify_autoloop: notifyAgent }),
    });
    toast(notifyAgent ? `已生成 ${res.file} 并派给 agent-autoloop 深化` : `已生成复盘文档：${res.file}`);
    loadReviews();
  } catch (e) { toast('生成失败：' + e.message); }
}

function debounce(fn, ms) {
  let t;
  return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms); };
}

function registerSW() {
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/sw.js', { scope: '/' }).catch(() => {});
  }
}

function init() {
  applyTheme(localStorage.getItem('kg-theme'));
  bindDelegation();
  registerSW();

  $$('.nav-item').forEach((btn) => btn.addEventListener('click', () => switchTab(btn.dataset.tab)));

  $('#formula-module-pills').innerHTML = ['全部', ...ALL_MODULES].map((m, i) =>
    `<button class="pill ${i === 0 ? 'active' : ''}" data-module="${m === '全部' ? '' : m}">${m}</button>`
  ).join('');
  $$('#formula-module-pills .pill').forEach((p) => {
    p.addEventListener('click', () => {
      $$('#formula-module-pills .pill').forEach((x) => x.classList.remove('active'));
      p.classList.add('active');
      loadFormulas();
    });
  });

  ['#bank-module-filter', '#wrong-module-filter'].forEach((sel) => {
    $(sel).innerHTML = '<option value="">全部模块</option>' + XINGCE_MODULES.map((m) => `<option value="${m}">${m}</option>`).join('');
  });
  $('#nf-module').innerHTML = ALL_MODULES.map((m) => `<option value="${m}">${m}</option>`).join('');

  $('#formula-mastery-filter').onchange = loadFormulas;
  $('#formula-search').oninput = debounce(loadFormulas, 220);
  $('#toggle-blind-mode').onchange = renderFormulas;

  ['#bank-paper-filter', '#bank-module-filter', '#bank-status-filter'].forEach((s) => {
    $(s).onchange = () => { STATE.bank.offset = 0; loadBank(); };
  });
  $('#bank-search').oninput = debounce(() => { STATE.bank.offset = 0; loadBank(); }, 250);

  $$('#wrong-status-pills .pill').forEach((p) => {
    p.addEventListener('click', () => {
      $$('#wrong-status-pills .pill').forEach((x) => x.classList.remove('active'));
      p.classList.add('active');
      STATE.wrong.status = p.dataset.status;
      STATE.wrong.offset = 0;
      loadWrong();
    });
  });
  ['#wrong-cat-filter', '#wrong-module-filter'].forEach((s) => {
    $(s).onchange = () => { STATE.wrong.error_tag = ''; STATE.wrong.offset = 0; loadWrong(); };
  });
  $('#wrong-search').oninput = debounce(() => { STATE.wrong.offset = 0; loadWrong(); }, 250);
  $('#btn-toggle-focus').onclick = () => {
    STATE.wrong.focusMode = !STATE.wrong.focusMode;
    STATE.wrong.focusIdx = 0;
    STATE.wrong.qStartAt = Date.now();
    renderWrongView();
  };

  $('#btn-theme-toggle').onclick = toggleTheme;
  $('#btn-quick-drill').onclick = startDrill;
  $('#btn-focus-untagged').onclick = () => jumpWrong({ status: 'untagged' });
  $('#btn-add-formula').onclick = () => openModal('modal-formula');
  $('#btn-formula-game').onclick = () => {
    if (!window.KaogongMatchGame) return toast('配对闯关脚本未加载');
    const onRateFormula = async (id, mastery) => {
      await setFormulaMastery(id, mastery);
      await loadFormulas();
    };
    window.KaogongMatchGame.open({ formulas: STATE.formulas || [], onRateFormula });
  };
  $('#btn-open-import').onclick = () => openModal('modal-import');
  if ($('#btn-open-import-bank')) $('#btn-open-import-bank').onclick = () => openModal('modal-import');

  $('#btn-save-formula').onclick = async () => {
    try {
      await api('/api/formulas', {
        method: 'POST',
        body: JSON.stringify({
          module: $('#nf-module').value,
          category: $('#nf-category').value,
          title: $('#nf-title').value,
          expression: $('#nf-expr').value,
          mnemonic: $('#nf-mnemonic').value,
          pitfalls: $('#nf-pitfalls').value,
        }),
      });
      closeModal('modal-formula');
      toast('已保存知识点卡片');
      loadFormulas();
    } catch (e) { toast('保存失败：' + e.message); }
  };

  $('#btn-do-import').onclick = async () => {
    const file = $('#import-pdf-input').files[0];
    if (!file) return toast('请先选择 PDF 文件');
    const btn = $('#btn-do-import');
    btn.disabled = true; btn.textContent = '解析中…';
    try {
      const b64 = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = reject;
        reader.readAsDataURL(file);
      });
      const res = await api('/api/import/pdf', {
        method: 'POST',
        body: JSON.stringify({ filename: file.name, content_base64: b64 }),
      });
      const box = $('#import-result');
      box.classList.remove('hidden');
      box.textContent = `导入成功！${res.short_title}：共 ${res.questions} 题，新增错题 ${res.wrong_added} 道。`;
      loadDashboard();
    } catch (e) { toast('导入失败：' + e.message); }
    finally { btn.disabled = false; btn.textContent = '开始解析导入'; }
  };

  $('#review-paper-select').onchange = (e) => loadPaperAnalytics(e.target.value);
  $('#btn-gen-paper-review').onclick = () => generateReview(false);
  $('#btn-gen-paper-agent').onclick = () => generateReview(true);

  $('#btn-backup-db').onclick = async () => {
    try {
      const r = await api('/api/backup', { method: 'POST' });
      toast(`备份完成：${r.file} (${r.size_kb} KB)`);
    } catch (e) { toast('备份失败：' + e.message); }
  };
  $('#btn-al-review').onclick = () => generateReview(true);
  $('#btn-al-weekly').onclick = async () => {
    const r = await api('/api/autoloop/run', {
      method: 'POST',
      body: JSON.stringify({ rule: '每周考公弱项复盘', subject: 'manual', reason: '手动触发浙江省考 A 类周度复盘总结' }),
    });
    toast(r.ok ? `已触发周度总结：${r.stdout || 'ok'}` : `触发失败：${r.stderr}`);
    setTimeout(loadDashboard, 1200);
  };

  if ($('#wrong-module-filter') && $('#btn-redo-sheet')) {
    const syncRedoHref = () => {
      const m = $('#wrong-module-filter').value;
      $('#btn-redo-sheet').href = m ? `/api/wrong/redo-sheet?module=${encodeURIComponent(m)}` : '/api/wrong/redo-sheet';
    };
    $('#wrong-module-filter').addEventListener('change', syncRedoHref);
  }

  if ($('#btn-grade-shenlun')) {
    $('#btn-grade-shenlun').onclick = submitShenlunGrade;
  }

  loadDashboard();
}

/* ==================== 申论采分点 AI 批改 ==================== */
function renderShenlunResult(res) {
  const badge = $('#sl-score-badge');
  if (badge) badge.textContent = `${res.score ?? 0} / ${res.max_score ?? 20} 分`;
  const hitHtml = (res.points_hit || []).map((p) =>
    `<li><strong>✓ ${esc(p.point)}</strong> (+${esc(p.score_got ?? '')}分)${p.comment ? ` · <span class="muted">${esc(p.comment)}</span>` : ''}</li>`
  ).join('') || '<li class="muted">暂无记录</li>';
  const missHtml = (res.points_missed || []).map((p) =>
    `<li><strong>✗ ${esc(p.point)}</strong> (-${esc(p.score_lost ?? '')}分)${p.fix ? ` · 补写：${esc(p.fix)}` : ''}</li>`
  ).join('') || '<li class="muted">未发现明显漏点</li>';
  const kwHtml = (res.missing_keywords || []).map((k) => `<span class="tag tag-accent">${esc(k)}</span>`).join(' ') || '<span class="muted">无</span>';
  const rwHtml = (res.formal_rewrites || []).map((r) =>
    `<div style="padding:8px 10px;border-radius:8px;background:var(--surface-2,rgba(127,127,127,.08));margin-bottom:6px;font-size:13px;">
      <div class="muted">原句：${esc(r.before)}</div>
      <div><strong>规范词：</strong>${esc(r.after)}</div>
    </div>`
  ).join('') || '<p class="muted small">表达较规范，无须大幅改写。</p>';
  $('#sl-result-body').innerHTML = `
    ${res.overall_advice ? `<div style="padding:10px 12px;border-radius:8px;background:var(--surface-2,rgba(127,127,127,.08));margin-bottom:12px;"><strong>总评建议：</strong>${esc(res.overall_advice)}</div>` : ''}
    ${res.ocr_text ? `<details style="margin-bottom:10px;"><summary class="muted small" style="cursor:pointer;">查看手写图 OCR 识别原文</summary><pre style="white-space:pre-wrap;font-size:12.5px;">${esc(res.ocr_text)}</pre></details>` : ''}
    <h4 style="margin:8px 0 4px;">已命中采分点</h4><ul style="margin:0 0 10px;padding-left:18px;font-size:13.5px;">${hitHtml}</ul>
    <h4 style="margin:8px 0 4px;">漏掉 / 待完善采分点</h4><ul style="margin:0 0 10px;padding-left:18px;font-size:13.5px;">${missHtml}</ul>
    <h4 style="margin:8px 0 6px;">高频漏掉关键词</h4><div style="margin-bottom:10px;display:flex;gap:6px;flex-wrap:wrap;">${kwHtml}</div>
    <h4 style="margin:8px 0 6px;">公文规范词改写</h4>${rwHtml}
  `;
}

async function loadShenlunHistory() {
  try {
    const data = await api('/api/shenlun');
    const items = data.items || [];
    $('#sl-history-meta').textContent = `共 ${items.length} 条记录`;
    $('#sl-history-list').innerHTML = items.length
      ? items.map((it, idx) => `
          <div class="archive-item" data-sl-idx="${idx}" style="cursor:pointer;">
            <div><strong>[${esc(it.question_type)}] ${esc(it.question_title)}</strong></div>
            <div class="muted small">${esc(it.created_at)} · 得分 <strong>${it.score}/${it.max_score}</strong></div>
          </div>`).join('')
      : '<p class="muted small">还没有申论批改记录，粘贴作答或上传照片即可开始。</p>';
    $$('[data-sl-idx]').forEach((el) => {
      el.onclick = () => {
        const it = items[Number(el.dataset.slIdx)];
        if (it && it.result) renderShenlunResult(it.result);
      };
    });
  } catch (e) { toast('加载申论记录失败：' + e.message); }
}

async function submitShenlunGrade() {
  const btn = $('#btn-grade-shenlun');
  const file = $('#sl-image').files[0];
  let imageDataUrl = '';
  if (file) {
    imageDataUrl = await new Promise((resolve, reject) => {
      const r = new FileReader();
      r.onload = () => resolve(r.result);
      r.onerror = reject;
      r.readAsDataURL(file);
    });
  }
  const userAns = $('#sl-answer').value.trim();
  if (!userAns && !imageDataUrl) return toast('请先粘贴申论作答或上传手写照片');
  btn.disabled = true; btn.textContent = 'AI 阅卷批改中…';
  try {
    const resp = await api('/api/shenlun/grade', {
      method: 'POST',
      body: JSON.stringify({
        question_type: $('#sl-type').value,
        max_score: Number($('#sl-max').value) || 20,
        question_title: $('#sl-title').value.trim() || '浙江省考 A 类申论作答',
        ref_points: $('#sl-ref').value.trim(),
        user_answer: userAns,
        image_data_url: imageDataUrl,
      }),
    });
    renderShenlunResult(resp.result);
    toast('批改完成并已归档！');
    loadShenlunHistory();
  } catch (e) {
    toast('批改失败：' + e.message);
  } finally {
    btn.disabled = false; btn.textContent = 'AI 采分点批改';
  }
}

document.addEventListener('DOMContentLoaded', init);
