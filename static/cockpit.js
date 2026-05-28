/* =============================================================================
   殿のお台帳 — Cockpit JS
   ============================================================================= */
(() => {
  'use strict';

  // ----- state -----
  const state = {
    items: [],
    kpis: {},
    generatedAt: null,
    filterKind: 'all',
    filterStatus: 'all',
    query: '',
    view: 'kanban',
    selectedLaunchIds: new Set(),
    autoRefreshHandle: null,
    launched: {}, // { id: { ts: epochMs, title } } — persisted in localStorage, expires after 24h
    // ----- Agent view (live) sessions -----
    liveSessions: [],           // raw sessions from /api/agents-live
    liveItemIds: new Set(),     // item.id がマッチしたもの
    livePollHandle: null,       // setInterval handle
    livePollMs: 10000,          // 10s
  };

  // ----- launched tracking (起動中) -----
  const LAUNCHED_KEY = 'odaichoLaunched';
  const LAUNCHED_TTL_MS = 24 * 3600 * 1000;
  function loadLaunched() {
    try {
      const raw = localStorage.getItem(LAUNCHED_KEY);
      const parsed = raw ? JSON.parse(raw) : {};
      const cutoff = Date.now() - LAUNCHED_TTL_MS;
      const out = {};
      for (const [id, v] of Object.entries(parsed || {})) {
        if (v && typeof v.ts === 'number' && v.ts >= cutoff) out[id] = v;
      }
      state.launched = out;
    } catch { state.launched = {}; }
  }
  function saveLaunched() {
    try { localStorage.setItem(LAUNCHED_KEY, JSON.stringify(state.launched)); } catch {}
  }
  function markLaunched(id, title) {
    state.launched[id] = { ts: Date.now(), title: title || '' };
    saveLaunched();
  }
  function unmarkLaunched(id) {
    delete state.launched[id];
    saveLaunched();
  }
  function isLaunched(id) { return !!state.launched[id]; }
  function launchedCount() { return Object.keys(state.launched).length; }
  function clearAllLaunched() { state.launched = {}; saveLaunched(); }

  // ----- live (Agent view) helpers -----
  function isLive(id) { return state.liveItemIds.has(id); }
  function liveCount() { return state.liveSessions.length; }
  function liveBadgeHTML() {
    return '<span class="badge-live" title="claude agents で検知中の実セッション">LIVE</span>';
  }
  function normalizeCwd(p) {
    if (!p || typeof p !== 'string') return '';
    // 末尾スラッシュを落として揃える
    return p.replace(/\/+$/, '');
  }
  // セッション cwd と お台帳カードの launch_cwd / source_path を突合
  function recomputeLiveItemIds() {
    const out = new Set();
    if (!state.liveSessions.length || !state.items.length) {
      state.liveItemIds = out;
      return;
    }
    // 1) カード側パスを正規化＆index
    //    item.id → [launch_cwd, source_path] のうち実体パス
    const itemPaths = state.items.map(it => ({
      id: it.id,
      cwd: normalizeCwd(it.launch_cwd || ''),
      src: normalizeCwd(it.source_path || ''),
    }));
    // 2) セッション cwd ごとに、最も具体的（長い）にマッチするカード1件のみ true 化
    for (const s of state.liveSessions) {
      const scwd = normalizeCwd(s && s.cwd);
      if (!scwd) continue;
      let bestId = null;
      let bestLen = -1;
      for (const ip of itemPaths) {
        // カードパスとセッション cwd が完全一致 or セッション cwd がカード配下
        const cand = ip.cwd || ip.src;
        if (!cand) continue;
        if (scwd === cand || scwd.startsWith(cand + '/')) {
          if (cand.length > bestLen) {
            bestLen = cand.length;
            bestId = ip.id;
          }
        }
      }
      if (bestId) out.add(bestId);
    }
    state.liveItemIds = out;
  }
  function updateLiveCounter() {
    const el = $('#liveCounter');
    const val = $('#liveCounterValue');
    if (!el || !val) return;
    const n = liveCount();
    val.textContent = n;
    el.classList.toggle('hidden', n <= 0);
  }
  async function pollAgentsLive() {
    try {
      const r = await fetch('/api/agents-live', { cache: 'no-store' });
      if (!r.ok) throw new Error('http ' + r.status);
      const data = await r.json();
      const sessions = Array.isArray(data && data.sessions) ? data.sessions : [];
      state.liveSessions = sessions;
      recomputeLiveItemIds();
      updateLiveCounter();
      // 再描画（バッジを差し替えるのみ — 軽い）
      render();
    } catch (e) {
      // フェイルセーフ: バッジは出さない。トーストもしない（10秒毎なので静かに）
      state.liveSessions = [];
      state.liveItemIds = new Set();
      updateLiveCounter();
    }
  }
  function startLivePolling() {
    if (state.livePollHandle) return;
    pollAgentsLive(); // 即時1発
    state.livePollHandle = setInterval(pollAgentsLive, state.livePollMs);
  }
  function stopLivePolling() {
    if (state.livePollHandle) {
      clearInterval(state.livePollHandle);
      state.livePollHandle = null;
    }
  }
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) stopLivePolling();
    else startLivePolling();
  });

  // ----- helpers -----
  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));
  const enc = (s) => String(s).replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

  function toast(msg, kind = 'info', ms = 3500) {
    const el = document.createElement('div');
    el.className = 'toast ' + (kind === 'error' ? 'error' : kind === 'success' ? 'success' : '');
    el.textContent = msg;
    $('#toasts').appendChild(el);
    setTimeout(() => { el.style.opacity = '0'; el.style.transform = 'translateY(8px)'; el.style.transition = 'all 0.25s'; }, ms - 250);
    setTimeout(() => el.remove(), ms);
  }

  // ----- data load -----
  async function rescan(force = true) {
    try {
      $('#footerNote').textContent = 'scanning…';
      const url = '/api/scan' + (force ? '?force=1' : '');
      const r = await fetch(url);
      const data = await r.json();
      state.items = data.items || [];
      state.kpis = data.kpis || {};
      state.generatedAt = data.generated_at;
      // 新しい items に対して live セッションを再照合
      recomputeLiveItemIds();
      updateLiveCounter();
      render();
      $('#footerNote').textContent = `scan ${data.scan_duration_sec}s · ${state.items.length} 御用`;
      $('#generatedAt').textContent = '更新 ' + relativeFromIso(state.generatedAt);
    } catch (e) {
      toast('再スキャンに失敗: ' + e.message, 'error');
      $('#footerNote').textContent = 'scan error';
    }
  }

  function relativeFromIso(iso) {
    if (!iso) return '';
    try {
      const dt = new Date(iso);
      const diff = (Date.now() - dt.getTime()) / 1000;
      if (diff < 60) return 'たった今';
      if (diff < 3600) return `${Math.floor(diff/60)}分前`;
      if (diff < 86400) return `${Math.floor(diff/3600)}時間前`;
      return dt.toLocaleString('ja-JP', { month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit' });
    } catch { return iso; }
  }

  // ----- filtering -----
  function applyFilters() {
    const q = state.query.trim().toLowerCase();
    return state.items.filter(it => {
      if (state.filterKind !== 'all' && it.kind !== state.filterKind) return false;
      if (state.filterStatus !== 'all' && it.status !== state.filterStatus) return false;
      if (q) {
        const hay = (it.title + ' ' + (it.summary || '') + ' ' + (it.source_relative || '') + ' ' + (it.tags || []).join(' ')).toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  // ----- card render -----
  function launchButtonHTML(it) {
    if (isLaunched(it.id)) {
      const when = relativeFromIso(new Date(state.launched[it.id].ts).toISOString());
      return `<button class="btn btn-launched" data-action="launch" data-id="${enc(it.id)}" title="クリックで戻す（${enc(when)}起動）">🟢 起動中 <span class="text-[10px] opacity-70">(戻す)</span></button>`;
    }
    return `<button class="btn btn-primary" data-action="launch" data-id="${enc(it.id)}">▶ 起こす</button>`;
  }
  function cardHTML(it) {
    const tags = (it.tags || []).slice(0, 3).map(t => `<span class="tag">${enc(t)}</span>`).join('');
    const launchedCls = isLaunched(it.id) ? ' launched' : '';
    const liveCls = isLive(it.id) ? ' live-now' : '';
    // 右上バッジ列: 🔴LIVE → 🟢起動中 → 更新時刻 の順
    const liveBadge = isLive(it.id) ? liveBadgeHTML() : '';
    return `
      <div class="card status-${it.status}${launchedCls}${liveCls}" data-id="${enc(it.id)}">
        <div class="flex items-center gap-2">
          <span class="kind-badge">${enc(it.kind_label)}</span>
          ${it.artifact_count > 0 ? `<span class="text-[10px] text-white/40">📦 ${it.artifact_count}</span>` : ''}
          ${isLaunched(it.id) ? '<span class="launched-dot" title="家来稼働中"></span>' : ''}
          <span class="ml-auto flex items-center gap-1.5">
            ${liveBadge}
            <span class="text-[10px] text-white/40 font-mono">${enc(it.last_modified_relative)}</span>
          </span>
        </div>
        <div class="title">${enc(it.title)}</div>
        <div class="summary">${enc(it.summary || '')}</div>
        ${tags ? `<div class="mt-1.5">${tags}</div>` : ''}
        <div class="actions">
          ${launchButtonHTML(it)}
          <button class="btn" data-action="detail" data-id="${enc(it.id)}">詳細</button>
        </div>
      </div>`;
  }

  function renderKanban(filtered) {
    const buckets = { pending: [], in_progress: [], completed: [], stale: [] };
    filtered.forEach(it => { (buckets[it.status] || buckets.stale).push(it); });
    $('#lanePending').innerHTML = buckets.pending.map(cardHTML).join('') || '<div class="text-center text-white/30 text-xs py-6">なし</div>';
    $('#laneInProgress').innerHTML = buckets.in_progress.map(cardHTML).join('') || '<div class="text-center text-white/30 text-xs py-6">なし</div>';
    $('#laneCompleted').innerHTML = buckets.completed.map(cardHTML).join('') || '<div class="text-center text-white/30 text-xs py-6">なし</div>';
    $('#laneStale').innerHTML = buckets.stale.map(cardHTML).join('') || '<div class="text-center text-white/30 text-xs py-6">なし</div>';
    $$('.lane-count').forEach(el => {
      const s = el.getAttribute('data-status');
      el.textContent = (buckets[s] || []).length;
    });
  }

  function renderList(filtered) {
    const body = $('#listBody');
    if (!filtered.length) {
      body.innerHTML = '<tr><td colspan="6" class="px-3 py-8 text-center text-white/40">該当する御用、見当たりませぬ。</td></tr>';
      return;
    }
    body.innerHTML = filtered.map(it => {
      const launched = isLaunched(it.id);
      const live = isLive(it.id);
      const launchBtn = launched
        ? `<button class="text-xs px-2.5 py-1 rounded-md border border-emerald-400/50 bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-200" data-action="launch" data-id="${enc(it.id)}" title="クリックで戻す">🟢 起動中</button>`
        : `<button class="text-xs px-2.5 py-1 rounded-md border border-sumi-500/40 bg-sumi-500/15 hover:bg-sumi-500/25" data-action="launch" data-id="${enc(it.id)}">▶ 起こす</button>`;
      const rowClasses = ['list-row'];
      if (launched) rowClasses.push('list-row-launched');
      if (live) rowClasses.push('list-row-live');
      return `
      <tr class="${rowClasses.join(' ')}" data-id="${enc(it.id)}" data-action="detail">
        <td class="px-3 py-2 text-xs whitespace-nowrap">${enc(it.kind_label)}</td>
        <td class="px-3 py-2"><div class="font-medium text-sm flex items-center gap-1.5">${launched ? '<span class="launched-dot"></span>' : ''}<span>${enc(it.title)}</span>${live ? liveBadgeHTML() : ''}</div><div class="text-[11px] text-white/40 mt-0.5 truncate max-w-[420px]">${enc(it.summary || '')}</div></td>
        <td class="px-3 py-2"><span class="status-pill ${it.status}">${labelOf(it.status)}</span></td>
        <td class="px-3 py-2 text-xs text-white/60 whitespace-nowrap">${enc(it.last_modified_relative)}</td>
        <td class="px-3 py-2 text-xs text-right">${it.artifact_count > 0 ? `📦 ${it.artifact_count}` : '—'}</td>
        <td class="px-3 py-2 text-right whitespace-nowrap" data-action-cell>
          ${launchBtn}
          <button class="text-xs px-2.5 py-1 rounded-md border border-white/10 hover:bg-white/5" data-action="detail" data-id="${enc(it.id)}">詳細</button>
        </td>
      </tr>`;
    }).join('');
  }

  function renderGrid(filtered) {
    const body = $('#gridBody');
    if (!filtered.length) {
      body.innerHTML = '';
      return;
    }
    body.innerHTML = filtered.map(cardHTML).join('');
  }

  function labelOf(status) {
    return { pending: '未着手', in_progress: '着手中', completed: '完了', stale: '古ねた' }[status] || status;
  }

  function render() {
    // KPIs
    const k = state.kpis || {};
    $('#kpiTotal').textContent = k.total ?? 0;
    $('#kpiPending').textContent = k.pending ?? 0;
    $('#kpiInProgress').textContent = k.in_progress ?? 0;
    $('#kpiCompleted').textContent = k.completed ?? 0;
    $('#kpiStale').textContent = k.stale ?? 0;
    $('#kpiCompletedToday').textContent = k.completed_today ?? 0;
    $('#kpiArtifacts').textContent = k.artifact_count ?? 0;

    const filtered = applyFilters();

    if (state.view === 'kanban') {
      $('#kanbanView').classList.remove('hidden');
      $('#listView').classList.add('hidden');
      $('#gridView').classList.add('hidden');
      renderKanban(filtered);
    } else if (state.view === 'list') {
      $('#kanbanView').classList.add('hidden');
      $('#listView').classList.remove('hidden');
      $('#gridView').classList.add('hidden');
      renderList(filtered);
    } else {
      $('#kanbanView').classList.add('hidden');
      $('#listView').classList.add('hidden');
      $('#gridView').classList.remove('hidden');
      renderGrid(filtered);
    }
    $('#emptyState').classList.toggle('hidden', filtered.length > 0 || state.view === 'kanban');

    // launched badge
    const cnt = launchedCount();
    const btn = $('#btnClearLaunched');
    const badge = $('#launchedCountBadge');
    if (btn) btn.classList.toggle('hidden', cnt === 0);
    if (badge) badge.textContent = cnt;
  }

  // ----- actions -----
  async function actionLaunch(id) {
    const it = state.items.find(x => x.id === id);
    if (!it) return;
    // Already launched → toggle back to "未起動" so 殿 can re-launch
    if (isLaunched(id)) {
      unmarkLaunched(id);
      toast(`「${it.title}」を ▶起こす に戻しました`, 'success');
      render();
      return;
    }
    // Optimistic mark so the UI flips immediately
    markLaunched(id, it.title);
    render();
    toast(`「${it.title}」を家来1名に持ち場へ送りまする…`);
    try {
      const r = await fetch('/api/launch', {
        method: 'POST', headers: {'Content-Type':'application/json'},
        body: JSON.stringify({ id }),
      });
      const res = await r.json();
      if (res.ok) {
        const tail = res.prompt_used ? ' / 御用伝達済' : '';
        toast(`✅ 持ち場 ${it.launch_cwd} で家来到着${tail}`, 'success');
      } else {
        unmarkLaunched(id);
        render();
        toast('起こし損ね: ' + (res.error || 'unknown'), 'error');
      }
    } catch (e) {
      unmarkLaunched(id);
      render();
      toast('起こし損ね: ' + e.message, 'error');
    }
  }

  function openDrawer(id) {
    const it = state.items.find(x => x.id === id);
    if (!it) return;
    $('#drawerTitle').textContent = it.title;
    const tags = (it.tags || []).map(t => `<span class="tag">${enc(t)}</span>`).join(' ');
    const artifacts = (it.artifacts || []).map(a => `
      <div class="flex items-center justify-between p-2 rounded-md bg-white/3 border border-white/5 mb-1.5">
        <div class="min-w-0">
          <div class="text-sm truncate">${enc(a.name)}</div>
          <div class="text-[10px] text-white/40 font-mono truncate">${enc(a.rel_path)} · ${(a.size/1024).toFixed(1)} KB</div>
        </div>
        <div class="flex items-center gap-1.5">
          <button class="text-xs px-2 py-1 rounded-md border border-white/10 hover:bg-white/5" data-action="preview" data-path="${enc(a.abs_path)}" data-kind="${enc(a.kind)}" data-name="${enc(a.name)}">👁️</button>
          <button class="text-xs px-2 py-1 rounded-md border border-white/10 hover:bg-white/5" data-action="finder" data-path="${enc(a.abs_path)}">📂</button>
        </div>
      </div>`).join('') || '<div class="text-xs text-white/40">成果物なし</div>';
    const meta = `
      <div class="grid grid-cols-2 gap-2 text-xs text-white/60 mb-3">
        <div><span class="text-white/40">種別:</span> ${enc(it.kind_label)}</div>
        <div><span class="text-white/40">状態:</span> <span class="status-pill ${it.status}">${labelOf(it.status)}</span></div>
        <div><span class="text-white/40">更新:</span> ${enc(it.last_modified_relative)}</div>
        <div><span class="text-white/40">CWD:</span> <span class="font-mono text-[10px] break-all">${enc(it.launch_cwd)}</span></div>
      </div>`;
    $('#drawerBody').innerHTML = `
      ${meta}
      ${tags ? `<div class="mb-3">${tags}</div>` : ''}
      <div class="text-sm text-white/80 mb-4 whitespace-pre-wrap leading-relaxed">${enc(it.summary || '')}</div>
      <div class="mb-2 text-[11px] uppercase tracking-wider text-white/40">アクション</div>
      <div class="flex flex-wrap gap-2 mb-5">
        <button class="text-xs px-3 py-1.5 rounded-md bg-gradient-to-r from-sumi-500 to-cyan2-500 text-ink-900 font-semibold" data-action="launch" data-id="${enc(it.id)}">▶ ${enc(it.launch_label || '起こす')}</button>
        <button class="text-xs px-3 py-1.5 rounded-md border border-white/10 hover:bg-white/5" data-action="finder" data-path="${enc(it.source_path)}">📂 Finderで開く</button>
        ${it.primary_file ? `<button class="text-xs px-3 py-1.5 rounded-md border border-white/10 hover:bg-white/5" data-action="preview" data-path="${enc(it.primary_file)}" data-kind="md" data-name="${enc(it.title)}">📄 概要ファイルを見る</button>` : ''}
      </div>
      <div class="mb-2 text-[11px] uppercase tracking-wider text-white/40">成果物 (${it.artifact_count})</div>
      ${artifacts}`;
    $('#drawer').classList.add('open');
    $('#drawerBackdrop').classList.remove('hidden');
  }
  function closeDrawer() {
    $('#drawer').classList.remove('open');
    $('#drawerBackdrop').classList.add('hidden');
  }

  // ----- preview modal -----
  async function preview(path, kind, name) {
    $('#previewTitle').textContent = name || path;
    $('#previewBody').innerHTML = '<div class="text-white/40 p-6">読み込み中…</div>';
    $('#previewModal').classList.remove('hidden');
    const url = '/api/artifact?path=' + encodeURIComponent(path);
    const k = (kind || '').toLowerCase();
    if (['html'].includes(k)) {
      $('#previewBody').innerHTML = `<iframe src="${url}" sandbox="allow-same-origin allow-scripts"></iframe>`;
    } else if (['png','jpg','jpeg','svg','gif','webp'].includes(k)) {
      $('#previewBody').innerHTML = `<img src="${url}" alt="${enc(name)}"/>`;
    } else if (['md','txt','py','js','ts','tsx','json','yaml','yml','sh','sql','css','srt','vtt','csv'].includes(k)) {
      try {
        const r = await fetch(url);
        const txt = await r.text();
        $('#previewBody').innerHTML = `<pre>${enc(txt.slice(0, 200000))}</pre>`;
      } catch (e) {
        $('#previewBody').innerHTML = `<div class="text-rose-300 p-6">読み込み失敗: ${enc(e.message)}</div>`;
      }
    } else if (k === 'pdf') {
      $('#previewBody').innerHTML = `<iframe src="${url}"></iframe>`;
    } else {
      $('#previewBody').innerHTML = `<div class="text-white/60 p-6">プレビュー不可。<button class="ml-2 text-sumi-300 underline" data-action="finder" data-path="${enc(path)}">外部で開く</button></div>`;
    }
    $('#previewOpen').onclick = () => { fetch('/api/open', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ path }) }); };
  }
  function closePreview() { $('#previewModal').classList.add('hidden'); }

  // ----- launch all dialog -----
  function openLaunchDialog() {
    const candidates = state.items.filter(i => i.status === 'pending' || i.status === 'in_progress');
    // Sort: in_progress first, then pending; both by last_modified desc
    candidates.sort((a, b) => {
      if (a.status !== b.status) return a.status === 'in_progress' ? -1 : 1;
      return (b.last_modified || '').localeCompare(a.last_modified || '');
    });
    state.selectedLaunchIds.clear();
    const list = $('#launchDialogList');
    list.innerHTML = candidates.slice(0, 50).map(it => `
      <label class="launch-item" data-id="${enc(it.id)}">
        <input type="checkbox" data-id="${enc(it.id)}"/>
        <div class="min-w-0 flex-1">
          <div class="text-sm truncate">${enc(it.title)}</div>
          <div class="text-[10px] text-white/40 font-mono truncate">${enc(it.kind_label)} · ${enc(it.launch_cwd)}</div>
        </div>
        <span class="status-pill ${it.status} ml-auto">${labelOf(it.status)}</span>
      </label>`).join('');
    if (!candidates.length) list.innerHTML = '<div class="text-center text-white/40 py-8">未着手・着手中の御用はございませぬ。</div>';
    $('#launchSelectAll').checked = false;
    updateLaunchSelectedCount();
    $('#launchDialog').classList.remove('hidden');
  }
  function closeLaunchDialog() { $('#launchDialog').classList.add('hidden'); }
  function updateLaunchSelectedCount() {
    $('#launchSelectedCount').textContent = `${state.selectedLaunchIds.size} 件選択`;
    $('#launchGo').disabled = state.selectedLaunchIds.size === 0;
  }
  async function executeLaunchAll() {
    const ids = Array.from(state.selectedLaunchIds);
    if (!ids.length) return;
    // Optimistic mark all targeted items
    const itemMap = new Map(state.items.map(i => [i.id, i]));
    ids.forEach(id => { const it = itemMap.get(id); if (it) markLaunched(id, it.title); });
    render();
    toast(`家来 ${ids.length} 名を持ち場へ送りまする…`);
    closeLaunchDialog();
    try {
      const r = await fetch('/api/launch_many', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ids }),
      });
      const res = await r.json();
      const results = res.results || [];
      results.forEach(r2 => { if (!r2.ok && r2.id) unmarkLaunched(r2.id); });
      render();
      const ok = results.filter(x => x.ok).length;
      const fail = results.filter(x => !x.ok).length;
      if (fail === 0) toast(`✅ 家来 ${ok} 名、持ち場に到着`, 'success');
      else toast(`到着 ${ok} / 失敗 ${fail}`, fail ? 'error' : 'success');
    } catch (e) {
      // Rollback optimistic marks on transport-level failure
      ids.forEach(id => unmarkLaunched(id));
      render();
      toast('総出仕失敗: ' + e.message, 'error');
    }
  }

  // ----- event delegation -----
  document.addEventListener('click', (e) => {
    const a = e.target.closest('[data-action]');
    if (!a) {
      // click on card body but not button → open drawer
      const card = e.target.closest('.card');
      if (card && !e.target.closest('button')) openDrawer(card.getAttribute('data-id'));
      return;
    }
    const action = a.getAttribute('data-action');
    const id = a.getAttribute('data-id');
    if (action === 'launch') { actionLaunch(id); e.stopPropagation(); return; }
    if (action === 'detail') { openDrawer(id); e.stopPropagation(); return; }
    if (action === 'preview') {
      const path = a.getAttribute('data-path');
      const kind = a.getAttribute('data-kind');
      const name = a.getAttribute('data-name');
      preview(path, kind, name);
      e.stopPropagation();
      return;
    }
    if (action === 'finder') {
      const path = a.getAttribute('data-path');
      fetch('/api/open', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({ path }) });
      e.stopPropagation();
      return;
    }
  });

  // ----- top bar buttons -----
  $('#btnRescan').addEventListener('click', () => rescan(true));
  $('#btnLaunchAll').addEventListener('click', openLaunchDialog);
  $('#btnClearLaunched').addEventListener('click', () => {
    const n = launchedCount();
    if (n === 0) return;
    clearAllLaunched();
    render();
    toast(`起動中マーク ${n} 件を戻しました`, 'success');
  });
  $('#launchDialogClose').addEventListener('click', closeLaunchDialog);
  $('#launchCancel').addEventListener('click', closeLaunchDialog);
  $('#drawerClose').addEventListener('click', closeDrawer);
  $('#drawerBackdrop').addEventListener('click', closeDrawer);
  $('#previewClose').addEventListener('click', closePreview);

  // launch dialog selection
  $('#launchDialogList').addEventListener('change', (e) => {
    const cb = e.target.closest('input[type=checkbox]');
    if (!cb) return;
    const id = cb.getAttribute('data-id');
    if (cb.checked) state.selectedLaunchIds.add(id);
    else state.selectedLaunchIds.delete(id);
    updateLaunchSelectedCount();
  });
  $('#launchSelectAll').addEventListener('change', (e) => {
    const cbs = $$('#launchDialogList input[type=checkbox]');
    state.selectedLaunchIds.clear();
    cbs.forEach(cb => { cb.checked = e.target.checked; if (e.target.checked) state.selectedLaunchIds.add(cb.getAttribute('data-id')); });
    updateLaunchSelectedCount();
  });
  $('#launchGo').addEventListener('click', executeLaunchAll);

  // ----- filter clicks -----
  $('#kindFilters').addEventListener('click', (e) => {
    const b = e.target.closest('button[data-kind]');
    if (!b) return;
    $$('#kindFilters button').forEach(x => x.classList.remove('filter-active'));
    b.classList.add('filter-active');
    state.filterKind = b.getAttribute('data-kind');
    render();
  });
  $$('.kpi[data-filter-status]').forEach(el => {
    el.addEventListener('click', () => {
      const s = el.getAttribute('data-filter-status');
      state.filterStatus = s;
      // visual feedback
      $$('.kpi').forEach(x => x.classList.remove('ring-2','ring-sumi-500'));
      if (s !== 'all') el.classList.add('ring-2','ring-sumi-500');
      render();
    });
  });
  $$('button[data-view]').forEach(b => {
    b.addEventListener('click', () => {
      $$('button[data-view]').forEach(x => x.classList.remove('view-active'));
      b.classList.add('view-active');
      state.view = b.getAttribute('data-view');
      render();
    });
  });
  $('#searchInput').addEventListener('input', (e) => {
    state.query = e.target.value;
    render();
  });

  // keyboard shortcuts
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { closeDrawer(); closePreview(); closeLaunchDialog(); }
    if ((e.metaKey || e.ctrlKey) && e.key === 'k') { e.preventDefault(); $('#searchInput').focus(); $('#searchInput').select(); }
    if (e.key === 'r' && !e.target.closest('input, textarea')) rescan(true);
  });

  // initial load + polling
  loadLaunched();
  rescan(false);
  // gentle auto-refresh every 30s
  state.autoRefreshHandle = setInterval(() => rescan(true), 30000);
  // 🔴 Agent view live polling (10s, visibilityChange連動)
  startLivePolling();
})();
