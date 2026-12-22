'use strict';

const FAV_KEY = 'news_favs_v1';
const itemRegistry = {};
let favs = loadFavs();
let newsCompany = [];
let newsOther = [];
let companyShown = 0;
let otherShown = 0;
const NEWS_CHUNK = 100;
let currentFilter = '全部';
let timeWindowDays = 7;
let selectedNewsDate = '';
const STALE_MS = 25 * 60 * 1000;
const NEWS_RETENTION_MS = 7 * 24 * 60 * 60 * 1000;
const REPO_DATA = 'https://raw.githubusercontent.com/0rtx/news-collector/main/docs/data/';
let runningRefresh;
let activeDrawer;

const $ = (id) => document.getElementById(id);

function esc(s) {
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function safeLink(value) {
  try {
    const url = new URL(value);
    return /^https?:$/.test(url.protocol) && !url.username && !url.password ? url.href : '';
  } catch {
    return '';
  }
}

function loadFavs() {
  try {
    const a = JSON.parse(localStorage.getItem(FAV_KEY));
    if (Array.isArray(a)) {
      return a.map((f) => {
        if (f.src === '财联社') f.url = 'https://www.cls.cn/detail/' + f.id;
        return f;
      });
    }
  } catch (e) { /* ignore */ }
  return [];
}

function saveFavs() {
  localStorage.setItem(FAV_KEY, JSON.stringify(favs));
}

function num(v) {
  const n = parseFloat(v);
  return Number.isFinite(n) ? n : NaN;
}

function fmtRead(n) {
  if (!Number.isFinite(n) || n <= 0) return '';
  if (n >= 10000) return (n / 10000).toFixed(1) + '万';
  return String(n);
}

function newsTimeHtml(t) {
  const value = String(t || '');
  const dateMatch = value.match(/^(?:\d{4}-)?(\d{2}-\d{2})/);
  const timeMatch = value.match(/(\d{2}:\d{2})/);
  return `<div class="news-time"><span class="time-date">${esc(dateMatch ? dateMatch[1] : '--')}</span><span class="time-hour">${esc(timeMatch ? timeMatch[1] : '--:--')}</span></div>`;
}

function formatUpdated(value) {
  if (!value) return '更新时间未知';
  const match = String(value).match(/^(\d{4})-(\d{2}-\d{2}) (\d{2}:\d{2})/);
  return match ? `北京时间 ${match[1]}-${match[2]} ${match[3]}` : '更新时间未知';
}

function timestamp(value) {
  return typeof value === 'string' && /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/.test(value)
    ? Date.parse(value.replace(' ', 'T') + '+08:00') || 0 : 0;
}

function updatedLabel(data, count) {
  const delayed = Date.now() - timestamp(data?.updated) > STALE_MS;
  const state = data?.status === 'error' ? ' · 采集失败'
    : data?.status === 'partial' ? ' · 部分更新' : delayed ? ' · 更新延迟' : '';
  const element = document.createElement('span');
  element.textContent = `${count} 条 · 采集于 ${formatUpdated(data?.updated)}${state}`;
  element.title = data?.last_error || '';
  element.className = `updated${state ? ' is-stale' : ''}`;
  return element;
}

function setUpdated(id, data, count) {
  const box = $(id);
  const label = updatedLabel(data, count);
  label.id = id;
  box.replaceWith(label);
}

function isFav(item) {
  return favs.some((f) => f.fid === item.fid);
}

function starHtml(item) {
  const on = isFav(item);
  return `<button class="fav-btn${on ? ' on' : ''}" data-fav="${esc(item.fid)}" title="${on ? '取消收藏' : '收藏'}" aria-label="${on ? '取消收藏' : '收藏'}">${on ? '★' : '☆'}</button>`;
}

async function fetchJSON(path) {
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 6500);
  try {
    const res = await fetch(path + '?t=' + Date.now(), { cache: 'no-store', signal: controller.signal });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    const data = await res.json();
    if (!Array.isArray(data?.items) || !timestamp(data.updated || data.last_attempt)) {
      throw new Error('数据格式无效');
    }
    return data;
  } finally {
    clearTimeout(timeout);
  }
}

