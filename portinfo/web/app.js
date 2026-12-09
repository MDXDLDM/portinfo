'use strict';

/* ---------- 常量 ---------- */

const CATEGORY_LABEL = { dev: '开发', database: '数据库', other: '应用', system: '系统' };
const CONFIDENCE_LABEL = { high: '高', medium: '中', low: '低', unknown: '未知' };
const SOURCE_LABEL = { manual: '手动', cmdline: '命令行', cwd: '工作目录', port: '端口' };

const ICONS = {
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  power: '<path d="M12 3v8"/><path d="M6.6 6.6a7.5 7.5 0 1 0 10.8 0"/>',
  link: '<path d="M10 13a5 5 0 0 0 7.07 0l2-2A5 5 0 0 0 12 3.93l-1.1 1.1"/><path d="M14 11a5 5 0 0 0-7.07 0l-2 2A5 5 0 0 0 12 20.07l1.1-1.1"/>',
  alert: '<path d="M12 9v4"/><path d="M12 17h.01"/><path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/>',
  empty: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18"/><path d="M8 14h8"/>',
};

/* ---------- 状态 ---------- */

const state = {
  listeners: [],
  counts: {},
  warnings: [],
  isAdmin: false,
  serverPid: null,
  version: '',
  generatedAt: null,
  online: false,
  loading: false,
  view: 'port',
  search: '',
  onlyDev: false,
  showSystem: false,
  hash: '',
  drawerKey: null,
  drawerHash: '',
  killTarget: null,
  mapTarget: null,
};

/* ---------- 小工具 ---------- */

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

let searchTimer = null;

function icon(name) {
  return (
    '<svg class="ic" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
    'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">' +
    (ICONS[name] || '') +
    '</svg>'
  );
}

function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, (char) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[char]));
}

function hashOf(value) {
  const text = JSON.stringify(value);
  let hash = 5381;
  for (let index = 0; index < text.length; index += 1) {
    hash = ((hash << 5) + hash + text.charCodeAt(index)) | 0;
  }
  return String(hash);
}

function pad(number) {
  return String(number).padStart(2, '0');
}

function fmtClock(timestamp) {
  if (!timestamp) return '—';
  return new Date(timestamp * 1000).toLocaleTimeString('zh-CN', { hour12: false });
}

