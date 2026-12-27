/* 知识点配对小游戏 + 费曼 1 句盲背自检（纯前端独立弹窗，无外部依赖） */
(function () {
  'use strict';

  // 内置 10 条浙江省考 A 类高频速算公式 / 判断规律 / 申论框架
  const BUILTIN = [
    {
      module: '资料分析',
      title: '基期比重',
      signal: '“占、比重、基期、比上年”',
      formula: 'A/B × (1+b)/(1+a)，a 为部分增速，b 为整体增速',
      mnemonic: '部分除整体，再乘整体增速校正、除部分增速校正',
      pitfalls: '别漏掉 (1+b)/(1+a) 的增速校正因子，先分清谁是部分谁是整体',
    },
    {
      module: '资料分析',
      title: '两期比重差',
      signal: '“比重比上年上升/下降几个百分点”',
      formula: 'A/B × (a-b)/(1+a)，升降看 a-b 正负',
      mnemonic: '先判升降（a>b 升），差值绝对值一般小于 |a-b|',
      pitfalls: '结果是百分点不是百分数；且通常小于部分与整体增速之差',
    },
    {
      module: '资料分析',
      title: '间隔增长率',
      signal: '“中间隔了一年/两年，求总增长率”',
      formula: 'r1 + r2 + r1×r2',
      mnemonic: '两率相加再加乘积，隔年增速别忘了乘',
      pitfalls: '最易漏掉 r1×r2 这一项，增速可正可负',
    },
    {
      module: '资料分析',
      title: '混合增长率（十字交叉）',
      signal: '“整体由两部分组成，已知部分增速求整体”',
      formula: '混合增速介于两者之间，且偏向基期量大的一方；十字交叉求基期之比',
      mnemonic: '居中偏向大基数，交叉作差得基期比',
      pitfalls: '十字交叉得到的是基期量之比，不是现期量之比',
    },
    {
      module: '资料分析',
      title: '增长量比较',
      signal: '“增长量最多/最少，给现期量和增长率”',
      formula: '同号时：现期量大且增长率大，则增长量一定大；增长量 ≈ 现期量×增长率/(1+增长率)',
      mnemonic: '大大则大，一大一小看乘积（化除为乘）',
      pitfalls: '一正一负直接比符号；“大大则大”仅适用于同为正增长',
    },
    {
      module: '资料分析',
      title: '资料分析直除速算',
      signal: '“选项差距大/小、求比值或平均数”',
      formula: '截位直除：选项差距大截两位，差距小截三位，首位不同看首位',
      mnemonic: '先看选项再截位，分子分母同量级约分',
      pitfalls: '截位后过度四舍五入会选错首两位，注意量级与小数点',
    },
    {
      module: '判断推理',
      title: '削弱加强—搭桥 / 拆桥',
      signal: '“论据与结论话题不一致、问最能削弱/加强”',
      formula: '论据与结论话题不一致时，搭桥（建立联系）最强加强，拆桥（切断联系）最强削弱',
      mnemonic: '话题不一致先找桥，拆桥削弱、搭桥加强',
      pitfalls: '诉诸权威、诉诸无知、举例加强力度弱于搭桥；因果倒置可削弱',
    },
    {
      module: '判断推理',
      title: '翻译推理—逆否等价',
      signal: '“如果…那么…、只有…才…、除非…否则”',
      formula: '肯前必肯后，否后必否前；否前、肯后均不确定；“A 或 B”否定一个可得另一个',
      mnemonic: '前推后、后推前常考：如果…那么前推后；只有…才后推前',
      pitfalls: '把“或”关系当成“且”；“除非 A 否则 B”等价于 否B→A',
    },
    {
      module: '判断推理',
      title: '类比推理—二级辨析',
      signal: '“词语间关系相近、需要进一步区分”',
      formula: '先看语义（近义/反义）与逻辑（种属/组成/对应），再二级辨析词性、感情色彩、构词结构',
      mnemonic: '一级关系定范围，二级辨析选唯一',
      pitfalls: '只看表面词义，忽略主谓/动宾、褒贬色彩或原材料对应',
    },
    {
      module: '申论',
      title: '申论大作文框架',
      signal: '“议论文写作、大作文立意与结构”',
      formula: '标题 + 破题亮明总论点 + 三个分论点（每段：观点+分析+例证/对策）+ 结尾回扣升华',
      mnemonic: '总论点领起分论点，分论点回扣总论点，材料为底不空喊',
      pitfalls: '分论点与总论点脱节、脱离材料空喊口号、只堆例子不分析',
    },
  ];

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function shuffle(arr) {
    const a = arr.slice();
    for (let i = a.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [a[i], a[j]] = [a[j], a[i]];
    }
    return a;
  }

  function clip(s, n) {
    s = String(s == null ? '' : s).trim();
    return s.length > n ? s.slice(0, n) + '…' : s;
  }

  function normalize(input) {
    const list = Array.isArray(input) ? input : [];
    const out = [];
    list.forEach((f) => {
      if (!f || typeof f !== 'object') return;
      const left = String(f.title || f.signal_words || f.module || '').trim();
      const rightRaw = f.formula || f.expression || f.mnemonic || f.content || '';
      const right = clip(rightRaw, 50);
      if (!left || !right) return;
      out.push({
        uid: 'c-' + (f.id != null ? 'id' + f.id : 'x' + out.length + '-' + Math.random().toString(36).slice(2, 7)),
        id: f.id != null ? f.id : null,
        left,
        right,
        module: f.module || '知识点',
        signal: f.signal_words || '',
        mnemonic: f.mnemonic || '',
        pitfalls: f.pitfalls || '',
        formula: f.formula || f.expression || f.content || '',
        builtin: false,
      });
    });
    return out;
  }

  function normalizeBuiltin() {
    return BUILTIN.map((b, i) => ({
      uid: 'b-' + i,
      id: null,
      left: b.title,
      right: clip(b.formula, 50),
      module: b.module,
      signal: b.signal || '',
      mnemonic: b.mnemonic || '',
      pitfalls: b.pitfalls || '',
      formula: b.formula || '',
      builtin: true,
    }));
  }

  function buildRound(formulas) {
    const usable = normalize(formulas);
    let picked;
    if (usable.length < 4) {
      const builtins = shuffle(normalizeBuiltin());
      picked = shuffle(usable).concat(builtins).slice(0, 6);
      if (picked.length < 6) picked = picked.concat(shuffle(normalizeBuiltin())).slice(0, 6);
      // 去重（按 left+right）
      const seen = new Set();
      picked = picked.filter((p) => {
        const k = p.left + '||' + p.right;
        if (seen.has(k)) return false;
        seen.add(k);
        return true;
      });
    } else {
      picked = shuffle(usable).slice(0, 6);
    }
    return picked;
  }

  function fmtTime(ms) {
    const total = Math.max(0, Math.floor(ms / 1000));
    const m = String(Math.floor(total / 60)).padStart(2, '0');
    const s = String(total % 60).padStart(2, '0');
    return m + ':' + s;
  }

  function explanationHtml(pair) {
    const rows = [];
    if (pair.signal) rows.push(`<div class="kg-mg-exp-row"><b>触发信号词：</b>${esc(pair.signal)}</div>`);
    if (pair.mnemonic) rows.push(`<div class="kg-mg-exp-row"><b>口诀解析：</b>${esc(pair.mnemonic)}</div>`);
    if (pair.pitfalls) rows.push(`<div class="kg-mg-exp-row kg-mg-exp-pitfall"><b>易错陷阱：</b>${esc(pair.pitfalls)}</div>`);
    return `
      <div class="kg-mg-exp-head">❌ 配错了 · 正确答案：<b>${esc(pair.left)}</b> → ${esc(pair.formula || pair.right)}</div>
      ${rows.join('') || '<div class="kg-mg-exp-row">再读一遍题干信号词，和左侧知识点建立联系。</div>'}
    `;
  }

  function open(opts) {
    opts = opts || {};
    const onRateFormula = typeof opts.onRateFormula === 'function' ? opts.onRateFormula : null;
    const pairs = buildRound(opts.formulas || []);
    if (!pairs.length) return;

    const state = {
      pairs,
      total: pairs.length,
      matched: new Set(),
      wrong: new Set(),
      selLeft: null,
      selRight: null,
      locked: false,
      combo: 0,
      maxCombo: 0,
      mistakes: 0,
      startAt: Date.now(),
      elapsed: 0,
      timer: null,
      finished: false,
      feynman: [],
      ratings: {},
    };

    const overlay = document.createElement('div');
    overlay.className = 'kg-mg-overlay';
    overlay.setAttribute('role', 'dialog');
    overlay.setAttribute('aria-modal', 'true');
    overlay.setAttribute('aria-label', '知识点配对闯关');

    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';

    function close() {
      if (state.timer) clearInterval(state.timer);
      state.timer = null;
      document.removeEventListener('keydown', onKeyDown);
      document.body.style.overflow = prevOverflow;
      if (overlay.parentNode) overlay.parentNode.removeChild(overlay);
    }

    function onKeyDown(e) {
      if (e.key === 'Escape') close();
    }
    document.addEventListener('keydown', onKeyDown);

    function stopTimer() {
      if (state.timer) clearInterval(state.timer);
      state.timer = null;
      state.elapsed = Date.now() - state.startAt;
    }

    function updateHud() {
      const timeEl = overlay.querySelector('#kg-mg-time');
      if (timeEl) timeEl.textContent = fmtTime(state.finished ? state.elapsed : Date.now() - state.startAt);
      const progEl = overlay.querySelector('#kg-mg-progress');
      if (progEl) progEl.textContent = `${state.matched.size} / ${state.total}`;
      const comboEl = overlay.querySelector('#kg-mg-combo');
      if (comboEl) comboEl.textContent = '🔥 连击 ' + state.combo;
      const missEl = overlay.querySelector('#kg-mg-miss');
      if (missEl) missEl.textContent = '❌ 失误 ' + state.mistakes;
    }

    function renderGame() {
      const leftCards = shuffle(pairs).map((p) => cardHtml(p, 'left')).join('');
      const rightCards = shuffle(pairs).map((p) => cardHtml(p, 'right')).join('');
      overlay.innerHTML = `
        <div class="kg-mg-box" role="document">
          <div class="kg-mg-head">
            <div class="kg-mg-title-wrap">
              <h3 class="kg-mg-title">🎮 知识点配对闯关</h3>
              <div class="kg-mg-rule">过关标准：配对全部 ${state.total} 组，0 错三星通关</div>
            </div>
            <button type="button" class="btn btn-ghost btn-xs kg-mg-close" aria-label="关闭">关闭</button>
          </div>
          <div class="kg-mg-hud">
            <span class="kg-mg-chip" id="kg-mg-time">00:00</span>
            <span class="kg-mg-chip" id="kg-mg-progress">0 / ${state.total}</span>
            <span class="kg-mg-chip kg-mg-chip-combo" id="kg-mg-combo">🔥 连击 0</span>
            <span class="kg-mg-chip kg-mg-chip-miss" id="kg-mg-miss">❌ 失误 0</span>
          </div>
          <div class="kg-mg-guide">先点左侧「知识点 / 信号词」，再点右侧「公式 / 口诀」配对；配错会立刻显示解析。</div>
          <div class="kg-mg-board">
            <div class="kg-mg-col kg-mg-col-left">
              <div class="kg-mg-col-head">知识点 / 信号词</div>
              <div class="kg-mg-col-body" data-side="left">${leftCards}</div>
            </div>
            <div class="kg-mg-col kg-mg-col-right">
              <div class="kg-mg-col-head">公式 / 口诀 / 要点</div>
              <div class="kg-mg-col-body" data-side="right">${rightCards}</div>
            </div>
          </div>
          <div class="kg-mg-explain hidden" id="kg-mg-explain" aria-live="polite"></div>
        </div>
      `;
      overlay.querySelector('.kg-mg-close').onclick = close;
      overlay.onclick = (e) => { if (e.target === overlay) close(); };
      overlay.querySelectorAll('.kg-mg-card').forEach((el) => {
        el.addEventListener('click', () => onCardClick(el));
      });
    }

    function cardHtml(p, side) {
      const text = side === 'left' ? p.left : p.right;
      return `<button type="button" class="kg-mg-card kg-mg-card-${side}" data-uid="${esc(p.uid)}" data-side="${side}">
        <span class="kg-mg-card-tag">${esc(p.module)}</span>
        <span class="kg-mg-card-text">${esc(text)}</span>
      </button>`;
    }

    function findPair(uid) {
      return pairs.find((p) => p.uid === uid);
    }

    function getCard(side, uid) {
      return overlay.querySelector(`.kg-mg-card-${side}[data-uid="${CSS.escape(String(uid))}"]`);
    }

    function clearSelection() {
      if (state.selLeft) {
        const el = getCard('left', state.selLeft);
        if (el) el.classList.remove('kg-mg-selected');
      }
      if (state.selRight) {
        const el = getCard('right', state.selRight);
        if (el) el.classList.remove('kg-mg-selected');
      }
      state.selLeft = null;
      state.selRight = null;
    }

    function showExplain(pair) {
      const box = overlay.querySelector('#kg-mg-explain');
      if (!box) return;
      box.innerHTML = explanationHtml(pair);
      box.classList.remove('hidden');
    }

    function hideExplain() {
      const box = overlay.querySelector('#kg-mg-explain');
      if (box) box.classList.add('hidden');
    }

    function onCardClick(el) {
      if (state.locked || state.finished) return;
      if (el.classList.contains('kg-mg-matched')) return;
      const uid = el.dataset.uid;
      const side = el.dataset.side;
      if (side === 'left') {
        if (state.selLeft === uid) {
          el.classList.remove('kg-mg-selected');
          state.selLeft = null;
          return;
        }
        if (state.selLeft) {
          const prev = getCard('left', state.selLeft);
          if (prev) prev.classList.remove('kg-mg-selected');
        }
        state.selLeft = uid;
        el.classList.add('kg-mg-selected');
      } else {
        if (state.selRight === uid) {
          el.classList.remove('kg-mg-selected');
          state.selRight = null;
          return;
        }
        if (state.selRight) {
          const prev = getCard('right', state.selRight);
          if (prev) prev.classList.remove('kg-mg-selected');
        }
        state.selRight = uid;
        el.classList.add('kg-mg-selected');
      }
      if (state.selLeft && state.selRight) resolvePair();
    }

    function resolvePair() {
      const leftUid = state.selLeft;
      const rightUid = state.selRight;
      const leftEl = getCard('left', leftUid);
      const rightEl = getCard('right', rightUid);
      const ok = leftUid === rightUid;
      const leftPair = findPair(leftUid);

      state.locked = true;
      if (ok) {
        state.combo += 1;
        state.maxCombo = Math.max(state.maxCombo, state.combo);
        state.matched.add(leftUid);
        [leftEl, rightEl].forEach((el) => {
          if (!el) return;
          el.classList.remove('kg-mg-selected');
          el.classList.add('kg-mg-matched');
          el.disabled = true;
        });
        state.selLeft = null;
        state.selRight = null;
        hideExplain();
        updateHud();
        state.locked = false;
        if (state.matched.size >= state.total) {
          state.finished = true;
          stopTimer();
          updateHud();
          setTimeout(renderFinish, 380);
        }
      } else {
        state.mistakes += 1;
        state.combo = 0;
        state.wrong.add(leftUid);
        if (rightEl) state.wrong.add(rightUid);
        [leftEl, rightEl].forEach((el) => {
          if (!el) return;
          el.classList.remove('kg-mg-selected');
          el.classList.add('kg-mg-wrong');
        });
        updateHud();
        showExplain(leftPair);
        setTimeout(() => {
          [leftEl, rightEl].forEach((el) => {
            if (!el) return;
            el.classList.remove('kg-mg-wrong');
          });
          clearSelection();
          state.locked = false;
        }, 620);
      }
    }

    function pickFeynman() {
      const wrongPairs = pairs.filter((p) => state.wrong.has(p.uid));
      const others = pairs.filter((p) => !state.wrong.has(p.uid));
      const ordered = shuffle(wrongPairs).concat(shuffle(others));
      const out = [];
      const seen = new Set();
      for (const p of ordered) {
        if (seen.has(p.uid)) continue;
        seen.add(p.uid);
        out.push(p);
        if (out.length >= 2) break;
      }
      return out;
    }

    function renderFinish() {
      stopTimer();
      state.feynman = pickFeynman();
      updateSummary();
      const stars = state.mistakes === 0 ? 3 : state.mistakes <= 2 ? 2 : 1;
      const starHtml = '★'.repeat(stars) + '☆'.repeat(3 - stars);
      const secs = Math.round(state.elapsed / 1000);
      const feyHtml = state.feynman.map((p, idx) => `
        <div class="kg-mg-fey-card" data-fey-idx="${idx}">
          <div class="kg-mg-fey-top">
            <span class="tag tag-accent">${esc(p.module)}</span>
            ${p.builtin ? '<span class="tag">内置高频</span>' : '<span class="tag tag-good">本局卡片</span>'}
            ${state.wrong.has(p.uid) ? '<span class="tag tag-warn">刚才配错 · 重点复盘</span>' : ''}
          </div>
          <div class="kg-mg-fey-title">${esc(p.left)}</div>
          <div class="kg-mg-fey-tip">🤫 闭眼用自己的话口述它的触发信号词、公式或易错陷阱</div>
          <div class="kg-mg-fey-answer hidden">
            <div class="kg-mg-fey-answer-row"><b>公式 / 要点：</b>${esc(p.formula || p.right)}</div>
            ${p.signal ? `<div class="kg-mg-fey-answer-row"><b>触发信号词：</b>${esc(p.signal)}</div>` : ''}
            ${p.mnemonic ? `<div class="kg-mg-fey-answer-row"><b>口诀：</b>${esc(p.mnemonic)}</div>` : ''}
            ${p.pitfalls ? `<div class="kg-mg-fey-answer-row kg-mg-exp-pitfall"><b>易错陷阱：</b>${esc(p.pitfalls)}</div>` : ''}
          </div>
          <div class="kg-mg-fey-actions">
            <button type="button" class="btn btn-outline btn-sm kg-mg-fey-reveal">揭晓核对</button>
            <button type="button" class="btn btn-good btn-sm kg-mg-fey-rate hidden" data-mastery="mastered">✅ 已吃透</button>
            <button type="button" class="btn btn-warn btn-sm kg-mg-fey-rate hidden" data-mastery="fuzzy">🟠 还模糊</button>
          </div>
          <div class="kg-mg-fey-note"></div>
        </div>
      `).join('');

      overlay.innerHTML = `
        <div class="kg-mg-box kg-mg-finish" role="document">
          <div class="kg-mg-head">
            <div class="kg-mg-title-wrap">
              <h3 class="kg-mg-title">🎉 通关！${starHtml}</h3>
              <div class="kg-mg-rule">用时 ${fmtTime(state.elapsed)} · 失误 ${state.mistakes} 次 · 最高连击 ${state.maxCombo}</div>
            </div>
            <button type="button" class="btn btn-ghost btn-xs kg-mg-close" aria-label="关闭">关闭</button>
          </div>
          <div class="kg-mg-finish-body">
            <div class="kg-mg-summary">
              <div class="kg-mg-sum-item"><span>配对组数</span><b>${state.total} / ${state.total}</b></div>
              <div class="kg-mg-sum-item"><span>通关用时</span><b>${secs >= 60 ? Math.floor(secs / 60) + ' 分 ' + (secs % 60) + ' 秒' : secs + ' 秒'}</b></div>
              <div class="kg-mg-sum-item"><span>失误次数</span><b>${state.mistakes === 0 ? '0 · 零失误三星' : state.mistakes + ' 次'}</b></div>
            </div>
            <div class="kg-mg-fey-head">
              <h4>🗣️ 费曼 1 句盲背自检</h4>
              <p class="muted small">从本局配对项中抽取 ${state.feynman.length} 条（优先抽刚才配错的），先说给自己听，再揭晓核对。</p>
            </div>
            <div class="kg-mg-fey-list">${feyHtml}</div>
            <div class="kg-mg-finish-actions">
              <button type="button" class="btn btn-outline btn-sm kg-mg-restart">🔄 再来一局</button>
              <button type="button" class="btn btn-primary btn-sm kg-mg-close">完成并返回</button>
            </div>
          </div>
        </div>
      `;

      overlay.querySelectorAll('.kg-mg-close').forEach((b) => { b.onclick = close; });
      overlay.onclick = (e) => { if (e.target === overlay) close(); };

      overlay.querySelectorAll('.kg-mg-fey-card').forEach((card) => {
        const idx = Number(card.dataset.feyIdx);
        const pair = state.feynman[idx];
        const answer = card.querySelector('.kg-mg-fey-answer');
        const revealBtn = card.querySelector('.kg-mg-fey-reveal');
        const rateBtns = card.querySelectorAll('.kg-mg-fey-rate');
        const note = card.querySelector('.kg-mg-fey-note');

        revealBtn.onclick = () => {
          answer.classList.remove('hidden');
          rateBtns.forEach((b) => b.classList.remove('hidden'));
          revealBtn.classList.add('hidden');
        };

        rateBtns.forEach((btn) => {
          btn.onclick = async () => {
            const mastery = btn.dataset.mastery;
            state.ratings[pair.uid] = mastery;
            rateBtns.forEach((b) => { b.disabled = true; });
            const label = mastery === 'mastered' ? '✅ 已吃透' : '🟠 还模糊';
            card.classList.add('kg-mg-fey-rated');
            if (pair.id != null && onRateFormula) {
              note.textContent = '正在更新卡片掌握度为「' + label + '」…';
              try {
                await onRateFormula(pair.id, mastery);
                note.textContent = '已更新卡片掌握度：' + label;
              } catch (e) {
                note.textContent = '更新掌握度失败：' + (e && e.message ? e.message : e);
              }
            } else {
              note.textContent = '已记录自检：' + label + (pair.builtin ? '（内置高频条目，不写回卡片）' : '（该条目暂无卡片 id）');
            }
          };
        });
      });

      const restart = overlay.querySelector('.kg-mg-restart');
      if (restart) restart.onclick = () => { close(); open(opts); };
    }

    function updateSummary() {
      // 供后续扩展：当前结束统计已直接在 renderFinish 中渲染
    }

    document.body.appendChild(overlay);
    renderGame();
    updateHud();
    state.timer = setInterval(() => {
      if (!state.finished) updateHud();
    }, 250);
  }

  window.KaogongMatchGame = { open };
})();