function renderImportant(data) {
  const items = (data && data.items) || [];
  const box = $('important');
  box.innerHTML = '';
  if (!items.length) {
    box.innerHTML = '<div class="empty">暂无数据，请稍后刷新</div>';
  }
  items.forEach((it, i) => {
    const item = { fid: 'cls:' + it.id, id: it.id, src: '财联社', text: it.text, time: it.time, url: safeLink(it.url) };
    itemRegistry[item.fid] = item;
    let lvl = '';
    if (it.level === 'A') lvl = '<span class="lvl-tag">重磅</span>';
    else if (it.level === 'B') lvl = '<span class="lvl-tag b">关注</span>';
    const read = fmtRead(it.reading_num);
    const div = document.createElement('div');
    div.className = 'imp-item';
    div.innerHTML = `
      <div class="imp-rank">${i + 1}</div>
      <div class="imp-body">
        <div class="imp-text">${item.url ? `<a href="${esc(item.url)}" target="_blank" rel="noopener">${esc(item.text)}</a>` : esc(item.text)}</div>
        <div class="imp-meta">${lvl}<span class="read">阅读 ${esc(read)}</span><span class="dot">·</span><span>${esc(it.time)}</span></div>
      </div>
      ${starHtml(item)}`;
    box.appendChild(div);
  });
  setUpdated('cls-updated', data, items.length);
}

function buildNewsItem(it, isNew) {
  const item = { fid: 'sina:' + it.id, id: it.id, src: it.source || '新浪财经', text: it.text, time: it.time, url: safeLink(it.url) };
  itemRegistry[item.fid] = item;
  const div = document.createElement('div');
  div.className = 'news-item' + (isNew ? ' fresh' : '');
  const tags = (it.tags || []).map((t) => `<span class="news-tag">${esc(t)}</span>`).join('');
  const text = item.url ? `<a href="${esc(item.url)}" target="_blank" rel="noopener">${esc(item.text)}</a>` : esc(item.text);
  div.innerHTML = `
    ${newsTimeHtml(item.time)}
    <div class="news-body"><div class="news-text">${text}<span class="news-tags">${tags}</span><span class="news-src">${esc(item.src)}</span></div></div>
    ${starHtml(item)}`;
  return div;
}

function hasTag(it, tag) {
  return (it.tags || []).indexOf(tag) >= 0;
}

function filteredOther() {
  const inWindow = windowNews();
  return currentFilter === '全部' ? inWindow : inWindow.filter((it) => hasTag(it, currentFilter));
}

function windowNews() {
  const now = Date.now();
  return newsOther.filter((it) => {
    const time = timestamp(it.time);
    if (!time) return false;
    if (selectedNewsDate) {
      const start = Date.parse(selectedNewsDate + 'T00:00:00+08:00');
      return time >= start && time < start + 24 * 60 * 60 * 1000;
    }
    return time >= now - timeWindowDays * 24 * 60 * 60 * 1000 && time <= now;
  });
}

function beijingDate(time) {
  const parts = new Intl.DateTimeFormat('en', {
    timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  }).formatToParts(new Date(time));
  const values = Object.fromEntries(parts.map((part) => [part.type, part.value]));
  return `${values.year}-${values.month}-${values.day}`;
}

function updateNewsDateBounds() {
  const input = $('news-date');
  const available = newsOther.map((item) => timestamp(item.time)).filter(Boolean);
  input.max = beijingDate(Date.now());
  input.min = beijingDate(Math.max(Date.now() - NEWS_RETENTION_MS, available.length ? Math.min(...available) : Date.now()));
  if (selectedNewsDate && (selectedNewsDate < input.min || selectedNewsDate > input.max)) {
    selectedNewsDate = '';
  }
  input.value = selectedNewsDate;
}

function updateWindowSummary(items) {
  const summary = $('news-window-count');
  const label = selectedNewsDate ? selectedNewsDate.replace(/^(\d{4})-(\d{2})-(\d{2})$/, '$2-$3')
    : `最近${timeWindowDays}天`;
  const oldest = items.reduce((min, item) => {
    const value = timestamp(item.time);
    return value && value < min ? value : min;
  }, Infinity);
  summary.textContent = items.length
    ? `${label} · ${items.length.toLocaleString('zh-CN')} 条 · 最早 ${beijingDate(oldest).slice(5)}`
    : `${label} · 暂无快讯`;
}

