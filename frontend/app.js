/* 公考闭环 · 粉笔错题公式复盘台 Frontend */

const STATE = {
  tab: 'today',
  dashboard: null,
  papers: [],
  formulas: [],
  bank: { offset: 0, limit: 20, total: 0 },
  wrong: { offset: 0, limit: 20, total: 0, status: 'due' },
  timerSec: 0,
  timerHandle: null,
  reviews: [],
};

const MODULES = ['政治理论', '常识判断', '言语理解与表达', '数量关系', '判断推理', '资料分析'];
const ERROR_TAGS = [
  '概念/公式盲区', '口径/审题失误', '计算粗心', '时间不够/蒙题',
  '排他验证缺失', '时政/法律记忆缺口', '陷阱选项诱导', '待归因',
];

const TAB_META = {
  today: ['今日工作台', '不用想今天学什么，按下面 3 步走就行。'],
  formulas: ['基本公式速查 & 背诵卡', '遮挡背诵、掌握度标记，点「关联错题」直达粉笔原题。'],
  bank: ['粉笔题库', '含历年浙江/国考真题（带你的答案）与收藏精选，内置 2 分钟止损计时器。'],
  wrong: ['错题集 & 艾宾浩斯复习', '先重做再看答案；按 SM-2 节奏自动安排 1→3→7→15 天复查。'],
  reviews: ['复盘中心', '单卷自动诊断 + 2026 浙江 B 深度复盘 + Agent 自动生成报告。'],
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

async function api(url, opts = {}) {
  const res = await fetch(url, {
    headers: { 'Content-Type': 'application/json' },
    ...opts,
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

function openModal(id) { $('#' + id).classList.remove('hidden'); }
function closeModal(id) { $('#' + id).classList.add('hidden'); }

function switchTab(tab) {
  STATE.tab = tab;
  $$('.nav-item').forEach((b) => b.classList.toggle('active', b.dataset.tab === tab));
  $$('.tab-panel').forEach((p) => p.classList.toggle('active', p.id === `tab-${tab}`));
  const [title, sub] = TAB_META[tab] || ['', ''];
  $('#page-title').textContent = title;
  $('#page-sub').textContent = sub;

  if (tab === 'today') loadDashboard();
  if (tab === 'formulas') loadFormulas();
  if (tab === 'bank') { startTimer(); loadBank(); }
  if (tab === 'wrong') loadWrong();
  if (tab === 'reviews') loadReviews();
}

/* ==================== 计时器（2分钟止损） ==================== */
function startTimer() {
  if (STATE.timerHandle) return;
  STATE.timerHandle = setInterval(() => {
    if (STATE.tab !== 'bank') return;
    STATE.timerSec += 1;
    renderTimer();
  }, 1000);
}

function resetTimer() {
  STATE.timerSec = 0;
  renderTimer();
}

function renderTimer() {
  const s = STATE.timerSec;
  const mm = String(Math.floor(s / 60)).padStart(2, '0');
  const ss = String(s % 60).padStart(2, '0');
  $('#timer-display').textContent = `${mm}:${ss}`;
  const chip = $('#practice-timer');
  chip.classList.toggle('warn', s >= 90 && s < 120);
  chip.classList.toggle('danger', s >= 120);
}

/* ==================== Tab 1: 今日工作台 ==================== */
async function loadDashboard() {
  try {
    const d = await api('/api/dashboard');
    STATE.dashboard = d;
    STATE.papers = d.papers || [];
    fillPaperSelects();

    const ov = d.overview;
    $('#nav-due-badge').textContent = ov.wrong_due;
    $('#focus-module-tag').textContent = `最急需补强：${ov.focus_module}`;
    $('#latest-paper-label').textContent = ov.latest_paper_title ? `蓝点=${ov.latest_paper_title} ｜ 竖线=目标` : '';

    $('#kpi-grid').innerHTML = `
      <div class="kpi">
        <div class="kpi-label">今日到期错题</div>
        <div class="kpi-val ${ov.wrong_due > 0 ? 'bad' : 'good'}">${ov.wrong_due}</div>
        <div class="kpi-sub">未掌握 ${ov.wrong_active} · 已掌握 ${ov.wrong_mastered}</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">粉笔历史正确率</div>
        <div class="kpi-val accent">${ov.history_accuracy}%</div>
        <div class="kpi-sub">已判分 ${ov.history_answered} 题 · 总库 ${ov.total_questions} 题</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">公式卡掌握度</div>
        <div class="kpi-val good">${ov.formula_mastered}/${ov.formula_total}</div>
        <div class="kpi-sub">模糊待巩固 ${ov.formula_fuzzy} 张</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">今日练习打卡</div>
        <div class="kpi-val">${ov.today_attempts}</div>
        <div class="kpi-sub">${ov.exam_paper_count} 套真题/模考 · ${ov.paper_count - ov.exam_paper_count} 套收藏</div>
      </div>
    `;

    $('#daily-steps').innerHTML = `
      <div class="step-box">
        <span class="step-num">1</span>
        <div class="step-title">先清 10 道到期错题</div>
        <div class="step-desc">目前有 ${ov.wrong_due} 道到期。先自己重做，再标错误归因，用 SM-2 打分排期。</div>
        <button class="btn btn-primary btn-sm" onclick="jumpWrongStatus('due')">去清错题 →</button>
      </div>
      <div class="step-box">
        <span class="step-num">2</span>
        <div class="step-title">遮挡背 3 张高优公式</div>
        <div class="step-desc">重点背「资料定义式、百化分、逻辑填空排他验证」，配合 1 分钟速算热身。</div>
        <button class="btn btn-outline btn-sm" onclick="switchTab('formulas')">去背公式 →</button>
      </div>
      <div class="step-box">
        <span class="step-num">3</span>
        <div class="step-title">限时练「${esc(ov.focus_module)}」</div>
        <div class="step-desc">打开题库 2 分钟止损计时器，专门练你当前与目标线差距最大的模块。</div>
        <button class="btn btn-outline btn-sm" onclick="jumpBankModule('${esc(ov.focus_module)}')">去刷题 →</button>
      </div>
    `;

    // 六模块条形图
    $('#module-bars').innerHTML = d.module_stats.map((m) => {
      const cls = m.accuracy >= m.target ? 'good' : (m.accuracy >= m.target - 12 ? 'warn' : 'bad');
      const latestDot = m.latest_accuracy !== null
        ? `<div class="bar-latest" style="left:${Math.min(100, m.latest_accuracy)}%" title="最新卷：${m.latest_accuracy}%"></div>`
        : '';
      return `
        <div class="bar-row">
          <div class="bar-top">
            <span class="bar-name">${esc(m.module)}</span>
            <span class="bar-nums">${m.accuracy}%（对${m.correct}/${m.answered}）· 目标${m.target}% · ${m.gap >= 0 ? '+' : ''}${m.gap}pp</span>
          </div>
          <div class="bar-track">
            <div class="bar-fill ${cls}" style="width:${Math.min(100, m.accuracy)}%"></div>
            <div class="bar-target" style="left:${Math.min(100, m.target)}%"></div>
            ${latestDot}
          </div>
        </div>
      `;
    }).join('');

    // 错因分布
    $('#error-tag-cloud').innerHTML = (d.error_tag_stats || []).map((t) => `
      <span class="tag clickable ${t.count >= 30 ? 'tag-bad' : 'tag-warn'}" onclick="jumpWrongTag('${esc(t.tag)}')">
        ${esc(t.tag)} <b>${t.count}</b>
      </span>
    `).join('') || '<span class="muted">暂无错题</span>';

    renderAutoloopStatus(d.autoloop);
  } catch (e) {
    toast('加载工作台失败：' + e.message);
  }
}

function renderAutoloopStatus(al) {
  const dot = $('#al-dot');
  const txt = $('#al-text');
  if (al && al.online) {
    dot.className = 'dot online';
    txt.textContent = `中台在线 · 等待卡片 ${al.waiting_count || 0}`;
  } else {
    dot.className = 'dot offline';
    txt.textContent = '中台未连接';
  }

  if (!al || !al.online) {
    $('#autoloop-panel').innerHTML = `<div class="al-box"><h4>连接状态</h4><div class="muted">${esc(al?.reason || '未连接')}</div></div>`;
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
      <b>${esc(c.title)}</b>
      <span class="tag tag-warn">${esc(c.status)}</span>
      <div class="muted small">${esc(c.text)}</div>
    </div>
  `).join('') || '<div class="muted small">当前没有待你拍板的卡片 👍</div>';

  $('#autoloop-panel').innerHTML = `
    <div class="al-box"><h4>近期中台轮次（${al.hub_url}）</h4>${runsHtml}</div>
    <div class="al-box"><h4>待处理卡片</h4>${cardsHtml}</div>
  `;
}

function jumpWrongStatus(st) {
  STATE.wrong.status = st;
  STATE.wrong.offset = 0;
  $$('#wrong-status-pills .pill').forEach((p) => p.classList.toggle('active', p.dataset.status === st));
  switchTab('wrong');
}

function jumpWrongTag(tag) {
  STATE.wrong.status = 'all';
  STATE.wrong.offset = 0;
  $$('#wrong-status-pills .pill').forEach((p) => p.classList.toggle('active', p.dataset.status === 'all'));
  $('#wrong-tag-filter').value = tag;
  switchTab('wrong');
}

function jumpBankModule(mod) {
  $('#bank-module-filter').value = mod;
  STATE.bank.offset = 0;
  switchTab('bank');
}

function jumpWrongFormula(slug) {
  STATE.wrong.status = 'all';
  STATE.wrong.offset = 0;
  STATE.wrong.formula_slug = slug;
  $$('#wrong-status-pills .pill').forEach((p) => p.classList.toggle('active', p.dataset.status === 'all'));
  switchTab('wrong');
}

/* ==================== Tab 2: 基本公式 ==================== */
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
  renderFormulas();
}

function renderFormulas() {
  const blind = $('#toggle-blind-mode').checked;
  const grid = $('#formula-grid');
  if (!STATE.formulas.length) {
    grid.innerHTML = '<div class="card muted">没有匹配的公式卡，试试清空筛选条件。</div>';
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
      <div class="blind-wrap ${blind ? 'blurred' : ''}" onclick="this.classList.remove('blurred')">
        <div class="formula-expr">${esc(f.expression)}</div>
        ${f.mnemonic ? `<div class="formula-row" style="margin-top:8px"><b>口诀：</b>${esc(f.mnemonic)}</div>` : ''}
      </div>
      ${f.signal_words ? `<div class="formula-row"><b>信号词：</b>${esc(f.signal_words)}</div>` : ''}
      ${f.pitfalls ? `<div class="formula-row pitfall"><b>避坑：</b>${esc(f.pitfalls)}</div>` : ''}
      ${f.example ? `<div class="formula-row muted"><b>例：</b>${esc(f.example)}</div>` : ''}
      <div class="formula-foot">
        <div class="btn-group">
          <button class="btn btn-xs ${f.mastery === 'unseen' ? 'btn-primary' : 'btn-outline'}" onclick="setFormulaMastery(${f.id}, 'unseen')">未背</button>
          <button class="btn btn-xs ${f.mastery === 'fuzzy' ? 'btn-warn' : 'btn-outline'}" onclick="setFormulaMastery(${f.id}, 'fuzzy')">模糊</button>
          <button class="btn btn-xs ${f.mastery === 'mastered' ? 'btn-good' : 'btn-outline'}" onclick="setFormulaMastery(${f.id}, 'mastered')">熟练</button>
        </div>
        <button class="btn btn-ghost btn-xs" onclick="jumpWrongFormula('${esc(f.slug)}')">关联错题 (${f.wrong_count || 0}) →</button>
      </div>
    </article>
  `).join('');
}

async function setFormulaMastery(id, mastery) {
  await api(`/api/formulas/${id}/mastery`, {
    method: 'POST',
    body: JSON.stringify({ mastery }),
  });
  const f = STATE.formulas.find((x) => x.id === id);
  if (f) f.mastery = mastery;
  renderFormulas();
  toast(mastery === 'mastered' ? '已标记熟练！' : mastery === 'fuzzy' ? '已标记模糊，记得回头复背' : '已重置为未背');
}

/* ==================== Tab 3: 粉笔题库 ==================== */
async function loadBank() {
  const params = new URLSearchParams({
    limit: STATE.bank.limit,
    offset: STATE.bank.offset,
  });
  if ($('#bank-paper-filter').value) params.set('paper_id', $('#bank-paper-filter').value);
  if ($('#bank-module-filter').value) params.set('module', $('#bank-module-filter').value);
  if ($('#bank-status-filter').value) params.set('status', $('#bank-status-filter').value);
  if ($('#bank-search').value.trim()) params.set('q', $('#bank-search').value.trim());

  const data = await api('/api/questions?' + params.toString());
  STATE.bank.total = data.total;
  $('#bank-meta').textContent = `共 ${data.total} 题 · 当前第 ${data.offset + 1}–${Math.min(data.offset + data.questions.length, data.total)} 题`;

  const list = $('#bank-list');
  if (!data.questions.length) {
    list.innerHTML = '<div class="card muted">没有符合筛选条件的题目。</div>';
    $('#bank-pagination').innerHTML = '';
    return;
  }

  list.innerHTML = data.questions.map((q) => renderBankCard(q)).join('');
  renderPagination('bank-pagination', data.total, data.offset, data.limit, (newOff) => {
    STATE.bank.offset = newOff;
    loadBank();
    window.scrollTo({ top: 0, behavior: 'smooth' });
  });
}

function renderBankCard(q) {
  const opts = q.options || {};
  const badge = q.fenbi_is_correct === 1
    ? '<span class="tag tag-good">粉笔答对</span>'
    : q.fenbi_is_correct === 0
      ? `<span class="tag tag-bad">粉笔答错（选${esc(q.fenbi_user_answer)}/对${esc(q.correct_answer)}）</span>`
      : '<span class="tag">无预设答案（收藏集）</span>';

  const optHtml = ['A', 'B', 'C', 'D'].filter((k) => opts[k] !== undefined).map((k) => `
    <button class="opt-btn" data-qid="${q.id}" data-key="${k}" onclick="submitAttempt(this, ${q.id}, '${k}', '${esc(q.correct_answer)}')">
      <span class="opt-key">${k}.</span>
      <span>${esc(opts[k] || '（见原题图）')}</span>
    </button>
  `).join('');

  return `
    <article class="q-card" id="qcard-${q.id}">
      <div class="q-head">
        <div class="q-tags">
          <span class="tag tag-accent">${esc(q.paper_title)} #${q.q_num}</span>
          <span class="tag">${esc(q.module)}</span>
          ${badge}
          ${q.has_visual ? '<span class="tag tag-warn">含图/公式</span>' : ''}
        </div>
        <div class="btn-group">
          <button class="btn btn-ghost btn-xs" onclick="viewPdfPage(${q.id}, '${esc(q.paper_title)} #${q.q_num}')">📄 原题PDF页</button>
          <button class="btn btn-ghost btn-xs" onclick="toggleStar(${q.id}, this)">${q.is_starred ? '★ 已收藏' : '☆ 收藏'}</button>
        </div>
      </div>
      <div class="q-stem">${esc(q.stem)}</div>
      ${q.image_path ? `<div class="q-visual"><img src="${esc(q.image_path)}" loading="lazy" onclick="showImg('${esc(q.image_path)}', '${esc(q.paper_title)} #${q.q_num}')" /></div>` : ''}
      <div class="q-options">${optHtml}</div>
      <div id="qres-${q.id}"></div>
      ${!q.correct_answer ? `
        <div class="wc-row">
          <span class="muted small">做完自评：</span>
          <button class="btn btn-good btn-xs" onclick="manualMark(${q.id}, true)">✓ 我做对了</button>
          <button class="btn btn-bad btn-xs" onclick="manualMark(${q.id}, false)">✕ 做错了（收进错题集）</button>
        </div>
      ` : ''}
    </article>
  `;
}

async function submitAttempt(btn, qid, chosen, correctAns) {
  const card = $('#qcard-' + qid);
  const res = await api(`/api/questions/${qid}/attempt`, {
    method: 'POST',
    body: JSON.stringify({ user_answer: chosen, duration_sec: STATE.timerSec, mode: 'practice' }),
  });
  card.querySelectorAll('.opt-btn').forEach((b) => {
    b.classList.remove('chosen-correct', 'chosen-wrong', 'reveal-correct');
    if (b.dataset.key === res.correct_answer) b.classList.add('reveal-correct');
    if (b.dataset.key === chosen && res.is_correct === 0) b.classList.add('chosen-wrong');
  });
  const bar = $('#qres-' + qid);
  if (res.is_correct === 1) {
    bar.innerHTML = `<div class="q-result-bar"><span><b style="color:var(--good)">✓ 回答正确！</b> 用时 ${STATE.timerSec}s</span></div>`;
  } else if (res.is_correct === 0) {
    bar.innerHTML = `<div class="q-result-bar"><span><b style="color:var(--bad)">✕ 答错了</b>（选 ${chosen}，正确 ${res.correct_answer}）· 已自动加入错题集，用时 ${STATE.timerSec}s</span><button class="btn btn-ghost btn-xs" onclick="jumpWrongStatus('due')">去归因 →</button></div>`;
  } else {
    bar.innerHTML = `<div class="q-result-bar"><span>已记录选择 <b>${chosen}</b>（此题为收藏集，无自动判分，请对照原解析自评）。</span></div>`;
  }
  resetTimer();
}

async function manualMark(qid, ok) {
  await api(`/api/questions/${qid}/attempt`, {
    method: 'POST',
    body: JSON.stringify({ manual_correct: ok, duration_sec: STATE.timerSec, mode: 'practice' }),
  });
  toast(ok ? '已记录做对！' : '已收进错题集（今日到期）！');
  resetTimer();
}

async function toggleStar(qid, btn) {
  const res = await api(`/api/questions/${qid}/star`, { method: 'POST' });
  btn.textContent = res.is_starred ? '★ 已收藏' : '☆ 收藏';
}

/* ==================== Tab 4: 错题集 (SM-2) ==================== */
async function loadWrong() {
  const params = new URLSearchParams({
    status: STATE.wrong.status,
    limit: STATE.wrong.limit,
    offset: STATE.wrong.offset,
  });
  if ($('#wrong-module-filter').value) params.set('module', $('#wrong-module-filter').value);
  if ($('#wrong-tag-filter').value) params.set('error_tag', $('#wrong-tag-filter').value);
  if ($('#wrong-search').value.trim()) params.set('q', $('#wrong-search').value.trim());
  if (STATE.wrong.formula_slug) {
    params.set('formula_slug', STATE.wrong.formula_slug);
  }

  const data = await api('/api/wrong?' + params.toString());
  STATE.wrong.total = data.total;
  const fNote = STATE.wrong.formula_slug ? ` · 筛选公式: ${STATE.wrong.formula_slug} <button class="btn btn-ghost btn-xs" onclick="STATE.wrong.formula_slug='';loadWrong()">清除</button>` : '';
  $('#wrong-meta').innerHTML = `共 ${data.total} 道错题${fNote}`;

  const list = $('#wrong-list');
  if (!data.items.length) {
    list.innerHTML = '<div class="card muted">太棒了！当前筛选下没有待复习错题。</div>';
    $('#wrong-pagination').innerHTML = '';
    return;
  }

  list.innerHTML = data.items.map((w) => renderWrongCard(w)).join('');
  renderPagination('wrong-pagination', data.total, data.offset, data.limit, (newOff) => {
    STATE.wrong.offset = newOff;
    loadWrong();
    window.scrollTo({ top: 0, behavior: 'smooth' });
  });
}

function renderWrongCard(w) {
  const opts = w.options || {};
  const tagOpts = ERROR_TAGS.map((t) => `<option value="${esc(t)}" ${w.error_tag === t ? 'selected' : ''}>${esc(t)}</option>`).join('');
  const optHtml = ['A', 'B', 'C', 'D'].filter((k) => opts[k] !== undefined).map((k) => `
    <button class="opt-btn" data-key="${k}" onclick="revealWrongOpt(this, ${w.id}, '${k}', '${esc(w.correct_answer)}')">
      <span class="opt-key">${k}.</span>
      <span>${esc(opts[k] || '（见原题图）')}</span>
    </button>
  `).join('');

  return `
    <article class="q-card" id="wcard-${w.id}">
      <div class="q-head">
        <div class="q-tags">
          <span class="tag tag-accent">${esc(w.paper_title)} #${w.q_num}</span>
          <span class="tag">${esc(w.module)}</span>
          <span class="tag tag-bad">错 ${w.wrong_count} 次</span>
          <span class="tag">下次复查：${esc(w.next_review_date)}</span>
          ${w.status === 'mastered' ? '<span class="tag tag-good">已掌握</span>' : ''}
        </div>
        <div class="btn-group">
          <button class="btn btn-ghost btn-xs" onclick="viewPdfPage(${w.question_id}, '${esc(w.paper_title)} #${w.q_num}')">📄 原题PDF页</button>
          <button class="btn btn-outline btn-xs" onclick="toggleRevealWrong(${w.id}, '${esc(w.correct_answer)}')">看答案</button>
        </div>
      </div>

      <div class="q-stem">${esc(w.stem)}</div>
      ${w.image_path ? `<div class="q-visual"><img src="${esc(w.image_path)}" loading="lazy" onclick="showImg('${esc(w.image_path)}', '${esc(w.paper_title)} #${w.q_num}')" /></div>` : ''}
      <div class="q-options">${optHtml}</div>
      <div id="wans-${w.id}" class="q-result-bar hidden">
        <span>上次误选：<b style="color:var(--bad)">${esc(w.last_user_answer || '无')}</b> ｜ 正确答案：<b style="color:var(--good)">${esc(w.correct_answer)}</b></span>
      </div>

      ${w.formula_title ? `<div class="formula-hint"><b>关联公式 · ${esc(w.formula_title)}</b>：${esc(w.formula_mnemonic || w.formula_expr)}</div>` : ''}

      <div class="wrong-controls">
        <div class="wc-row">
          <span class="muted small">错误归因：</span>
          <select class="select" onchange="updateWrong(${w.id}, {error_tag: this.value})">${tagOpts}</select>
          <input class="input" style="flex:1;min-width:200px" value="${esc(w.user_note || '')}" placeholder="写一句血泪教训（回车或失焦保存）…"
            onblur="updateWrong(${w.id}, {user_note: this.value})" />
        </div>
        <div class="wc-row">
          <span class="muted small">SM-2 复习打分：</span>
          <button class="btn btn-bad btn-xs" onclick="rateWrong(${w.id}, 1)">完全不会（重来）</button>
          <button class="btn btn-warn btn-xs" onclick="rateWrong(${w.id}, 3)">模糊（1天后）</button>
          <button class="btn btn-outline btn-xs" onclick="rateWrong(${w.id}, 4)">想起来了（按间隔）</button>
          <button class="btn btn-good btn-xs" onclick="rateWrong(${w.id}, 5)">秒杀（拉长间隔）</button>
        </div>
      </div>
    </article>
  `;
}

function revealWrongOpt(btn, wid, chosen, correct) {
  const card = $('#wcard-' + wid);
  card.querySelectorAll('.opt-btn').forEach((b) => {
    b.classList.remove('chosen-wrong', 'reveal-correct');
    if (b.dataset.key === correct) b.classList.add('reveal-correct');
    if (b.dataset.key === chosen && chosen !== correct) b.classList.add('chosen-wrong');
  });
  $('#wans-' + wid).classList.remove('hidden');
}

function toggleRevealWrong(wid, correct) {
  $('#wans-' + wid).classList.toggle('hidden');
  $('#wcard-' + wid).querySelectorAll('.opt-btn').forEach((b) => {
    if (b.dataset.key === correct) b.classList.add('reveal-correct');
  });
}

async function updateWrong(wid, payload) {
  await api(`/api/wrong/${wid}/update`, { method: 'POST', body: JSON.stringify(payload) });
  toast('已保存错题记录');
}

async function rateWrong(wid, quality) {
  const res = await api(`/api/wrong/${wid}/review`, {
    method: 'POST',
    body: JSON.stringify({ quality }),
  });
  toast(res.status === 'mastered'
    ? '已标记掌握！恭喜攻克一题'
    : `已安排下次复习：${res.next_review_date}（间隔 ${res.interval_days} 天）`);
  const card = $('#wcard-' + wid);
  if (card) card.style.opacity = '0.4';
  setTimeout(loadWrong, 350);
  if (STATE.dashboard) {
    api('/api/dashboard').then((d) => {
      STATE.dashboard = d;
      $('#nav-due-badge').textContent = d.overview.wrong_due;
    });
  }
}

/* ==================== Tab 5: 复盘中心 ==================== */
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
    <div class="archive-item ${idx === 0 ? 'active' : ''}" onclick="openReview(${idx}, this)">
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
  const alerts = (data.guess_alerts || []).map((a) => `<div class="alert-box">⚠️ ${esc(a)}</div>`).join('');
  const rows = (data.modules || []).map((m) => `
    <tr>
      <td><b>${esc(m.module)}</b></td>
      <td>${m.correct}/${m.answered}</td>
      <td style="font-family:var(--mono);color:${m.accuracy >= m.target ? 'var(--good)' : (m.accuracy >= m.target - 12 ? 'var(--warn)' : 'var(--bad)')}"><b>${m.accuracy}%</b></td>
      <td>${m.target}%</td>
      <td>${m.gap >= 0 ? '+' : ''}${m.gap}pp</td>
      <td class="muted small">${esc((m.wrong_nums || []).slice(0, 14).join(', ') || '-')}</td>
    </tr>
  `).join('');

  const qd = ['A', 'B', 'C', 'D'].map((k) => `
    <div class="dist-cell">
      <div class="muted small">${k}</div>
      <div><b>你选 ${data.quant_user_dist?.[k] || 0}</b></div>
      <div class="muted small">正答 ${data.quant_correct_dist?.[k] || 0}</div>
    </div>
  `).join('');

  $('#paper-analytics').innerHTML = `
    ${alerts}
    <div class="md-view">
      <table>
        <thead><tr><th>模块</th><th>正确/作答</th><th>正确率</th><th>目标</th><th>差距</th><th>错题号</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>
    </div>
    <div style="margin-top:12px">
      <div class="small muted">数量关系选项分布对比（检测集中蒙题）：</div>
      <div class="dist-grid">${qd}</div>
    </div>
  `;
}

function openReview(idx, el) {
  const r = STATE.reviews[idx];
  if (!r) return;
  $$('.archive-item').forEach((x) => x.classList.remove('active'));
  if (el) el.classList.add('active');
  $('#review-viewer-title').textContent = r.title;
  $('#review-viewer-meta').textContent = r.created_at;
  $('#review-viewer-body').innerHTML = renderMarkdown(r.content_md || r.summary || '');
}

function renderMarkdown(md) {
  const lines = String(md || '').split('\n');
  let html = '';
  let inList = false;
  let inTable = false;
  for (let raw of lines) {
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
  return esc(s)
    .replace(/\*\*(.+?)\*\*/g, '<b>$1</b>')
    .replace(/`(.+?)`/g, '<code>$1</code>');
}

/* ==================== 辅助功能 ==================== */
function fillPaperSelects() {
  const bankSel = $('#bank-paper-filter');
  const revSel = $('#review-paper-select');
  const curBank = bankSel.value;
  bankSel.innerHTML = '<option value="">全部粉笔试卷与收藏集</option>' + STATE.papers.map((p) => {
    const label = p.has_answer_key ? `${p.short_title}（${p.correct_count}/${p.answered_count}）` : `${p.short_title}（${p.question_count}题收藏）`;
    return `<option value="${p.id}">${esc(label)}</option>`;
  }).join('');
  bankSel.value = curBank;

  const exams = STATE.papers.filter((p) => p.source_type === 'exam');
  const curRev = revSel.value;
  revSel.innerHTML = exams.map((p) => `<option value="${p.id}">${esc(p.short_title)}（${p.correct_count}/${p.answered_count}）</option>`).join('');
  if (curRev) revSel.value = curRev;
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
  } catch (e) {
    toast('渲染失败：' + e.message);
  }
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
  const prev = $('#' + elId + '-prev');
  const next = $('#' + elId + '-next');
  if (prev) prev.onclick = () => onPage(Math.max(0, offset - limit));
  if (next) next.onclick = () => onPage(offset + limit);
}

/* ==================== 百化分速算小测 ==================== */
let drillScore = { ok: 0, total: 0 };
function startDrill() {
  const idx = Math.floor(Math.random() * BAIHUAFEN.length);
  const [frac, pct] = BAIHUAFEN[idx];
  const opts = new Set([frac]);
  while (opts.size < 4) {
    opts.add(BAIHUAFEN[Math.floor(Math.random() * BAIHUAFEN.length)][0]);
  }
  const choices = Array.from(opts).sort(() => Math.random() - 0.5);
  $('#drill-body').innerHTML = `
    <div style="text-align:center;padding:8px 0 18px">
      <div class="muted small">已答对 ${drillScore.ok}/${drillScore.total}</div>
      <div style="font-size:44px;font-weight:800;font-family:var(--mono);color:var(--accent);margin:10px 0">${pct}</div>
      <div class="muted">≈ 哪个分数？（资料分析增长量 n+1 必背）</div>
    </div>
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px">
      ${choices.map((c) => `<button class="btn btn-outline" style="padding:14px;font-family:var(--mono);font-size:16px" onclick="checkDrill('${c}','${frac}')">${c}</button>`).join('')}
    </div>
    <div id="drill-msg" style="text-align:center;margin-top:14px;font-weight:700"></div>
  `;
  openModal('modal-drill');
}

function checkDrill(pick, right) {
  drillScore.total += 1;
  if (pick === right) {
    drillScore.ok += 1;
    $('#drill-msg').innerHTML = `<span style="color:var(--good)">✓ 正确！${right}</span>`;
  } else {
    $('#drill-msg').innerHTML = `<span style="color:var(--bad)">✕ 正确答案是 ${right}</span>`;
  }
  setTimeout(startDrill, 650);
}

/* ==================== 事件绑定 ==================== */
function init() {
  // 导航
  $$('.nav-item').forEach((btn) => btn.onclick = () => switchTab(btn.dataset.tab));

  // 模块筛选 pills & selects
  $('#formula-module-pills').innerHTML = ['全部', ...MODULES].map((m, i) =>
    `<button class="pill ${i === 0 ? 'active' : ''}" data-module="${m === '全部' ? '' : m}">${m}</button>`
  ).join('');
  $$('#formula-module-pills .pill').forEach((p) => {
    p.onclick = () => {
      $$('#formula-module-pills .pill').forEach((x) => x.classList.remove('active'));
      p.classList.add('active');
      loadFormulas();
    };
  });

  ['#bank-module-filter', '#wrong-module-filter', '#nf-module'].forEach((sel) => {
    const el = $(sel);
    if (sel !== '#nf-module') {
      el.innerHTML = '<option value="">全部模块</option>' + MODULES.map((m) => `<option value="${m}">${m}</option>`).join('');
    } else {
      el.innerHTML = MODULES.map((m) => `<option value="${m}">${m}</option>`).join('');
    }
  });
  $('#wrong-tag-filter').innerHTML = '<option value="">全部错因</option>' + ERROR_TAGS.map((t) => `<option value="${t}">${t}</option>`).join('');

  // 公式筛选事件
  $('#formula-mastery-filter').onchange = loadFormulas;
  $('#formula-search').oninput = debounce(loadFormulas, 220);
  $('#toggle-blind-mode').onchange = renderFormulas;

  // 题库筛选事件
  ['#bank-paper-filter', '#bank-module-filter', '#bank-status-filter'].forEach((s) => {
    $(s).onchange = () => { STATE.bank.offset = 0; loadBank(); };
  });
  $('#bank-search').oninput = debounce(() => { STATE.bank.offset = 0; loadBank(); }, 250);
  $('#btn-timer-reset').onclick = resetTimer;

  // 错题筛选事件
  $$('#wrong-status-pills .pill').forEach((p) => {
    p.onclick = () => {
      $$('#wrong-status-pills .pill').forEach((x) => x.classList.remove('active'));
      p.classList.add('active');
      STATE.wrong.status = p.dataset.status;
      STATE.wrong.offset = 0;
      loadWrong();
    };
  });
  ['#wrong-module-filter', '#wrong-tag-filter'].forEach((s) => {
    $(s).onchange = () => { STATE.wrong.offset = 0; loadWrong(); };
  });
  $('#wrong-search').oninput = debounce(() => { STATE.wrong.offset = 0; loadWrong(); }, 250);

  // 顶栏按钮
  $('#btn-quick-drill').onclick = startDrill;
  $('#btn-start-due').onclick = () => jumpWrongStatus('due');
  $('#btn-add-formula').onclick = () => openModal('modal-formula');
  $('#btn-open-import').onclick = () => openModal('modal-import');

  // 保存自定义公式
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
      toast('已添加自定义公式！');
      loadFormulas();
    } catch (e) { toast('保存失败：' + e.message); }
  };

  // 导入新 PDF
  $('#btn-do-import').onclick = async () => {
    const file = $('#import-pdf-input').files[0];
    if (!file) return toast('请先选择一个 PDF 文件');
    const btn = $('#btn-do-import');
    btn.disabled = true;
    btn.textContent = '解析中，请稍候…';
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
    } catch (e) {
      toast('导入失败：' + e.message);
    } finally {
      btn.disabled = false;
      btn.textContent = '开始解析导入';
    }
  };

  // 复盘中心
  $('#review-paper-select').onchange = (e) => loadPaperAnalytics(e.target.value);
  $('#btn-gen-paper-review').onclick = () => generateReview(false);
  $('#btn-gen-paper-agent').onclick = () => generateReview(true);

  // Autoloop 快捷按钮
  $('#btn-al-daily').onclick = async () => {
    const r = await api('/api/autoloop/emit', {
      method: 'POST',
      body: JSON.stringify({ type: 'kaogong.daily_brief', subject: 'daily-' + new Date().toISOString().slice(0, 10), summary: '生成今日考公复查简报（含到期错题与背诵公式）' }),
    });
    toast(r.ok ? `已投递中台：${r.stdout || 'ok'}` : `投递失败：${r.stderr}`);
    setTimeout(loadDashboard, 1200);
  };
  $('#btn-al-review').onclick = async () => {
    await generateReview(true);
  };
  $('#btn-al-weekly').onclick = async () => {
    const r = await api('/api/autoloop/run', {
      method: 'POST',
      body: JSON.stringify({ rule: '每周考公弱项复盘', subject: 'manual', reason: '用户在公考闭环工作台手动触发' }),
    });
    toast(r.ok ? `已触发周度复盘：${r.stdout || 'ok'}` : `触发失败：${r.stderr}`);
    setTimeout(loadDashboard, 1200);
  };

  loadDashboard();
}

async function generateReview(notifyAgent) {
  const pid = $('#review-paper-select').value;
  try {
    const res = await api('/api/reviews/generate', {
      method: 'POST',
      body: JSON.stringify({ paper_id: pid ? Number(pid) : null, notify_autoloop: notifyAgent }),
    });
    toast(notifyAgent
      ? `已生成 ${res.file} 并派发给 agent-autoloop 深化！`
      : `已生成复盘文档：${res.file}`);
    loadReviews();
  } catch (e) { toast('生成失败：' + e.message); }
}

function debounce(fn, ms) {
  let t;
  return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms); };
}

document.addEventListener('DOMContentLoaded', init);