function fmtDateTime(timestamp) {
  if (!timestamp) return '—';
  const date = new Date(timestamp * 1000);
  return (
    `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ` +
    `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
  );
}

function kv(label, value, mono = false) {
  return (
    `<div class="kv"><span class="k">${label}</span>` +
    `<span class="v${mono ? ' mono' : ''}">${value}</span></div>`
  );
}

function toast(message, kind = 'ok') {
  const node = document.createElement('div');
  node.className = `toast ${kind}`;
  node.textContent = message;
  $('#toasts').appendChild(node);
  setTimeout(() => {
    node.classList.add('leaving');
    setTimeout(() => node.remove(), 220);
  }, 3200);
}

async function api(path, body) {
  const response = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-PortInfo': '1' },
    body: JSON.stringify(body),
  });
  let data = null;
  try {
    data = await response.json();
  } catch (_) {
    data = null;
  }
  if (!response.ok || !data || data.ok === false) {
    throw new Error((data && (data.error || data.message)) || `请求失败（HTTP ${response.status}）`);
  }
  return data;
}

/* ---------- 数据加载 ---------- */

async function loadSnapshot(force = false) {
  if (state.loading) return;
  state.loading = true;
  try {
    const response = await fetch(`/api/snapshot${force ? '?force=1' : ''}`, { cache: 'no-store' });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    const wasOffline = !state.online;
    applySnapshot(data);
    if (wasOffline && state.listeners.length) toast('已重新连接到 PortInfo 服务', 'info');
  } catch (_) {
    state.online = false;
    renderStatus();
  } finally {
    state.loading = false;
  }
}

function applySnapshot(data) {
  state.listeners = Array.isArray(data.listeners) ? data.listeners : [];
  state.counts = data.counts || {};
  state.warnings = Array.isArray(data.warnings) ? data.warnings : [];
  state.isAdmin = Boolean(data.is_admin);
  state.serverPid = data.server_pid ?? null;
  state.version = data.version || '';
  state.generatedAt = data.generated_at || null;
  state.online = true;

  renderStats();
  renderStatus();
  renderFooter();

  const nextHash = hashOf(state.listeners);
  if (nextHash !== state.hash) {
    state.hash = nextHash;
    renderTable();
  }
  syncDrawer();
}

/* ---------- 顶栏 / 状态 ---------- */

function renderStats() {
  const counts = state.counts || {};
  const value = (key) => (counts[key] ?? '—');
  $('#stats').innerHTML = [
    `<span class="stat"><b>${value('listeners')}</b> 监听</span>`,
    `<span class="stat"><b>${value('processes')}</b> 进程</span>`,
    `<span class="stat dev"><b>${value('dev')}</b> 开发</span>`,
    `<span class="stat db"><b>${value('database')}</b> 数据库</span>`,
    `<span class="stat unknown"><b>${value('unknown')}</b> 未识别</span>`,
  ].join('');
}

function renderStatus() {
  const nodes = [];
  if (!state.online) {
    nodes.push(
      `<div class="warning error">${icon('alert')}<span>无法连接 PortInfo 服务，正在自动重试…</span></div>`
    );
  } else {
    state.warnings.forEach((text) => {
      nodes.push(`<div class="warning">${icon('alert')}<span>${esc(text)}</span></div>`);
    });
  }
  $('#warnings').innerHTML = nodes.join('');
  $('#live').classList.toggle('offline', !state.online);
  $('.live-text', $('#live')).textContent = state.online ? (state.isAdmin ? '实时' : '实时（受限）') : '离线';
}

function renderFooter() {
  $('#generated').textContent = state.generatedAt
    ? `最后更新 ${fmtClock(state.generatedAt)}`
    : '等待数据…';
  $('#version').textContent = state.version ? `PortInfo v${state.version}` : '';
}

/* ---------- 筛选 / 渲染 ---------- */

function filteredListeners() {
  const query = state.search.trim().toLowerCase();
  return state.listeners.filter((item) => {
    if (!state.showSystem && (item.is_system || item.category === 'system')) return false;
    if (state.onlyDev && !item.is_dev) return false;
    if (!query) return true;
    const haystack = [
      item.port,
      item.pid,
      item.process_name,
      item.project_root,
      item.project_name,
      item.framework,
      item.project_kind,
      item.main_hint,
      item.port_hint,
      item.launcher,
      item.cwd,
      (item.cmdline || []).join(' '),
    ]
      .filter(Boolean)
      .join(' ')
      .toLowerCase();
    return haystack.includes(query);
  });
}

function renderTable() {
  const items = filteredListeners();
  $('#result-count').textContent = `${items.length} 条`;

  if (!items.length) {
    if (!state.listeners.length) {
      renderEmpty('未发现 TCP 监听端口', '启动一个本地服务后，这里会自动出现。');
    } else {
      renderEmpty('没有匹配的监听项', '试试调整搜索关键词或筛选条件。');
    }
    return;
  }

  if (state.view === 'process') {
    renderProcessView(items);
  } else {
    renderPortView(items);
  }
}

function renderEmpty(title, hint) {
  $('#table').innerHTML = `<div class="empty">${icon('empty')}<h3>${esc(title)}</h3><p>${esc(hint)}</p></div>`;
}

function projectCell(item) {
  if (!item.project_root) {
    return (
      '<div class="muted">未识别项目目录</div>' +
      `<button class="link-btn" data-action="map" data-key="${esc(item.key)}">手动关联目录</button>`
    );
  }
  return (
    '<div class="proj-name">' +
    `<span>${esc(item.project_name || item.project_root)}</span>` +
    (item.manual ? '<span class="badge">手动</span>' : '') +
    '</div>' +
    `<div class="path" title="${esc(item.project_root)}">${esc(item.project_root)}</div>`
  );
}

function renderPortView(items) {
  const rows = items.map((item) => {
    const tags = [];
    if (item.framework) tags.push(`<span class="tag accent">${esc(item.framework)}</span>`);
    if (item.project_kind) tags.push(`<span class="tag">${esc(item.project_kind)}</span>`);
    if (!tags.length && item.port_hint) tags.push(`<span class="tag">${esc(item.port_hint)}</span>`);
    if (!tags.length) tags.push(`<span class="tag">${esc(CATEGORY_LABEL[item.category] || '—')}</span>`);

    const isSelf = item.pid === state.serverPid;
    const killTitle = item.protected ? esc(item.protected_reason || '受保护进程') : '结束进程';
    const openButton = item.project_root
      ? `<button class="icon-btn" data-action="open" data-path="${esc(item.project_root)}" title="打开项目目录">${icon('folder')}</button>`
      : `<button class="icon-btn" data-action="map" data-key="${esc(item.key)}" title="手动关联项目目录">${icon('link')}</button>`;

    return (
      `<tr data-key="${esc(item.key)}">` +
      '<td class="col-port">' +
      `<div class="port">${item.port}</div>` +
      `<div class="proto">${esc(item.proto)} · ${item.addresses.length} 地址</div>` +
      '</td>' +
      '<td class="col-proc">' +
      `<div class="proc-name">${esc(item.process_name)}${isSelf ? ' <span class="badge self">本工具</span>' : ''}</div>` +
      `<div class="pid">PID ${item.pid}${item.parent_name ? ` · ${esc(item.parent_name)}` : ''}</div>` +
      '</td>' +
      `<td class="col-project">${projectCell(item)}</td>` +
      `<td class="col-kind"><div class="tags">${tags.join('')}</div>` +
      (item.main_hint ? `<div class="cell-sub">${esc(item.main_hint)}</div>` : '') +
      '</td>' +
      `<td class="col-launcher">${item.launcher ? esc(item.launcher) : '<span class="muted">—</span>'}</td>` +
      `<td class="col-conf"><span class="pill ${item.confidence}">${CONFIDENCE_LABEL[item.confidence] || '未知'}</span></td>` +
      '<td class="col-actions actions-cell">' +
      openButton +
      `<button class="icon-btn danger" data-action="kill" data-pid="${item.pid}" title="${killTitle}" ` +
      `${item.protected ? 'disabled' : ''}>${icon('power')}</button>` +
      '</td>' +
      '</tr>'
    );
  });

  $('#table').innerHTML =
    '<table class="grid">' +
    '<thead><tr>' +
    '<th class="col-port">端口</th>' +
    '<th class="col-proc">进程</th>' +
    '<th class="col-project">项目</th>' +
    '<th class="col-kind">类型 / 框架</th>' +
    '<th class="col-launcher">启动来源</th>' +
    '<th class="col-conf">置信度</th>' +
    '<th class="col-actions"></th>' +
    '</tr></thead>' +
    `<tbody>${rows.join('')}</tbody>` +
    '</table>';
}

function pickBase(group) {
  const rank = { high: 4, medium: 3, low: 2, unknown: 1 };
  return group
    .slice()
    .sort((left, right) => {
      const manualDiff = Number(Boolean(right.manual)) - Number(Boolean(left.manual));
      if (manualDiff) return manualDiff;
      return (rank[right.confidence] || 0) - (rank[left.confidence] || 0);
    })[0];
}

function renderProcessView(items) {
  const groups = new Map();
  for (const item of items) {
    if (!groups.has(item.pid)) groups.set(item.pid, []);
    groups.get(item.pid).push(item);
  }

  const cards = Array.from(groups.values()).map((group) => {
    const first = group[0];
    const base = pickBase(group);
    const isSelf = group.some((item) => item.pid === state.serverPid);
    const protectedItem = group.find((item) => item.protected);
    const killTitle = protectedItem
      ? esc(protectedItem.protected_reason || '受保护进程')
      : '结束进程';
    const confidence = base.confidence || 'unknown';

    const chips = group
      .map(
        (item) =>
          `<button class="port-chip" data-key="${esc(item.key)}" title="查看详情">` +
          `<small>${esc(item.proto)}</small>${item.port}</button>`
      )
      .join('');

    return (
      `<article class="proc-card" data-key="${esc(first.key)}">` +
      '<div class="proc-top">' +
      '<div class="proc-id">' +
      `<span class="proc-title">${esc(first.process_name)}</span>` +
      `<span class="pid">PID ${first.pid}</span>` +
      (first.parent_name ? `<span class="muted">父 ${esc(first.parent_name)}</span>` : '') +
      (isSelf ? '<span class="badge self">本工具</span>' : '') +
      '</div>' +
      '<div class="proc-actions">' +
      (base.project_root
        ? `<button class="icon-btn" data-action="open" data-path="${esc(base.project_root)}" title="打开项目目录">${icon('folder')}</button>`
        : '') +
      `<button class="icon-btn danger" data-action="kill" data-pid="${first.pid}" title="${killTitle}" ` +
      `${protectedItem ? 'disabled' : ''}>${icon('power')}</button>` +
      '</div>' +
      '</div>' +
      `<div class="port-chips">${chips}</div>` +
      `<div class="proc-project">${projectCell(base)}</div>` +
      '<div class="proc-meta-line">' +
      `<span class="pill ${confidence}">置信度 ${CONFIDENCE_LABEL[confidence] || '未知'}</span>` +
      (base.framework ? `<span class="tag accent">${esc(base.framework)}</span>` : '') +
      (base.project_kind ? `<span class="tag">${esc(base.project_kind)}</span>` : '') +
      (base.launcher ? `<span class="tag purple">${esc(base.launcher)}</span>` : '') +
      (!base.project_root && base.cwd
        ? `<span class="cell-sub" title="${esc(base.cwd)}">${esc(base.cwd)}</span>`
        : '') +
      '</div>' +
      '</article>'
    );
  });

  $('#table').innerHTML = `<div class="proc-grid">${cards.join('')}</div>`;
}

/* ---------- 详情抽屉 ---------- */

function openDrawer(key) {
  const item = state.listeners.find((entry) => entry.key === key);
  if (!item) return;
  state.drawerKey = key;
  renderDrawer(item);
  document.body.classList.add('drawer-open');
  $('#drawer').setAttribute('aria-hidden', 'false');
}

function closeDrawer() {
  state.drawerKey = null;
  state.drawerHash = '';
  document.body.classList.remove('drawer-open');
  $('#drawer').setAttribute('aria-hidden', 'true');
}

function syncDrawer() {
  if (!state.drawerKey) return;
  const item = state.listeners.find((entry) => entry.key === state.drawerKey);
  if (!item) {
    closeDrawer();
    return;
  }
  if (hashOf(item) !== state.drawerHash) renderDrawer(item);
}

function renderDrawer(item) {
  state.drawerHash = hashOf(item);
  $('#drawer-title').textContent = item.process_name;
  $('#drawer-sub').textContent = `${item.proto} ${item.port} · PID ${item.pid}`;

  const sections = [];

  const tags = [
    `<span class="tag ${item.category === 'dev' ? 'accent' : ''}">${esc(CATEGORY_LABEL[item.category] || item.category)}</span>`,
  ];
  if (item.framework) tags.push(`<span class="tag accent">${esc(item.framework)}</span>`);
  if (item.project_kind) tags.push(`<span class="tag">${esc(item.project_kind)}</span>`);
  if (item.launcher) tags.push(`<span class="tag purple">${esc(item.launcher)}</span>`);
  if (item.protected && item.pid !== state.serverPid) {
    tags.push(`<span class="pill low">${esc(item.protected_reason || '受保护')}</span>`);
  }
  if (item.pid === state.serverPid) tags.push('<span class="badge self">本工具</span>');
  sections.push(`<section class="d-section"><h3>概况</h3><div class="tags">${tags.join('')}</div></section>`);

  sections.push(
    '<section class="d-section"><h3>监听</h3>' +
      kv('端口', `${esc(item.proto)} ${item.port}`) +
      kv('地址', `<div class="chips">${item.addresses.map((addr) => `<span class="chip">${esc(addr)}</span>`).join('')}</div>`) +
      kv('创建时间', esc(fmtDateTime(item.create_time))) +
      '</section>'
  );

  sections.push(
    '<section class="d-section"><h3>进程</h3>' +
      kv('进程名', esc(item.process_name)) +
      kv('PID', String(item.pid)) +
      kv('父进程', item.parent_name ? `${esc(item.parent_name)}（PID ${item.ppid ?? '—'}）` : '—') +
      kv('启动来源', item.launcher ? esc(item.launcher) : '—') +
      (item.exe ? kv('可执行文件', esc(item.exe), true) : '') +
      '</section>'
  );

  if (item.project_root) {
    sections.push(
      '<section class="d-section"><h3>项目识别</h3>' +
        kv('项目', `${esc(item.project_name || '—')}${item.manual ? ' <span class="badge">手动</span>' : ''}`) +
        kv('项目根', esc(item.project_root), true) +
        (item.repo_root && item.repo_root !== item.project_root
          ? kv('仓库根', esc(item.repo_root), true)
          : '') +
        kv('类型', item.project_kind ? esc(item.project_kind) : '—') +
        kv('框架', item.framework ? `<span class="tag accent">${esc(item.framework)}</span>` : '—') +
        (item.main_hint ? kv('主入口', esc(item.main_hint), true) : '') +
        (item.port_hint ? kv('端口提示', esc(item.port_hint)) : '') +
        kv('置信度', `<span class="pill ${item.confidence}">${CONFIDENCE_LABEL[item.confidence] || '未知'}</span>`) +
        '</section>'
    );
  } else {
    sections.push(
      '<section class="d-section"><h3>项目识别</h3>' +
        '<div class="note">未识别到项目目录。如果这是你的项目，可点击下方「手动关联」指定根目录；没有项目标记的普通应用目录默认不做猜测。</div>' +
        '</section>'
    );
  }

  const evidenceItems = item.evidence || [];
  const evidenceHtml = evidenceItems.length
    ? '<ul class="evidence">' +
      evidenceItems
        .map((entry) => {
          const tone = entry.score >= 88 ? ' high' : entry.score >= 60 ? ' medium' : '';
          return (
            `<li><span class="score${tone}">${entry.score}</span>` +
            `<span>${esc(entry.detail)}</span>` +
            `<span class="source">${esc(SOURCE_LABEL[entry.source] || entry.source)}</span></li>`
          );
        })
        .join('') +
      '</ul>'
    : `<div class="note">没有可用的识别证据${item.cmdline ? '' : '，命令行不可见，尝试以管理员身份运行'}。</div>`;
  sections.push(`<section class="d-section"><h3>证据链</h3>${evidenceHtml}</section>`);

  const command = item.cmdline && item.cmdline.length
    ? `<div class="code">${esc(item.cmdline.join(' '))}</div>`
    : '<div class="note">命令行不可见，可能需要管理员权限。</div>';
  sections.push(
    '<section class="d-section"><h3>命令行</h3>' +
      command +
      (item.cwd ? kv('工作目录', esc(item.cwd), true) : '') +
      '</section>'
  );

  const nodes = [{ name: item.process_name, pid: item.pid }, ...(item.ancestry || [])];
  const chain = nodes
    .map((node, index) => {
      const arrow = index ? '<span class="arrow">←</span>' : '';
      return `${arrow}<span class="node">${esc(node.name)} (${node.pid})</span>`;
    })
    .join('');
  sections.push(`<section class="d-section"><h3>进程链</h3><div class="chain">${chain}</div></section>`);

  $('#drawer-body').innerHTML = sections.join('');

  const buttons = [];
  if (item.project_root) {
    buttons.push(
      `<button class="btn primary" data-action="open" data-path="${esc(item.project_root)}">${icon('folder')} 打开项目</button>`
    );
  } else {
    buttons.push(
      `<button class="btn primary" data-action="map" data-key="${esc(item.key)}">${icon('link')} 手动关联</button>`
    );
  }
  if (item.repo_root && item.repo_root !== item.project_root) {
    buttons.push(
      `<button class="btn" data-action="open" data-path="${esc(item.repo_root)}">${icon('folder')} 打开仓库</button>`
    );
  }
  buttons.push(
    `<button class="btn danger" data-action="kill" data-pid="${item.pid}" ` +
      `${item.protected ? `disabled title="${esc(item.protected_reason || '受保护进程')}"` : ''}>` +
      `${icon('power')} 结束进程</button>`
  );
  $('#drawer-foot').innerHTML = buttons.join('');
}

/* ---------- 结束进程 ---------- */

function openKill(pid) {
  const group = state.listeners.filter((item) => item.pid === pid);
  if (!group.length) {
    toast('该进程已不在监听列表中', 'info');
    return;
  }
  const base = group[0];
  if (base.protected) {
    toast(`已拒绝：${base.protected_reason || '受保护进程'}`, 'error');
    return;
  }

  state.killTarget = {
    pid,
    create_time: base.create_time,
    name: base.process_name,
    ports: Array.from(new Set(group.map((item) => item.port))).sort((left, right) => left - right),
    project: base.project_root,
  };

  const chips = state.killTarget.ports.map((port) => `<span class="chip">TCP ${port}</span>`).join('');
  $('#kill-body').innerHTML =
    '<div class="kill-target">' +
    `<span class="name">${esc(state.killTarget.name)}</span>` +
    `<span class="pidtext">PID ${pid}</span>` +
    '</div>' +
    `<div class="kill-ports">${chips}</div>` +
    `<div class="kill-project">${state.killTarget.project ? esc(state.killTarget.project) : '未识别项目目录'}</div>` +
    `<div class="kill-warn">${icon('alert')}<span>结束进程会丢失未保存的运行状态；如果这是 IDE 调试会话，调试可能一并中断。请确认目标无误。</span></div>`;
  $('#kill-error').classList.remove('show');
  $('#kill-error').textContent = '';
  $('#kill-tree').checked = true;
  $('#kill-confirm').disabled = false;
  $('#kill-confirm').textContent = '确认结束';
  openModal('kill');
}

async function confirmKill() {
  const target = state.killTarget;
  if (!target) return;
  const button = $('#kill-confirm');
  button.disabled = true;
  button.textContent = '正在结束…';
  try {
    const result = await api('/api/kill', {
      pid: target.pid,
      create_time: target.create_time,
      tree: $('#kill-tree').checked,
    });
    closeModal('kill');
    state.killTarget = null;
    toast(result.message || '已结束进程', 'ok');
    await loadSnapshot(true);
  } catch (error) {
    showModalError('kill', error.message);
    button.disabled = false;
    button.textContent = '确认结束';
  }
}

/* ---------- 手动关联 ---------- */

function openMap(key) {
  const item = state.listeners.find((entry) => entry.key === key);
  if (!item) return;
  state.mapTarget = item;

  $('#map-proc').innerHTML =
    `<div class="proc-name">${esc(item.process_name)} <span class="pid">PID ${item.pid} · TCP ${item.port}</span></div>` +
    `<div class="cell-sub">签名 ${esc(item.signature.slice(0, 16))}…</div>`;
  $('#map-input').value = item.project_root || item.repo_root || item.cwd || '';
  $('#map-remove').style.display = item.manual ? '' : 'none';
  $('#map-error').classList.remove('show');
  $('#map-error').textContent = '';
  openModal('map');
  setTimeout(() => $('#map-input').focus(), 60);
}

async function saveMapping() {
  const target = state.mapTarget;
  if (!target) return;
  const root = $('#map-input').value.trim();
  if (!root) {
    showModalError('map', '请填写项目根目录的绝对路径');
    return;
  }
  const button = $('#map-save');
  button.disabled = true;
  button.textContent = '保存中…';
  try {
    await api('/api/mapping', { signature: target.signature, root });
    closeModal('map');
    state.mapTarget = null;
    toast('已保存手动关联', 'ok');
    await loadSnapshot(true);
  } catch (error) {
    showModalError('map', error.message);
  } finally {
    button.disabled = false;
    button.textContent = '保存';
  }
}

async function removeMapping() {
  const target = state.mapTarget;
  if (!target) return;
  const button = $('#map-remove');
  button.disabled = true;
  try {
    await api('/api/mapping', { signature: target.signature, root: null });
    closeModal('map');
    state.mapTarget = null;
    toast('已移除手动关联', 'info');
    await loadSnapshot(true);
  } catch (error) {
    showModalError('map', error.message);
  } finally {
    button.disabled = false;
  }
}

/* ---------- 打开目录 ---------- */

async function doOpen(path) {
  try {
    await api('/api/open', { path });
    toast('已打开目录', 'info');
  } catch (error) {
    toast(error.message, 'error');
  }
}

/* ---------- 弹窗控制 ---------- */

function openModal(name) {
  $(`#${name}-modal`).classList.add('open');
  document.body.classList.add('modal-open');
}

function closeModal(name) {
  const modal = $(`#${name}-modal`);
  if (modal) modal.classList.remove('open');
  if (!$$('.modal-backdrop.open').length) document.body.classList.remove('modal-open');
}

function showModalError(name, message) {
  const box = $(`#${name}-error`);
  if (!box) return;
  box.textContent = message;
  box.classList.add('show');
}

/* ---------- 事件绑定 ---------- */

function bindEvents() {
  $('#table').addEventListener('click', (event) => {
    const actionButton = event.target.closest('[data-action]');
    if (actionButton) {
      event.stopPropagation();
      const action = actionButton.dataset.action;
      if (action === 'kill') openKill(Number(actionButton.dataset.pid));
      else if (action === 'open') doOpen(actionButton.dataset.path);
      else if (action === 'map') openMap(actionButton.dataset.key);
      return;
    }
    const keyElement = event.target.closest('[data-key]');
    if (keyElement) openDrawer(keyElement.dataset.key);
  });

  $('#drawer-foot').addEventListener('click', (event) => {
    const button = event.target.closest('[data-action]');
    if (!button) return;
    const action = button.dataset.action;
    if (action === 'kill') openKill(Number(button.dataset.pid));
    else if (action === 'open') doOpen(button.dataset.path);
    else if (action === 'map') openMap(button.dataset.key);
  });

  $('#drawer-close').addEventListener('click', closeDrawer);
  $('#drawer-backdrop').addEventListener('click', closeDrawer);

  $$('[data-close]').forEach((button) => {
    button.addEventListener('click', () => closeModal(button.dataset.close));
  });

  $$('.modal-backdrop').forEach((backdrop) => {
    backdrop.addEventListener('click', (event) => {
      if (event.target === backdrop) closeModal(backdrop.id.replace('-modal', ''));
    });
  });

  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    const openModals = $$('.modal-backdrop.open');
    if (openModals.length) {
      closeModal(openModals[openModals.length - 1].id.replace('-modal', ''));
      return;
    }
    if (state.drawerKey) closeDrawer();
  });

  $('#search').addEventListener('input', (event) => {
    const value = event.target.value;
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      state.search = value;
      renderTable();
    }, 120);
  });

  $('#view-toggle').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-view]');
    if (!button) return;
    state.view = button.dataset.view;
    $$('#view-toggle button').forEach((item) => {
      const active = item === button;
      item.classList.toggle('active', active);
      item.setAttribute('aria-selected', String(active));
    });
    renderTable();
  });

  $('#only-dev').addEventListener('change', (event) => {
    state.onlyDev = event.target.checked;
    renderTable();
  });

  $('#show-system').addEventListener('change', (event) => {
    state.showSystem = event.target.checked;
    renderTable();
  });

  $('#refresh').addEventListener('click', async () => {
    $('#refresh').classList.add('spinning');
    await loadSnapshot(true);
    setTimeout(() => $('#refresh').classList.remove('spinning'), 400);
  });

  $('#kill-confirm').addEventListener('click', confirmKill);
  $('#map-save').addEventListener('click', saveMapping);
  $('#map-remove').addEventListener('click', removeMapping);
  $('#map-input').addEventListener('keydown', (event) => {
    if (event.key === 'Enter') saveMapping();
  });
}

/* ---------- 启动 ---------- */

bindEvents();
loadSnapshot(true);
setInterval(() => {
  if (!document.hidden) loadSnapshot(false);
}, 2000);