function initTimeWindow() {
  document.querySelectorAll('.time-window-btn').forEach((button) => {
    button.addEventListener('click', () => {
      selectedNewsDate = '';
      timeWindowDays = Number(button.dataset.window);
      document.querySelectorAll('.time-window-btn').forEach((item) => {
        const active = item === button;
        item.classList.toggle('active', active);
        item.setAttribute('aria-pressed', String(active));
      });
      $('news-date').value = '';
      renderNewsFilters();
    });
  });
  $('news-date').addEventListener('change', (event) => {
    selectedNewsDate = event.target.value;
    document.querySelectorAll('.time-window-btn').forEach((item) => {
      item.classList.remove('active');
      item.setAttribute('aria-pressed', 'false');
    });
    renderNewsFilters();
  });
}

function appendCompanyChunk() {
  const box = $('company');
  if (!newsCompany.length) {
    box.innerHTML = '<div class="empty">当前时间段没有公司快讯</div>';
    updateCompanyMore();
    return;
  }
  const chunk = newsCompany.slice(companyShown, companyShown + NEWS_CHUNK);
  const frag = document.createDocumentFragment();
  for (const it of chunk) frag.appendChild(buildNewsItem(it, false));
  box.appendChild(frag);
  companyShown += chunk.length;
  updateCompanyMore();
}

function updateCompanyMore() {
  let btn = $('company-more');
  const remaining = newsCompany.length - companyShown;
  if (!remaining) {
    if (btn) btn.style.display = 'none';
    return;
  }
  if (!btn) {
    btn = document.createElement('button');
    btn.id = 'company-more';
    btn.className = 'load-more';
    btn.addEventListener('click', appendCompanyChunk);
    $('company').parentElement.appendChild(btn);
  }
  btn.style.display = 'block';
  btn.textContent = '加载更多（还有 ' + remaining + ' 条）';
}

function appendOtherChunk() {
  const box = $('news');
  const list = filteredOther();
  if (!list.length) {
    box.innerHTML = '<div class="empty">该分类暂无快讯</div>';
    updateOtherMore();
    return;
  }
  const chunk = list.slice(otherShown, otherShown + NEWS_CHUNK);
  const frag = document.createDocumentFragment();
  for (const it of chunk) frag.appendChild(buildNewsItem(it, false));
  box.appendChild(frag);
  otherShown += chunk.length;
  updateOtherMore();
}

function updateOtherMore() {
  let btn = $('news-more');
  const remaining = filteredOther().length - otherShown;
  if (!remaining) {
    if (btn) btn.style.display = 'none';
    return;
  }
  if (!btn) {
    btn = document.createElement('button');
    btn.id = 'news-more';
    btn.className = 'load-more';
    btn.addEventListener('click', appendOtherChunk);
    $('news').parentElement.appendChild(btn);
  }
  btn.style.display = 'block';
  btn.textContent = '加载更多（还有 ' + remaining + ' 条）';
}

function renderNewsFilters() {
  const box = $('news-filters');
  const counts = new Map();
  const inWindow = windowNews();
  for (const item of inWindow) {
    for (const tag of new Set(item.tags || [])) {
      if (tag && tag !== '公司') counts.set(tag, (counts.get(tag) || 0) + 1);
    }
  }
  const cats = ['全部', ...Array.from(counts.keys()).sort((a, b) => a.localeCompare(b, 'zh-CN'))];
  if (!cats.includes(currentFilter)) currentFilter = '全部';
  box.innerHTML = '';
  for (const c of cats) {
    const btn = document.createElement('button');
    btn.className = 'filter-btn' + (c === currentFilter ? ' active' : '');
    const count = c === '全部' ? inWindow.length : counts.get(c);
    btn.innerHTML = `${esc(c)}<span class="filter-count">${count}</span>`;
    btn.addEventListener('click', () => {
      currentFilter = c;
      renderNewsFilters();
    });
    box.appendChild(btn);
  }
  otherShown = 0;
  $('news').innerHTML = '';
  appendOtherChunk();
  updateWindowSummary(inWindow);
}

function renderCompany(data) {
  const items = (data && data.items) || [];
  newsCompany = items.filter((it) => hasTag(it, '公司'));
  companyShown = 0;
  $('company').innerHTML = '';
  appendCompanyChunk();
  setUpdated('company-updated', data, newsCompany.length);
}

function renderNews(data) {
  const items = (data && data.items) || [];
  newsOther = items.filter((it) => !hasTag(it, '公司'));
  updateNewsDateBounds();
  renderNewsFilters();
  setUpdated('news-updated', data, newsOther.length);
}

function renderAnn(data) {
  const items = (data && data.items) || [];
  const box = $('announcements');
  box.innerHTML = '';
  if (!items.length) {
    box.innerHTML = '<div class="empty">当前没有可显示的公告</div>';
  }
  const fragment = document.createDocumentFragment();
  for (const it of items) {
    const code = String(it.code || '');
    const id = String(it.id || '');
    const url = /^\d{6}$/.test(code) && /^AN\d+$/.test(id)
      ? `https://data.eastmoney.com/notices/detail/${code}/${id}.html` : safeLink(it.url);
    const title = String(it.title || '').trim()
      || [it.name, it.category || '公司公告'].filter(Boolean).join(' · ');
    const item = { fid: 'ann:' + it.id, id: it.id, src: '公告', text: title, time: it.time || it.date, url };
    itemRegistry[item.fid] = item;
    const div = document.createElement('div');
    div.className = 'ann-item';
    const titleLink = url ? `<a href="${esc(url)}" target="_blank" rel="noopener">${esc(title)}</a>` : esc(title);
    const openLink = url ? `<a class="ann-open" href="${esc(url)}" target="_blank" rel="noopener" aria-label="${esc('查看公告原文：' + title)}">查看公告 ↗</a>` : '';
    const cat = it.category ? `<span class="ann-cat">${esc(it.category)}</span>` : '';
    div.innerHTML = `
      ${newsTimeHtml(item.time)}
      <div class="ann-body">
        <div class="ann-title">${titleLink}</div>
        <div class="ann-meta"><span class="ann-company">${esc(it.name)} ${esc(code)}</span>${cat}${openLink}</div>
      </div>
      ${starHtml(item)}`;
    fragment.appendChild(div);
  }
  box.appendChild(fragment);
  setUpdated('ann-updated', data, items.length);
}

function renderFavs() {
  const box = $('favs');
  box.innerHTML = '';
  if (!favs.length) {
    box.innerHTML = '<div class="empty">还没有收藏，点任意消息右侧的 ☆ 即可收藏</div>';
    return;
  }
  for (const f of favs.slice().reverse()) {
    const item = { fid: f.fid, id: f.id, src: f.src, text: f.text, time: f.time, url: safeLink(f.url) };
    itemRegistry[item.fid] = item;
    const div = document.createElement('div');
    div.className = 'news-item';
    const text = item.url ? `<a href="${esc(item.url)}" target="_blank" rel="noopener">${esc(f.text)}</a>` : esc(f.text);
    div.innerHTML = `
      ${newsTimeHtml(f.time)}
      <div class="news-body"><div class="news-text">${text}<span class="news-src">${esc(f.src)}</span></div></div>
      ${starHtml(item)}`;
    box.appendChild(div);
  }
}

function onFavClick(e) {
  const btn = e.target.closest('.fav-btn');
  if (!btn) return;
  const item = itemRegistry[btn.dataset.fav];
  if (!item) return;
  const on = !btn.classList.contains('on');
  if (on) {
    favs.push({ fid: item.fid, id: item.id, src: item.src, text: item.text, time: item.time, url: item.url || '' });
  } else {
    favs = favs.filter((f) => f.fid !== item.fid);
  }
  saveFavs();
  document.querySelectorAll('.fav-btn').forEach((b) => {
    if (b.dataset.fav === item.fid) {
      b.classList.toggle('on', on);
      b.textContent = on ? '★' : '☆';
      b.title = on ? '取消收藏' : '收藏';
      b.setAttribute('aria-label', b.title);
    }
  });
  updateFavBadge();
  renderFavs();
}

function updateFavBadge() {
  const n = favs.length;
  $('fav-count').textContent = n;
  $('fav-count-head').textContent = n + ' 条';
}

function openDrawer(id, toggle, close) {
  if (activeDrawer) closeDrawer(false);
  const drawer = $(id);
  activeDrawer = { drawer, toggle: $(toggle) };
  drawer.inert = false;
  drawer.setAttribute('aria-hidden', 'false');
  drawer.classList.add('open');
  activeDrawer.toggle.setAttribute('aria-expanded', 'true');
  $('drawer-overlay').classList.add('open');
  document.body.classList.add('drawer-visible');
  $(close).focus();
}

function closeDrawer(restoreFocus = true) {
  if (!activeDrawer) return;
  const { drawer, toggle } = activeDrawer;
  activeDrawer = null;
  toggle.setAttribute('aria-expanded', 'false');
  if (restoreFocus) toggle.focus();
  drawer.classList.remove('open');
  drawer.setAttribute('aria-hidden', 'true');
  drawer.inert = true;
  $('drawer-overlay').classList.remove('open');
  document.body.classList.remove('drawer-visible');
}

const sources = [
  { key: 'cls', name: '市场热度', render: renderImportant, boxes: ['important'], labels: ['cls-updated'] },
  { key: 'news', name: '财经快讯', render: (data) => { renderCompany(data); renderNews(data); }, boxes: ['news', 'company'], labels: ['news-updated', 'company-updated'] },
  { key: 'ann', name: '公司公告', render: renderAnn, boxes: ['announcements'], labels: ['ann-updated'] },
];

function compareData(left, right) {
  return timestamp(left?.updated) - timestamp(right?.updated)
    || timestamp(left?.last_attempt) - timestamp(right?.last_attempt);
}

function seedSnapshots() {
  for (const source of sources) {
    const snapshot = window.__NEWS_SNAPSHOT__?.[source.key];
    if (Array.isArray(snapshot?.items) && snapshot.items.length) {
      source.data = snapshot;
      source.snapshot = true;
      source.render(snapshot);
    }
  }
}

async function readSource(source, manual) {
  const file = source.key + '.json';
  let latest = await fetchJSON('data/' + file).catch(() => null);
  if (!latest || Date.now() - timestamp(latest.updated) > STALE_MS
    || (manual && compareData(latest, source.data) <= 0)) {
    const direct = await fetchJSON(REPO_DATA + file).catch(() => null);
    if (direct && (!latest || compareData(direct, latest) > 0)) latest = direct;
  }
  source.readError = !latest;
  const previous = source.data;
  if (latest && (source.snapshot || !previous || compareData(latest, previous) > 0)) {
    source.render(latest);
    source.data = latest;
    source.snapshot = false;
  }
  if (!source.data) {
    for (const id of source.boxes) $(id).innerHTML = '<div class="empty">读取失败，请稍后重试</div>';
    for (const id of source.labels) {
      $(id).textContent = '读取失败';
      $(id).classList.add('is-stale');
    }
  } else if (Date.now() - timestamp(source.data.updated) > STALE_MS) {
    for (const id of source.labels) {
      const el = $(id);
      if (!el.classList.contains('is-stale')) el.textContent += ' · 更新延迟';
      el.classList.add('is-stale');
    }
  }
  return timestamp(source.data?.updated) > timestamp(previous?.updated);
}

function refreshAll(manual = false) {
  if (runningRefresh) return runningRefresh;
  const btn = $('refresh-btn');
  const label = $('refresh-label');
  const pill = $('connection');
  btn.disabled = true;
  btn.classList.add('spinning');
  label.textContent = '刷新中';
  runningRefresh = Promise.allSettled(sources.map((source) => readSource(source, manual)))
    .then((results) => {
      const changes = results.filter((result) => result.status === 'fulfilled' && result.value).length;
      const unread = sources.filter((source, i) => !source.data || source.readError || results[i].status === 'rejected');
      const delayed = sources.some((source) => source.data && (
        source.data.status === 'error' || Date.now() - timestamp(source.data.updated) > STALE_MS
      ));
      const partial = sources.some((source) => source.data?.status === 'partial');
      pill.className = 'status-pill ' + (unread.length === sources.length ? 'err'
        : unread.length || delayed || partial ? 'stale' : 'ok');
      pill.textContent = unread.length === sources.length ? '读取失败 · 保留已有数据'
        : unread.length ? '部分数据读取失败'
        : manual && changes ? (delayed || partial ? '已刷新 · 部分来源待更新' : '已读取新数据')
        : delayed ? (manual ? '暂无新数据 · 采集延迟' : '部分来源更新延迟')
        : partial ? '部分来源尚未完整更新'
        : manual ? '已检查 · 暂无新数据' : '数据更新正常';
      pill.title = sources.map((source) => `${source.name}：${formatUpdated(source.data?.updated)}`).join('\n');
    })
    .finally(() => {
      label.textContent = '刷新';
      btn.classList.remove('spinning');
      btn.disabled = false;
      runningRefresh = undefined;
    });
  return runningRefresh;
}

function tickClock() {
  const d = new Date();
  const p = (n) => String(n).padStart(2, '0');
  $('clock').textContent = `本地 ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}

function initSectionNav() {
  const nav = $('section-nav');
  const tabs = Array.from(nav.querySelectorAll('.section-tab'));
  const panels = tabs.map((tab) => document.querySelector('.' + tab.dataset.section));

  function activate(index) {
    document.documentElement.classList.add('section-nav-ready');
    tabs.forEach((tab, i) => {
      const active = i === index;
      tab.classList.toggle('active', active);
      tab.setAttribute('aria-selected', String(active));
      tab.tabIndex = active ? 0 : -1;
      panels[i].classList.toggle('mobile-active', active);
    });
  }

  tabs.forEach((tab, index) => {
    tab.addEventListener('click', () => activate(index));
    tab.addEventListener('keydown', (event) => {
      if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
      event.preventDefault();
      const next = event.key === 'Home' ? 0
        : event.key === 'End' ? tabs.length - 1
          : (index + (event.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length;
      activate(next);
      tabs[next].focus();
    });
  });

  activate(0);
}

function init() {
  document.addEventListener('click', onFavClick);
  $('refresh-btn').addEventListener('click', () => refreshAll(true));
  $('fav-toggle').addEventListener('click', () => {
    renderFavs();
    openDrawer('fav-drawer', 'fav-toggle', 'drawer-close');
  });
  $('ann-toggle').addEventListener('click', () => openDrawer('ann-drawer', 'ann-toggle', 'ann-drawer-close'));
  $('drawer-close').addEventListener('click', closeDrawer);
  $('ann-drawer-close').addEventListener('click', closeDrawer);
  $('drawer-overlay').addEventListener('click', closeDrawer);
  document.addEventListener('keydown', (e) => {
    if (!activeDrawer) return;
    if (e.key === 'Escape') closeDrawer();
    if (e.key === 'Tab') {
      const controls = activeDrawer.drawer.querySelectorAll('button:not(:disabled), a[href]');
      const first = controls[0];
      const last = controls[controls.length - 1];
      if ((e.shiftKey && document.activeElement === first) || (!e.shiftKey && document.activeElement === last)) {
        e.preventDefault();
        (e.shiftKey ? last : first).focus();
      }
    }
  });
  $('clear-favs').addEventListener('click', () => {
    favs = [];
    saveFavs();
    document.querySelectorAll('.fav-btn').forEach((b) => {
      b.classList.remove('on');
      b.textContent = '☆';
      b.title = '收藏';
      b.setAttribute('aria-label', '收藏');
    });
    updateFavBadge();
    renderFavs();
  });
  renderFavs();
  updateFavBadge();
  initSectionNav();
  initTimeWindow();
  seedSnapshots();
  refreshAll();
  tickClock();
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshAll(); });
  setInterval(() => { if (!document.hidden) refreshAll(); }, 120000);
  setInterval(tickClock, 1000);
}

init();
