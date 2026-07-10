// ============================================================
// Эрудит — SPA-клиент
// ============================================================

// Web Audio API для звуков
const Audio = (function() {
  let ctx = null;
  let enabled = false;

  function init() {
    if (!ctx) {
      ctx = new (window.AudioContext || window.webkitAudioContext)();
    }
  }

  function playTone(freq, type = 'sine', duration = 0.1, vol = 0.1) {
    if (!enabled) return;
    try {
      init();
      if (ctx.state === 'suspended') ctx.resume();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = type;
      osc.frequency.setValueAtTime(freq, ctx.currentTime);
      gain.gain.setValueAtTime(vol, ctx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.01, ctx.currentTime + duration);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start();
      osc.stop(ctx.currentTime + duration);
    } catch(e) {}
  }

  function playTile() { playTone(600, 'sine', 0.08, 0.08); }
  function playPlace() { playTone(400, 'sine', 0.1, 0.06); }
  function playError() { playTone(150, 'sawtooth', 0.2, 0.08); }
  function playSuccess() { playTone(880, 'sine', 0.15, 0.08); setTimeout(() => playTone(1760, 'sine', 0.15, 0.08), 100); }
  function playClick() { playTone(1200, 'triangle', 0.05, 0.04); }
  function playChat() { playTone(600, 'triangle', 0.1, 0.06); }

  function setEnabled(on) { enabled = on; }

  return {
    tile: () => playTile(),
    place: () => playPlace(),
    error: () => playError(),
    success: () => playSuccess(),
    click: () => playClick(),
    chat: () => playChat(),
    enable: setEnabled
  };
})();

const LETTER_POINTS = {
  'А':1,'Б':3,'В':1,'Г':3,'Д':2,'Е':1,'Ж':5,'З':5,'И':1,'Й':4,
  'К':2,'Л':2,'М':2,'Н':1,'О':1,'П':2,'Р':1,'С':1,'Т':1,'У':2,
  'Ф':8,'Х':5,'Ц':5,'Ч':5,'Ш':8,'Щ':10,'Ъ':15,'Ы':4,'Ь':3,'Э':8,
  'Ю':8,'Я':3,'*':0,
};
const BONUSES = {
  'TW': [[0,0],[0,7],[0,14],[7,0],[7,14],[14,0],[14,7],[14,14]],
  'DW': [[1,1],[2,2],[3,3],[4,4],[10,10],[11,11],[12,12],[13,13],
         [1,13],[2,12],[3,11],[4,10],[10,4],[11,3],[12,2],[13,1],[7,7]],
  'TL': [[1,5],[1,9],[5,1],[5,5],[5,9],[5,13],[9,1],[9,5],[9,9],[9,13],[13,5],[13,9]],
  'DL': [[0,3],[0,11],[2,6],[2,8],[3,0],[3,7],[3,14],[6,2],[6,6],[6,8],[6,12],
         [7,3],[7,11],[8,2],[8,6],[8,8],[8,12],[11,0],[11,7],[11,14],
         [12,6],[12,8],[14,3],[14,11]],
};
const BONUS_MAP = {};
for (const [type, cells] of Object.entries(BONUSES)) {
  for (const [r, c] of cells) BONUS_MAP[`${r},${c}`] = type;
}

// ---------- Состояние клиента ----------
const state = {
  user: null,
  oauth: { google: false, discord: false },
  dictSize: 0,
  route: '',
  // Игровое
  ws: null,
  roomId: null,
  playerId: null,
  gameState: null,
  placements: [], // [{row, col, letter, blank}]
  selectedRackIdx: null,
  timerInterval: null,
  // Ожидание ответа сервера на commit-move (чтобы не отправить два раза)
  pendingCommit: false,
  // Уже показывали модалку конца игры — не дёргать её при каждом state-апдейте
  gameOverShown: false,
  // Прошлый пароль для комнаты (чтобы переподключиться без повторного ввода)
  pendingPassword: null,
};

// ---------- Пользовательские настройки (тема/скин/анимации/итд) ----------
const DEFAULT_PREFS = {
  theme: 'classic',
  skin: 'classic',
  anim: 'on',
  fontsize: 'md',      // sm | md | lg | xl
  fontface: 'modern',  // modern | serif | mono
  density: 'comfortable', // compact | comfortable
  sound: 'on',         // звуки фишек/уведомлений
  contrast: 'off',     // высокий контраст для слабого зрения
  confirm: 'off',      // спрашивать перед отправкой хода
  confetti: 'on',      // конфетти в конце партии
};
const prefs = (() => {
  try { return { ...DEFAULT_PREFS, ...JSON.parse(localStorage.getItem('prefs') || '{}') }; }
  catch { return { ...DEFAULT_PREFS }; }
})();
function savePrefs() { localStorage.setItem('prefs', JSON.stringify(prefs)); }
function applyPrefs() {
  const b = document.documentElement;
  b.setAttribute('data-theme', prefs.theme || 'classic');
  b.setAttribute('data-skin', prefs.skin || 'classic');
  // Всегда проставляем явное значение data-anim — это позволяет CSS
  // отличать «пользователь сказал включено» от «не выбрано», и тогда
  // системное prefers-reduced-motion не перетирает явный выбор.
  b.setAttribute('data-anim', prefs.anim === 'off' ? 'off' : 'on');
  b.setAttribute('data-fontsize', prefs.fontsize || 'md');
  b.setAttribute('data-fontface', prefs.fontface || 'modern');
  b.setAttribute('data-density',  prefs.density  || 'comfortable');
  b.setAttribute('data-contrast', prefs.contrast === 'on' ? 'on' : 'off');
  // Звуки можно включать/выключать на лету
  try { Audio.enable(prefs.sound !== 'off'); } catch {}
}
applyPrefs();

// ---------- Утилиты ----------
function $(sel, root = document) { return root.querySelector(sel); }
function $$(sel, root = document) { return [...root.querySelectorAll(sel)]; }
function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'class') el.className = v;
    else if (k === 'html') el.innerHTML = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2).toLowerCase(), v);
    else if (v !== false && v != null) el.setAttribute(k, v);
  }
  for (const c of children) {
    if (c == null || c === false) continue;
    el.appendChild(typeof c === 'string' ? document.createTextNode(c) : c);
  }
  return el;
}
function toast(message, error = false) {
  const t = $('#toast');
  t.textContent = message;
  t.className = 'toast' + (error ? ' err' : '');
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { t.classList.add('hidden'); }, 3000);
}
async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    credentials: 'include',
    ...opts,
  });
  if (!res.ok) {
    let msg = `Ошибка ${res.status}`;
    try { const j = await res.json(); msg = j.detail || msg; } catch {}
    throw new Error(msg);
  }
  return res.json();
}

// ---------- Аутентификация ----------
async function loadMe() {
  try {
    const data = await api('/auth/me');
    state.user = data.user;
    state.oauth = data.oauth || { google: false, discord: false };
  } catch {
    state.user = null;
  }
  renderNavUser();
}

function renderNavUser() {
  const el = $('#nav-user');
  if (state.user) {
    const avatar = avatarImg(state.user.avatar_url)
      || state.user.username.charAt(0).toUpperCase();
    el.innerHTML = `
      <a href="#/profile/${encodeURIComponent(state.user.username)}" class="user-link">
        <span class="avatar-sm">${avatar}</span>
        <span>${escapeHtml(state.user.username)}</span>
      </a>
      <button class="btn btn-icon btn-ghost" id="btn-logout" title="Выйти" aria-label="Выйти">
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
          <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/>
          <polyline points="16 17 21 12 16 7"/>
          <line x1="21" y1="12" x2="9" y2="12"/>
        </svg>
      </button>`;
    $('#btn-logout').onclick = async () => {
      await api('/auth/logout', { method: 'POST' });
      state.user = null;
      renderNavUser();
      go('/');
    };
  } else {
    el.innerHTML = `
      <a href="#/login" class="btn btn-ghost btn-sm">Войти</a>
      <a href="#/register" class="btn btn-primary btn-sm">Регистрация</a>`;
  }
}

// ---------- Роутер ----------
const routes = {
  '': renderHome,
  '/': renderHome,
  '/login': renderLogin,
  '/register': renderRegister,
  '/lobby': renderLobby,
  '/create': renderCreate,
  '/leaderboard': renderLeaderboard,
  '/rules': renderRules,
};

function go(path) { location.hash = '#' + path; }

// После успешного входа возвращаем пользователя туда, куда он шёл до гейта.
function goAfterLogin() {
  const dest = state.afterLogin;
  state.afterLogin = null;
  go(dest && dest !== '/login' && dest !== '/register' ? dest : '/lobby');
}

// Маршруты, требующие входа в аккаунт. Гостевой режим убран: играть
// (лобби, создание комнаты, игровой стол, присоединение) может только
// авторизованный пользователь. Витрина (главная, правила, рейтинг,
// просмотр чужих профилей) остаётся публичной.
function requiresAuth(hash) {
  if (hash.startsWith('/game/') || hash.startsWith('/join/')) return true;
  return hash === '/lobby' || hash === '/create';
}

async function route() {
  const hash = location.hash.replace(/^#/, '') || '/';
  state.route = hash;
  // Гейт авторизации: незалогиненного перенаправляем на вход, запомнив,
  // куда он хотел попасть, чтобы вернуть его туда после успешного входа.
  if (requiresAuth(hash) && !state.user) {
    state.afterLogin = hash;
    toast('Войдите в аккаунт, чтобы играть', true);
    return go('/login');
  }
  $$('.nav-links a').forEach(a => a.classList.toggle('active', a.getAttribute('href') === '#' + hash));
  // Маркируем body тегом маршрута, чтобы CSS мог различать «полноэкранные»
  // макеты (игра) и обычные страницы. Базовое имя — сегмент после '/'.
  const seg = hash.replace(/^\//, '').split('/')[0] || 'home';
  document.body.setAttribute('data-route', seg);

  // Отключаемся от WS, если уходим с игры
  if (!hash.startsWith('/game/') && state.ws) {
    state.ws.close();
    state.ws = null;
  }
  // Гасим игровой таймер, чтобы он не тикал на других страницах
  if (!hash.startsWith('/game/') && state.timerInterval) {
    clearInterval(state.timerInterval);
    state.timerInterval = null;
  }
  // Гасим автообновление лобби, если ушли с него
  if (hash !== '/lobby' && renderLobby._t) {
    clearInterval(renderLobby._t);
    renderLobby._t = null;
  }

  if (hash.startsWith('/game/')) {
    return renderGame(hash.slice('/game/'.length));
  }
  if (hash.startsWith('/join/')) {
    return renderJoin(hash.slice('/join/'.length));
  }
  if (hash.startsWith('/profile/')) {
    return renderProfile(hash.slice('/profile/'.length));
  }
  const fn = routes[hash] || renderNotFound;
  fn();
}

function renderNotFound() {
  document.body.setAttribute('data-route', 'notfound');
  $('#app').innerHTML = `
    <section class="error-page">
      <div class="error-code">404</div>
      <div class="error-tiles" aria-hidden="true">
        <span>Н<small>1</small></span><span>Е<small>1</small></span><span>Т<small>2</small></span>
      </div>
      <h1 class="error-title">Такой страницы нет в словаре</h1>
      <p class="error-text">Возможно, ссылка устарела или вы ошиблись адресом. Вернёмся к игре?</p>
      <div class="error-actions">
        <a class="btn btn-primary" href="#/">На главную</a>
        <a class="btn btn-ghost" href="#/lobby">В лобби</a>
      </div>
    </section>`;
}

window.addEventListener('hashchange', route);

// ---------- Рендер страниц ----------

function useTemplate(id) {
  const tpl = document.getElementById(id);
  const node = tpl.content.cloneNode(true);
  const app = $('#app');
  app.innerHTML = '';
  app.appendChild(node);
}

function renderHome() {
  useTemplate('tpl-home');
  $('#home-dict').textContent = state.dictSize.toLocaleString('ru-RU');
  $('#hero-dict-size').textContent = state.dictSize.toLocaleString('ru-RU');
  // Мини-доска на фоне
  const mb = $('#mini-board');
  if (mb) {
    const words = [
      { row: 7, col: 3, dir: 'h', text: 'ЭРУДИТ' },
      { row: 9, col: 2, dir: 'h', text: 'СЛОВАРЬ' },
      { row: 7, col: 7, dir: 'v', text: 'ИГРА' },
    ];
    const occupied = {};
    for (const w of words) {
      for (let i = 0; i < w.text.length; i++) {
        const r = w.dir === 'h' ? w.row : w.row + i;
        const c = w.dir === 'h' ? w.col + i : w.col;
        occupied[`${r},${c}`] = w.text[i];
      }
    }
    for (let r = 0; r < 15; r++) for (let c = 0; c < 15; c++) {
      const d = document.createElement('div');
      const key = `${r},${c}`;
      if (occupied[key]) { d.className = 'ft'; d.textContent = occupied[key]; }
      else if (BONUS_MAP[key] === 'TW') d.className = 'btw';
      else if (BONUS_MAP[key] === 'DW') d.className = 'bdw';
      else if (BONUS_MAP[key] === 'TL') d.className = 'btl';
      else if (BONUS_MAP[key] === 'DL') d.className = 'bdl';
      mb.appendChild(d);
    }
  }
  api('/api/rooms').then(r => {
    $('#home-rooms').textContent = r.rooms.length;
  }).catch(() => {});
  // Свежая статистика и слово дня
  api('/api/stats').then(s => {
    if ($('#home-online')) $('#home-online').textContent = s.online_players ?? 0;
    if ($('#home-active')) $('#home-active').textContent = s.active_games ?? 0;
    if (s.dictionary_size && $('#home-dict')) {
      $('#home-dict').textContent = Number(s.dictionary_size).toLocaleString('ru-RU');
    }
    // «Слово дня» временно отключено (разметка закомментирована в index.html).
    // const wod = s.word_of_the_day;
    // const wrap = $('#word-of-day-wrap');
    // if (wod && wrap) {
    //   $('#wod-word').textContent = String(wod).toUpperCase();
    //   wrap.hidden = false;
    //   $('#wod-define').onclick = () => showDefinition(wod);
    // }
  }).catch(() => {});
  // Быстрая игра
  const qp = $('#btn-quickplay');
  if (qp) {
    qp.onclick = async () => {
      if (!state.user) {
        state.afterLogin = '/lobby';
        toast('Сначала войдите в аккаунт', true);
        go('/login');
        return;
      }
      qp.disabled = true;
      const prev = qp.textContent;
      qp.textContent = 'Ищу комнату…';
      try {
        const r = await api('/api/rooms/quickplay', { method: 'POST' });
        if (r && r.room_id) {
          go('/game/' + r.room_id);
        } else {
          throw new Error('Не удалось подобрать комнату');
        }
      } catch (e) {
        toast(e.message || 'Ошибка быстрой игры', true);
        qp.disabled = false;
        qp.textContent = prev;
      }
    };
  }
}

function renderOauthButtons(host) {
  const box = $(host);
  if (!box) return;
  box.innerHTML = '';
  const buttons = [
    { id: 'google', label: 'Войти через Google',
      icon: `<svg viewBox="0 0 48 48"><path fill="#4285F4" d="M45 24c0-1.6-.1-3.1-.4-4.5H24v9h11.8c-.5 2.8-2 5.1-4.3 6.7v5.5h7C42.7 36.9 45 31 45 24z"/><path fill="#34A853" d="M24 46c5.8 0 10.7-1.9 14.3-5.2l-7-5.5c-2 1.3-4.4 2-7.3 2-5.6 0-10.4-3.8-12.1-8.9H4.7v5.6C8.3 41.5 15.6 46 24 46z"/><path fill="#FBBC05" d="M11.9 28.4c-.4-1.3-.7-2.7-.7-4.4s.3-3.1.7-4.4v-5.6H4.7C3 17.3 2 20.5 2 24s1 6.7 2.7 10l7.2-5.6z"/><path fill="#EA4335" d="M24 10.2c3.2 0 6 1.1 8.2 3.2l6.2-6.2C34.7 3.8 29.8 2 24 2 15.6 2 8.3 6.5 4.7 13.6l7.2 5.6c1.7-5.1 6.5-8.9 12.1-9z"/></svg>`,
      url: '/auth/google/login' },
    { id: 'discord', label: 'Войти через Discord',
      icon: `<svg viewBox="0 0 24 24" fill="#5865F2"><path d="M20.3 4.37A19.8 19.8 0 0 0 15.4 3l-.2.3a15 15 0 0 1 4.3 2.1 18 18 0 0 0-6-1.4l-.1.1c-3.6-.1-5.9.8-5.9.8l-.1.1A14 14 0 0 1 3.5 7a16.7 16.7 0 0 0 4.2-2 19 19 0 0 0-4.9 1.3C1.1 8.7 0 13.1 0 17.3c2 2.5 5 4.2 5 4.2l.9-1.2a10 10 0 0 1-2.5-1.3l.5-.4A12.7 12.7 0 0 0 12 20a13 13 0 0 0 8.1-1.4l.5.4c-.8.6-1.7 1-2.5 1.3l.9 1.2c0 0 3-1.7 5-4.2.2-3.8-1.1-8.4-3.7-13zM8 15c-1 0-1.8-.9-1.8-2s.8-2 1.8-2 1.8.9 1.8 2-.8 2-1.8 2zm8 0c-1 0-1.8-.9-1.8-2s.8-2 1.8-2 1.8.9 1.8 2-.8 2-1.8 2z"/></svg>`,
      url: '/auth/discord/login' },
  ];
  for (const b of buttons) {
    const enabled = state.oauth[b.id];
    const el = h('a', {
      class: 'btn-oauth ' + b.id + (enabled ? '' : ' disabled'),
      href: enabled ? b.url : 'javascript:void(0)',
      onclick: enabled ? null : (e) => { e.preventDefault(); toast(`${b.label} не настроен на сервере`, true); },
      html: b.icon + `<span>${b.label}</span>`,
    });
    box.appendChild(el);
  }
}

function renderLogin() {
  useTemplate('tpl-login');
  renderOauthButtons('#oauth-buttons');
  // Показать OAuth-ошибку (редирект /#/login?oauth_error=...)
  const m = location.hash.match(/oauth_error=([^&]+)/);
  if (m) {
    const map = {
      state: 'Сессия OAuth истекла, попробуйте ещё раз',
      access_denied: 'Вы отклонили авторизацию',
      internal: 'Внутренняя ошибка OAuth — проверьте client_id/secret',
      no_code: 'Провайдер не вернул код авторизации',
      no_token: 'Не удалось обменять код на токен',
      no_id: 'Провайдер не вернул идентификатор пользователя',
    };
    toast(map[m[1]] || `OAuth ошибка: ${m[1]}`, true);
    history.replaceState(null, '', '#/login');
  }
  $('#login-form').onsubmit = async (e) => {
    e.preventDefault();
    const data = Object.fromEntries(new FormData(e.target));
    try {
      await api('/auth/login', { method: 'POST', body: JSON.stringify(data) });
      await loadMe();
      toast('Вход выполнен');
      goAfterLogin();
    } catch (err) { toast(err.message, true); }
  };
}

function renderRegister() {
  useTemplate('tpl-register');
  renderOauthButtons('#oauth-buttons');
  $('#register-form').onsubmit = async (e) => {
    e.preventDefault();
    const data = Object.fromEntries(new FormData(e.target));
    try {
      await api('/auth/register', { method: 'POST', body: JSON.stringify(data) });
      await loadMe();
      toast('Аккаунт создан!');
      goAfterLogin();
    } catch (err) { toast(err.message, true); }
  };
}

async function renderLobby() {
  useTemplate('tpl-lobby');
  // Восстановить последнее состояние фильтра приватных
  const hidePriv = localStorage.getItem('lobby:hidePrivate') === '1';
  $('#filter-hide-private').checked = hidePriv;

  async function refresh() {
    const data = await api('/api/rooms');
    const rooms = data.rooms;
    const grid = $('#rooms-grid');
    const empty = $('#rooms-empty');

    const search = $('#filter-search').value.toLowerCase();
    const fScore = $('#filter-score').value;
    const fTime = $('#filter-time').value;
    const fSlots = $('#filter-slots').value;
    const hidePrivate = $('#filter-hide-private').checked;
    localStorage.setItem('lobby:hidePrivate', hidePrivate ? '1' : '0');

    const filtered = rooms.filter(r => {
      if (search && !r.name.toLowerCase().includes(search)) return false;
      if (fScore && String(r.max_score) !== fScore) return false;
      if (fTime !== '' && fTime !== '') {
        if (fTime === '0' && r.turn_seconds !== 0) return false;
        else if (fTime !== '0' && r.turn_seconds > Number(fTime) && r.turn_seconds !== 0) return false;
      }
      if (fSlots === 'free' && r.players >= r.max_players) return false;
      if (hidePrivate && r.private) return false;
      return true;
    });

    grid.innerHTML = '';
    // Анимируем появление карточек только при первом показе, чтобы они не
    // «мигали» на каждом автообновлении (раз в 5 сек).
    const animate = !refresh._shown;
    refresh._shown = true;
    if (filtered.length === 0) {
      empty.classList.remove('hidden');
    } else {
      empty.classList.add('hidden');
      filtered.forEach((r, ri) => {
        const timeStr = r.turn_seconds === 0 ? '∞' : `${Math.round(r.turn_seconds/60*10)/10} мин`;
        const slots = [];
        for (let i = 0; i < r.max_players; i++) {
          const filled = i < r.players;
          slots.push(`<div class="slot ${filled ? 'filled' : ''}">${filled ? '●' : ''}</div>`);
        }
        const children = [
          h('div', { class: 'room-card-header' },
            h('h3', {}, r.name),
            h('span', { class: 'badge ' + (r.started ? 'status' : '') }, r.started ? '🔴 Идёт' : '🟢 Открыта'),
          ),
          h('div', { class: 'room-meta' },
            h('span', { class: 'badge score' }, `До ${r.max_score} очков`),
            h('span', { class: 'badge time' }, `⏱ ${timeStr}`),
            r.private ? h('span', { class: 'badge private', title: r.has_password ? 'Приватная, с паролем' : 'Приватная' },
              r.has_password ? '🔒 Пароль' : '🔒 Приватная') : null,
          ),
          h('div', { class: 'players-strip', html:
            slots.join('') +
            ` <span style="color:var(--text-muted);font-size:var(--fs-xs);margin-left:6px">${r.players}/${r.max_players}</span>` }),
        ];
        const card = h('div',
          { class: 'room-card' + (r.private ? ' private' : '') + (animate ? ' card-enter' : ''),
            style: animate ? `--reveal-delay:${Math.min(ri * 0.04, 0.4).toFixed(2)}s` : null,
            onclick: () => joinRoom(r) },
          ...children,
        );
        grid.appendChild(card);
      });
    }
  }

  $('#btn-refresh').onclick = refresh;
  $$('.filter-bar input, .filter-bar select').forEach(el => el.oninput = refresh);
  refresh();
  // Авто-обновление
  clearInterval(renderLobby._t);
  renderLobby._t = setInterval(refresh, 5000);
}

function renderCreate() {
  useTemplate('tpl-create');
  const privEl = $('#create-private');
  const pwdWrap = $('#create-password-wrap');
  const pwdInp = $('#create-password');
  const syncPwd = () => {
    pwdWrap.classList.toggle('hidden', !privEl.checked);
    if (!privEl.checked) pwdInp.value = '';
  };
  privEl.addEventListener('change', syncPwd);

  $('#create-form').onsubmit = async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const isPrivate = fd.get('private') === 'on';
    const password = (fd.get('password') || '').toString().trim();
    if (isPrivate && !password) {
      toast('Укажите пароль для приватной комнаты', true);
      pwdInp.focus();
      return;
    }
    const payload = {
      name: fd.get('name'),
      max_score: Number(fd.get('max_score')),
      turn_seconds: Number(fd.get('turn_seconds')),
      min_players: Number(fd.get('min_players')),
      max_players: Number(fd.get('max_players')),
      private: isPrivate,
      password: isPrivate ? password : '',
      allow_two_letter_words: fd.get('allow_two_letter_words') === 'on',
    };
    if (payload.min_players > payload.max_players) {
      toast('Минимум игроков не может быть больше максимума', true);
      return;
    }
    try {
      const data = await api('/api/rooms', { method: 'POST', body: JSON.stringify(payload) });
      // Владелец приватной комнаты не должен вводить пароль при входе
      if (isPrivate) state.pendingPassword = password;
      go('/game/' + data.room_id);
    } catch (err) { toast(err.message, true); }
  };
}

// Приглашение в комнату. Принимаем объект-комнату (из списка) или id-строку.
async function joinRoom(roomOrId) {
  const room = typeof roomOrId === 'string' ? null : roomOrId;
  const id = room ? room.id : roomOrId;
  if (room && room.has_password) {
    // Проверим, нет ли уже сохранённого пароля (если я уже заходил)
    const saved = state.pendingPassword;
    if (!saved) {
      return go('/join/' + id);
    }
  }
  go('/game/' + id);
}

// Страница "Войти в комнату по ссылке" — спрашиваем пароль при необходимости.
async function renderJoin(roomId) {
  useTemplate('tpl-join');
  let info = null;
  try { info = await api('/api/rooms/' + encodeURIComponent(roomId)); }
  catch (err) {
    $('#join-room-name').textContent = 'Комната не найдена или уже закрыта.';
    $('#join-form').classList.add('hidden');
    return;
  }
  $('#join-room-name').textContent = `Комната «${info.name}» · ${info.players}/${info.max_players} игрока`;
  if (!info.has_password) {
    // Пароль не нужен — сразу входим
    $('#join-pwd-hint').textContent = '(не требуется)';
    $('#join-password').disabled = true;
    $('#join-password').placeholder = 'Вход без пароля';
    $('#join-form').onsubmit = (e) => { e.preventDefault(); go('/game/' + roomId); };
    // Автопереход через 250мс чтобы пользователь увидел подпись
    setTimeout(() => go('/game/' + roomId), 250);
    return;
  }
  $('#join-pwd-hint').textContent = '(комната защищена)';
  $('#join-form').onsubmit = (e) => {
    e.preventDefault();
    const pwd = $('#join-password').value.trim();
    if (!pwd) { toast('Введите пароль', true); return; }
    state.pendingPassword = pwd;
    go('/game/' + roomId);
  };
}

async function renderLeaderboard() {
  useTemplate('tpl-leaderboard');
  const sortEl = $('#lb-sort');
  const load = async () => {
    const data = await api('/api/leaderboard?sort=' + sortEl.value + '&limit=50');
    const body = $('#lb-body');
    body.innerHTML = '';
    data.users.forEach((u, i) => {
      const rankClass = i < 3 ? `rank-${i+1}` : '';
      const row = h('tr', {
        class: 'lb-row-enter',
        style: `--reveal-delay:${Math.min(i * 0.03, 0.5).toFixed(2)}s`,
        onclick: () => go('/profile/' + u.username),
      },
        h('td', { class: rankClass }, i < 3 ? ['🥇','🥈','🥉'][i] : String(i + 1)),
        h('td', {}, u.username),
        h('td', {}, String(u.stats.elo)),
        h('td', {}, String(u.stats.games_won)),
        h('td', {}, String(u.stats.games_played)),
        h('td', {}, String(u.stats.best_score)),
        h('td', {}, u.stats.best_word ? `${u.stats.best_word} (${u.stats.best_word_score})` : '—'),
      );
      body.appendChild(row);
    });
  };
  sortEl.onchange = load;
  load();
}

async function renderProfile(username) {
  useTemplate('tpl-profile');
  try {
    const data = await api('/api/users/' + encodeURIComponent(username));
    const u = data.user;
    const s = u.stats;
    $('#profile-username').textContent = u.username;
    $('#profile-provider').textContent = u.provider === 'local' ? 'Локальный аккаунт' : `Через ${u.provider}`;
    $('#profile-bio').textContent = data.bio || '';
    $('#profile-elo').textContent = s.elo;

    const actions = $('#profile-actions');
    actions.innerHTML = '';
    const shareUrl = location.origin + '/u/' + encodeURIComponent(u.username);
    actions.appendChild(h('button', {
      class: 'btn btn-secondary',
      onclick: async () => {
        try { await navigator.clipboard.writeText(shareUrl); toast('Ссылка скопирована'); }
        catch { toast(shareUrl); }
      }
    }, '🔗 Поделиться ссылкой'));
    const isOwn = state.user && state.user.username === u.username;
    if (isOwn) {
      actions.appendChild(h('button', {
        class: 'btn btn-primary',
        onclick: () => editProfile(u, data.bio || '')
      }, '⚙️ Настройки профиля'));
    }
    const av = $('#profile-avatar');
    const avImg = avatarImg(u.avatar_url);
    if (avImg) av.innerHTML = avImg;
    else av.textContent = u.username.charAt(0).toUpperCase();

    const winRate = s.games_played ? Math.round(s.games_won / s.games_played * 100) : 0;
    const stats = [
      { ic: '🎲', lbl: 'Игр сыграно', val: s.games_played },
      { ic: '🏆', lbl: 'Побед', val: s.games_won },
      { ic: '📈', lbl: 'Процент побед', val: s.games_played ? winRate + '%' : '—', hot: true },
      { ic: '⭐', lbl: 'Рекорд очков', val: s.best_score },
      { ic: '∑', lbl: 'Всего очков', val: s.total_score },
      { ic: '📝', lbl: 'Слов выложено', val: s.total_words },
      { ic: '🔤', lbl: 'Лучшее слово', val: s.best_word || '—' },
      { ic: '💎', lbl: 'Очков за слово', val: s.best_word_score },
    ];
    const grid = $('#stats-grid');
    grid.innerHTML = '';
    stats.forEach((st, i) => {
      grid.appendChild(h('div', {
        class: 'stat-tile' + (st.hot ? ' stat-tile-hot' : ''),
        style: `--reveal-delay:${(i * 0.05).toFixed(2)}s`,
      },
        h('div', { class: 'stat-ic', html: st.ic }),
        h('div', { class: 'val' }, String(st.val)),
        h('div', { class: 'lbl' }, st.lbl)));
    });
    const hist = $('#profile-history');
    hist.innerHTML = '';
    if (!data.history.length) {
      hist.innerHTML = '<p class="muted">Пока нет сыгранных партий</p>';
    } else {
      data.history.forEach((g, i) => {
        const d = new Date(g.finished_at || g.started_at);
        hist.appendChild(h('div', {
          class: 'history-row' + (g.is_winner ? ' won' : ''),
          style: `--reveal-delay:${(i * 0.04).toFixed(2)}s`,
        },
          h('div', { class: 'h-outcome' }, g.is_winner ? '🏆' : '·'),
          h('div', { class: 'h-room' },
            h('div', { class: 'h-room-name' }, g.room_name),
            h('div', { class: 'h-date' }, d.toLocaleDateString('ru-RU'))),
          h('div', { class: 'h-score' }, String(g.final_score)),
          h('div', { class: 'h-result ' + (g.is_winner ? 'win' : 'lose') },
            g.is_winner ? 'Победа' : 'Поражение'),
        ));
      });
    }
  } catch (err) {
    $('#app').innerHTML = `<div class="empty-state"><h3>Пользователь не найден</h3><p>${err.message}</p></div>`;
  }
}

function editProfile(user, currentBio) {
  const isLocal = (user.provider || 'local') === 'local';
  const overlay = h('div', { class: 'modal profile-edit-modal' });
  overlay.innerHTML = `
    <div class="modal-card glass settings-card">
      <div class="settings-head">
        <h3>⚙️ Настройки профиля</h3>
        <button class="btn-icon btn-ghost" data-close aria-label="Закрыть">✕</button>
      </div>
      <form class="form" id="profile-edit-form">
        <label>Аватар (ссылка на картинку)
          <input name="avatar_url" type="url" placeholder="https://…/avatar.png"
                 autocomplete="off" value="${user.avatar_url ? user.avatar_url.replace(/"/g, '&quot;') : ''}">
          <small>Оставьте пустым, чтобы показывать первую букву имени.</small>
        </label>
        <label>О себе
          <textarea name="bio" rows="3" maxlength="500" placeholder="Пара слов о себе">${(currentBio || '').replace(/</g, '&lt;')}</textarea>
        </label>
        ${isLocal ? `
        <div class="settings-label" style="margin-top:var(--s-2)">Смена пароля</div>
        <label>Текущий пароль
          <input name="current_password" type="password" autocomplete="current-password" placeholder="Только если меняете пароль">
        </label>
        <label>Новый пароль
          <input name="new_password" type="password" autocomplete="new-password" minlength="6" placeholder="Не короче 6 символов">
        </label>` : `<small class="muted">Пароль недоступен: аккаунт через ${user.provider}.</small>`}
        <div class="form-actions">
          <button type="button" class="btn btn-ghost" data-close>Отмена</button>
          <button type="submit" class="btn btn-primary">Сохранить</button>
        </div>
      </form>
    </div>`;
  document.body.appendChild(overlay);

  const close = () => overlay.remove();
  overlay.addEventListener('click', (e) => {
    if (e.target === overlay || e.target.closest('[data-close]')) close();
  });

  overlay.querySelector('#profile-edit-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const payload = {
      avatar_url: (fd.get('avatar_url') || '').trim(),
      bio: (fd.get('bio') || '').slice(0, 500),
    };
    const newPwd = (fd.get('new_password') || '').trim();
    if (newPwd) {
      payload.new_password = newPwd;
      payload.current_password = fd.get('current_password') || '';
    }
    const btn = e.target.querySelector('button[type="submit"]');
    btn.disabled = true;
    try {
      await api('/api/profile', { method: 'POST', body: JSON.stringify(payload) });
      toast('Профиль обновлён');
      close();
      await loadMe();
      renderNavUser();
      renderProfile(state.user.username);
    } catch (err) {
      toast(err.message || 'Не удалось сохранить', true);
      btn.disabled = false;
    }
  });
}

function renderRules() {
  useTemplate('tpl-rules');
}

// =====================================================
// Игровой экран
// =====================================================

async function renderGame(roomId) {
  useTemplate('tpl-game');
  state.roomId = roomId;
  state.placements = [];
  state.gameState = null;
  state.pendingCommit = false;
  state.gameOverShown = false;
  if (state.countdownTimer) { clearInterval(state.countdownTimer); state.countdownTimer = null; }

  // Включаем аудио по первому клику — но только если в настройках разрешено
  document.addEventListener('click', () => {
    Audio.enable(prefs.sound !== 'off');
  }, { once: true });

  // Кэшированный player_id
  const savedPid = localStorage.getItem('pid:' + roomId);

  // Настроить кнопки
  $('#btn-leave').onclick = () => go('/lobby');
  $('#btn-start').onclick = () => send({ type: 'start' });
  const readyBtn = $('#btn-ready');
  if (readyBtn) {
    readyBtn.onclick = () => {
      const me = (state.gameState && state.gameState.players || [])
        .find(p => p.id === state.playerId);
      const next = !(me && me.ready);
      send({ type: 'ready', ready: next });
    };
  }
  $('#btn-commit').onclick = commitMove;
  $('#btn-check').onclick = checkMove;
  $('#btn-recall').onclick = recallTiles;
  $('#btn-shuffle').onclick = shuffleRack;
  $('#btn-pass').onclick = () => { if (confirm('Пропустить ход?')) send({ type: 'pass' }); };
  $('#btn-exchange').onclick = openExchangeModal;
  $('#btn-invite').onclick = copyInviteLink;
  const addBotBtn = $('#btn-add-bot');
  if (addBotBtn) {
    addBotBtn.onclick = () => {
      const diffEl = $('#bot-difficulty');
      const difficulty = diffEl ? diffEl.value : 'medium';
      send({ type: 'add_bot', difficulty });
    };
  }
  $('#chat-form').onsubmit = (e) => {
    e.preventDefault();
    const inp = $('#chat-input');
    const text = inp.value.trim();
    if (text) { send({ type: 'chat', text }); inp.value = ''; }
  };

  // Построить доску
  buildBoardGrid();

  // Гостевой режим убран: на игровой стол попадают только авторизованные
  // (роутер-гейт это гарантирует). Имя берём из аккаунта; на всякий случай
  // подстраховываемся редиректом, если состояние рассинхронизировано.
  if (!state.user) {
    state.afterLogin = '/game/' + roomId;
    toast('Войдите в аккаунт, чтобы играть', true);
    return go('/login');
  }
  const name = state.user.username;

  // Подключение WebSocket
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  const ws = new WebSocket(`${proto}//${location.host}/ws/${roomId}`);
  state.ws = ws;

  ws.onopen = () => {
    const joinMsg = { type: 'join', name, player_id: savedPid };
    if (state.pendingPassword) joinMsg.password = state.pendingPassword;
    send(joinMsg);
  };

  ws.onmessage = (ev) => {
    let m;
    try { m = JSON.parse(ev.data); } catch { return; }
    if (m.type === 'joined') {
      state.playerId = m.player_id;
      localStorage.setItem('pid:' + roomId, m.player_id);
    } else if (m.type === 'state') {
      applyGameState(m.state);
    } else if (m.type === 'need_password') {
      // сервер попросил пароль — перекидываем на страницу ввода
      state.pendingPassword = null;
      go('/join/' + roomId);
    } else if (m.type === 'error') {
      toast(m.message, true);
      // Ход не принят — placements остаются на доске, чтобы игрок мог
      // подправить их. Снимаем «ожидание ответа».
      state.pendingCommit = false;
      updateCommitButtons();
    } else if (m.type === 'check_result') {
      showCheckResult(m);
    } else if (m.type === 'pong') { /* noop */ }
  };

  ws.onclose = () => {
    if (state.route === '/game/' + roomId) {
      toast('Соединение потеряно', true);
    }
  };

  // Пинги
  const pingInterval = setInterval(() => {
    if (ws.readyState === WebSocket.OPEN) send({ type: 'ping' });
  }, 25000);
  ws.addEventListener('close', () => clearInterval(pingInterval));

  // Локальный таймер
  startTimerTicker();
}

function send(obj) {
  if (!state.ws || state.ws.readyState !== WebSocket.OPEN) return;
  state.ws.send(JSON.stringify(obj));
}

function buildBoardGrid() {
  const b = $('#board');
  if (!b) return;
  b.innerHTML = '';
  for (let r = 0; r < 15; r++) {
    for (let c = 0; c < 15; c++) {
      const key = `${r},${c}`;
      const bonus = BONUS_MAP[key];
      const classes = ['cell'];
      if (r === 7 && c === 7) classes.push('center');
      if (bonus === 'TW') classes.push('tw');
      else if (bonus === 'DW' && !(r === 7 && c === 7)) classes.push('dw');
      else if (bonus === 'TL') classes.push('tl');
      else if (bonus === 'DL') classes.push('dl');
      const cell = h('div', { class: classes.join(' '), 'data-r': r, 'data-c': c });
      // Центр — только звёздочка (через ::before), без текста бонуса
      if (r === 7 && c === 7) {
        // пусто
      } else if (bonus === 'TW') cell.textContent = '×3';
      else if (bonus === 'DW') cell.textContent = '×2';
      else if (bonus === 'TL') cell.textContent = '×3';
      else if (bonus === 'DL') cell.textContent = '×2';
      cell.addEventListener('dragover', (e) => { e.preventDefault(); cell.classList.add('drop-target'); });
      cell.addEventListener('dragleave', () => cell.classList.remove('drop-target'));
      cell.addEventListener('drop', (e) => {
        e.preventDefault();
        cell.classList.remove('drop-target');
        const idx = Number(e.dataTransfer.getData('text/plain'));
        placeTile(idx, r, c);
      });
      cell.addEventListener('click', () => onCellClick(r, c));
      b.appendChild(cell);
    }
  }
}

function applyGameState(s) {
  state.gameState = s;

  // Реванш: новая партия началась (или сбросилась в лобби) — закрыть итоговую
  // модалку и сбросить флаг, чтобы при следующем финале она снова показалась.
  if (!s.finished) {
    state.gameOverShown = false;
    const goModal = $('#modal-gameover');
    if (goModal && !goModal.classList.contains('hidden')) {
      goModal.classList.add('hidden');
    }
  }

  // Сверяем placements с серверной доской: если клетка стала постоянной —
  // значит сервер принял наш ход, и эту «новую» фишку можно убрать
  // из временного списка. Так мы НЕ теряем placements при ошибке
  // (тогда server прислал только 'error' и state не обновлял), но
  // чисто убираем их, когда ход действительно зачтён.
  if (state.placements.length) {
    state.placements = state.placements.filter(p =>
      !(s.board[p.row] && s.board[p.row][p.col])
    );
    // Если все фишки "уехали" в доску — сбрасываем ожидание ответа
    if (state.placements.length === 0) {
      state.pendingCommit = false;
    }
  } else {
    state.pendingCommit = false;
  }

  // Обновить заголовок
  $('#room-title').textContent = s.name;
  const meta = [];
  meta.push(`до ${s.max_score} очков`);
  meta.push(`${s.players.length}/${s.max_players} игроков`);
  if (s.turn_seconds) meta.push(`⏱ ${Math.round(s.turn_seconds/60*10)/10} мин/ход`);
  if (s.allow_two_letter_words === false) meta.push('без 2-букв. слов');
  $('#room-meta').textContent = meta.join(' · ');

  // Таймер
  updateTimerVisual();

  // Доска
  renderBoard(s.board, state.placements);

  // Счётчики
  renderScoreboard(s);

  // Ходы
  renderHistory(s.history);

  // Чат
  renderChat(s.chat);

  // Стойка
  renderRack(s);

  // Кнопки управления
  const isMyTurn = s.current_player_id === state.playerId;
  const canAct = s.started && !s.finished && isMyTurn;

  const isOwner = s.owner_player_id === state.playerId;
  const inLobby = !s.started && !s.finished;
  $('#btn-start').classList.toggle('hidden', !inLobby || !isOwner);

  // Кнопка готовности — для всех в лобби
  const readyBtn = $('#btn-ready');
  if (readyBtn) {
    const me = s.players.find(p => p.id === state.playerId);
    const iAmReady = !!(me && me.ready);
    readyBtn.classList.toggle('hidden', !inLobby);
    readyBtn.textContent = iAmReady ? '✓ Готов' : 'Я готов';
    readyBtn.classList.toggle('btn-primary', iAmReady);
    readyBtn.classList.toggle('btn-secondary', !iAmReady);
  }

  // Оверлей обратного отсчёта
  updateCountdown(s);

  $('#btn-commit').classList.toggle('hidden', !canAct);
  const chk = $('#btn-check');
  if (chk) chk.classList.toggle('hidden', !canAct);
  $('#btn-recall').classList.toggle('hidden', !canAct);
  $('#btn-shuffle').classList.toggle('hidden', !canAct);
  $('#btn-pass').classList.toggle('hidden', !canAct);
  $('#btn-exchange').classList.toggle('hidden', !canAct);
  updateCommitButtons();

  $('#bag-count').textContent = s.bag_size;

  // Баннер хода
  const banner = $('#turn-banner');
  if (s.started && !s.finished) {
    const cur = s.players.find(p => p.id === s.current_player_id);
    if (cur) {
      banner.textContent = isMyTurn ? '▸ Ваш ход!' : `Ход: ${cur.name}`;
      banner.classList.add('show');
    }
  } else {
    banner.classList.remove('show');
  }

  // Превью валидации
  updateMovePreview();

  // Управление ботами: видно владельцу до старта игры
  const botCtl = $('#bot-controls');
  if (botCtl) {
    const seatsLeft = s.max_players - s.players.length;
    const canManageBots = isOwner && !s.started && !s.finished && seatsLeft > 0;
    botCtl.classList.toggle('hidden', !canManageBots);
  }

  // Конец игры — показываем модалку только один раз за партию
  if (s.finished && !state.gameOverShown) {
    state.gameOverShown = true;
    showGameOver(s);
  }
}

// Обратный отсчёт автостарта в лобби
function updateCountdown(s) {
  const overlay = $('#countdown-overlay');
  const numEl = $('#countdown-num');
  if (!overlay || !numEl) return;
  const active = !s.started && !s.finished && s.countdown_deadline;
  if (!active) {
    overlay.classList.add('hidden');
    if (state.countdownTimer) { clearInterval(state.countdownTimer); state.countdownTimer = null; }
    return;
  }
  // дедлайн в unix-секундах (как на сервере) — считаем локально каждые 100мс
  const deadlineMs = s.countdown_deadline * 1000;
  const tick = () => {
    const left = Math.max(0, (deadlineMs - Date.now()) / 1000);
    numEl.textContent = String(Math.ceil(left));
    if (left <= 0 && state.countdownTimer) {
      clearInterval(state.countdownTimer);
      state.countdownTimer = null;
    }
  };
  overlay.classList.remove('hidden');
  if (state.countdownTimer) clearInterval(state.countdownTimer);
  tick();
  state.countdownTimer = setInterval(tick, 100);
}

// Подсчёт валидных клеток для размещения (проверка соседей и слов)
function getValidCells(s, letter) {
  if (!s || !s.board) return new Set();
  const valid = new Set();
  const myBoard = s.board;
  const rack = s.you ? s.you.rack : [];
  const hasLetter = rack.includes(letter);
  const center = { r: 7, c: 7 };

  // Сначала проверяем, где можно поставить первую фишку (через центр)
  if (!hasLetter && s.placements.length === 0) {
    // Для первой буквы — только центр
    return new Set([`${center.r},${center.c}`]);
  }

  // Проверяем, где можно поставить выбранную букву
  const placedCells = {};
  for (const p of s.placements || []) {
    placedCells[`${p.row},${p.col}`] = p;
  }

  // Проверка каждого пустого места
  for (let r = 0; r < 15; r++) {
    for (let c = 0; c < 15; c++) {
      if (myBoard[r][c]) continue;
      const key = `${r},${c}`;

      // Правило: для первой буквы — центр
      if (!hasLetter && s.placements.length === 0 && !(r === 7 && c === 7)) {
        continue;
      }

      // Проверка: есть ли хотя бы один сосед с фишкой
      let hasNeighbor = false;
      const neighbors = [
        { r: r-1, c: c },
        { r: r+1, c: c },
        { r: r, c: c-1 },
        { r: r, c: c+1 }
      ];
      for (const n of neighbors) {
        if (myBoard[n.r][n.c] || placedCells[`${n.r},${n.c}`]) {
          hasNeighbor = true;
          break;
        }
      }
      if (!hasNeighbor) continue;

      // Проверка: образует ли клетка слово (≥2 буквы)
      const wordStr = getWordString(myBoard, r, c, 0, 1);
      if (wordStr.length >= 2) valid.add(key);
      const vStr = getWordString(myBoard, r, c, 1, 0);
      if (vStr.length >= 2) valid.add(key);
    }
  }
  return valid;
}

function getWordString(board, r, c, dr, dc) {
  if (!board || !board[r] || !board[r][c]) return '';
  let str = '';
  let i = 0;
  while (board[r + i*dr] && board[r + i*dr][c + i*dc] !== undefined) {
    const cell = board[r + i*dr][c + i*dc];
    if (cell) {
      str += cell.letter || cell.letter || '';
    } else {
      str += '*';
    }
    i++;
  }
  return str;
}

function renderBoard(board, placements) {
  const placed = {};
  for (const p of placements) placed[`${p.row},${p.col}`] = p;

  for (let r = 0; r < 15; r++) {
    for (let c = 0; c < 15; c++) {
      const cell = $(`.cell[data-r="${r}"][data-c="${c}"]`);
      if (!cell) continue;
      const bonus = BONUS_MAP[`${r},${c}`];
      // Сбросить
      cell.classList.remove('filled', 'new', 'blank', 'valid-move', 'swap-target');
      let letter = null;
      let isBlank = false;
      let isNew = false;
      let isLocked = false;
      if (board[r][c]) {
        letter = board[r][c].letter;
        isBlank = board[r][c].blank;
        isLocked = true;
      } else if (placed[`${r},${c}`]) {
        letter = placed[`${r},${c}`].letter;
        isBlank = placed[`${r},${c}`].blank;
        isNew = true;
      }
      if (letter) {
        const pts = isBlank ? 0 : (LETTER_POINTS[(letter || '').toUpperCase()] || 0);
        const glyph = letter === '*' ? '★' : escapeHtml(letter);
        // Фишка рисуется как вложенная грань (.tile-face) с отступом, чтобы цвет
        // бонусной клетки оставался виден рамкой вокруг неё.
        cell.innerHTML = `<span class="tile-face">${glyph}`
          + (pts ? `<span class="cell-pts">${pts}</span>` : '')
          + `</span>`;
        cell.classList.add('filled');
        if (isNew) cell.classList.add('new');
        if (isBlank) cell.classList.add('blank');
        // Подсветить уже зафиксированные «*» как кандидаты на выкуп,
        // если идёт мой ход и у меня есть соответствующая буква.
        if (isLocked && isBlank) {
          const s = state.gameState;
          const myTurn = s && s.current_player_id === state.playerId;
          const haveLetter = s && s.you && Array.isArray(s.you.rack)
            && s.you.rack.includes((letter || '').toUpperCase());
          if (myTurn && haveLetter && state.placements.length === 0) {
            cell.classList.add('swap-target');
          }
        }
      } else {
        // Пустая клетка: текст бонуса (центр — только ::before с ★)
        if (r === 7 && c === 7) cell.textContent = '';
        else if (bonus === 'TW') cell.textContent = '×3';
        else if (bonus === 'DW') cell.textContent = '×2';
        else if (bonus === 'TL') cell.textContent = '×3';
        else if (bonus === 'DL') cell.textContent = '×2';
        else cell.textContent = '';
      }
    }
  }

  // Подсветка валидных ходов
  const validCells = getValidCells(board, (state.selectedRackIdx != null && state.placements.length <= 6) ?
    state.gameState.you.rack[state.selectedRackIdx] : null);
  if (validCells && state.selectedRackIdx != null) {
    for (const key of validCells) {
      const cell = $(key);
      if (cell) cell.classList.add('valid-move');
    }
  }
}

function renderScoreboard(s) {
  const el = $('#scoreboard');
  el.innerHTML = '';
  const iAmOwner = s.owner_player_id === state.playerId;

  if (!s.players || !s.players.length) {
    el.appendChild(h('div', { class: 'panel-empty' },
      h('div', { class: 'panel-empty-icon' }, '👥'),
      h('div', { class: 'panel-empty-text' }, 'Ждём игроков…'),
    ));
    return;
  }

  for (const p of s.players) {
    const isMe = p.id === state.playerId;
    const isCur = p.id === s.current_player_id;
    const isOwner = s.owner_player_id === p.id;
    const isBot = !!p.is_bot;
    const isElim = !!p.eliminated;
    const av = avatarImg(p.avatar_url)
      || (isBot ? '🤖' : (p.name || '?').charAt(0).toUpperCase());
    const crown = isOwner ? '<span class="crown" title="Владелец комнаты">👑</span>' : '';
    const botBadge = isBot
      ? ` <span class="bot-badge" title="Сложность: ${p.bot_difficulty || 'medium'}">бот</span>`
      : '';
    const elimBadge = isElim
      ? ' <span class="elim-badge" title="Выбыл: 3 пропуска подряд">⛔ выбыл</span>'
      : (p.consecutive_passes >= 1 && s.started && !s.finished
          ? ` <span class="pass-badge" title="Подряд пропусков: ${p.consecutive_passes}/3">${p.consecutive_passes}/3 пас</span>`
          : '');
    const meLabel = isMe ? ' <span class="me-tag">(вы)</span>' : '';
    // Бейдж готовности — только в лобби (до старта)
    const readyBadge = (!s.started && !s.finished)
      ? (p.ready
          ? ' <span class="ready-badge ready" title="Готов">✓ готов</span>'
          : ' <span class="ready-badge waiting" title="Не готов">…ждём</span>')
      : '';

    const actions = [];

    // Удалить бота — только владелец и только до начала игры
    if (isBot && iAmOwner && !s.started && !s.finished) {
      actions.push(h('button', {
        class: 'btn btn-ghost btn-xs',
        title: 'Удалить бота',
        onclick: (e) => {
          e.stopPropagation();
          send({ type: 'remove_bot', bot_id: p.id });
        },
      }, '✕'));
    }

    // Владелец может передать корону другому ЧЕЛОВЕКУ
    if (iAmOwner && !isMe && !isBot && !s.finished) {
      actions.push(h('button', {
        class: 'btn btn-ghost btn-xs',
        title: 'Передать корону',
        onclick: (e) => {
          e.stopPropagation();
          if (confirm(`Передать корону игроку ${p.name}?`)) {
            send({ type: 'transfer_owner', to: p.id });
          }
        },
      }, '👑→'));
    }

    const row = h('div', {
      class: 'sb-row' + (isCur ? ' current' : '') + (!p.connected ? ' offline' : '')
        + (isOwner ? ' owner' : '') + (isBot ? ' bot' : '') + (isElim ? ' eliminated' : ''),
      onclick: (p.user_id && !isBot) ? () => go('/profile/' + p.name) : null,
    },
      h('div', { class: 'avatar-sm', html: av }),
      h('div', { class: 'sb-info' },
        h('div', { class: 'sb-name', html: crown + escapeHtml(p.name) + botBadge + meLabel + readyBadge + elimBadge }),
        h('div', { class: 'sb-tiles' }, `${p.rack_size} фишек · ${p.words_played} слов`),
      ),
      h('div', { class: 'sb-actions' }, ...actions),
      h('div', { class: 'sb-score' }, String(p.score)),
    );
    el.appendChild(row);
  }
}

function renderHistory(history) {
  const el = $('#history');
  el.innerHTML = '';
  if (!history.length) {
    el.appendChild(h('div', { class: 'panel-empty' },
      h('div', { class: 'panel-empty-icon' }, '📜'),
      h('div', { class: 'panel-empty-text' }, 'Пока ни одного хода'),
      h('div', { class: 'panel-empty-sub' }, 'Здесь появятся сыгранные слова'),
    ));
    return;
  }
  for (const entry of history.slice().reverse()) {
    if (entry.type === 'move') {
      const words = entry.words.map(w =>
        `<span class="word-link" data-word="${escapeHtml(w)}">${escapeHtml(w)}</span>`
      ).join(', ');
      const row = h('div', { class: 'h-row', html:
        `<span class="h-pts">+${entry.score}</span>
         <span class="h-name">${escapeHtml(entry.player_name)}</span>: <span class="h-words">${words}</span>` });
      $$('.word-link', row).forEach(link => {
        link.onclick = () => showDefinition(link.dataset.word);
      });
      el.appendChild(row);
    } else if (entry.type === 'exchange') {
      el.appendChild(h('div', { class: 'h-row h-pass', html: `${escapeHtml(entry.player_name)} обменял ${entry.count} фишек` }));
    } else if (entry.type === 'pass') {
      el.appendChild(h('div', { class: 'h-row h-pass', html: `${escapeHtml(entry.player_name)} пропустил ход` }));
    } else if (entry.type === 'timeout') {
      el.appendChild(h('div', { class: 'h-row h-pass', html: `${escapeHtml(entry.player_name)} — ⏱ время вышло` }));
    } else if (entry.type === 'eliminated') {
      el.appendChild(h('div', { class: 'h-row h-pass', html: `⛔ ${escapeHtml(entry.player_name)} выбыл (${escapeHtml(entry.reason || '3 пропуска подряд')})` }));
    } else if (entry.type === 'blank_swap') {
      el.appendChild(h('div', { class: 'h-row h-pass', html: `${escapeHtml(entry.player_name)} выкупил «*» → «${escapeHtml(entry.letter)}»` }));
    }
  }
}

function renderChat(messages) {
  const el = $('#chat-messages');
  el.innerHTML = '';
  if (!messages.length) {
    el.appendChild(h('div', { class: 'panel-empty' },
      h('div', { class: 'panel-empty-icon' }, '💬'),
      h('div', { class: 'panel-empty-text' }, 'Чат пока пуст'),
      h('div', { class: 'panel-empty-sub' }, 'Напишите что-нибудь первым'),
    ));
    return;
  }
  for (const m of messages) {
    const msg = h('div', { class: 'chat-msg', html:
      `<span class="cm-name">${escapeHtml(m.name)}:</span> ${escapeHtml(m.text)}` });
    el.appendChild(msg);
  }
  el.scrollTop = el.scrollHeight;
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, c => ({ '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":"&#39;" }[c]));
}

// Возвращает безопасный http(s)-URL или '' — блокирует javascript:/data: и
// разрыв атрибута. Используется для всех аватаров (avatar_url приходит от
// пользователя и вставляется в innerHTML, см. аудит C2/C3).
function safeUrl(u) {
  if (!u || typeof u !== 'string') return '';
  try {
    // Без base: относительный мусор вроде "null" бросит исключение и вернёт ''
    // (иначе new URL('null', origin) дал бы запрос на /null, см. баг с /null).
    const url = new URL(u);
    if (url.protocol === 'http:' || url.protocol === 'https:') return escapeHtml(url.href);
  } catch (_) {}
  return '';
}

function avatarImg(u) {
  const src = safeUrl(u);
  return src ? `<img src="${src}" alt="">` : '';
}

function renderRack(s) {
  if (!s.you) return;
  const el = $('#rack');
  el.innerHTML = '';
  const usedIdx = new Set();
  // Найти использованные индексы
  const rack = s.you.rack.slice();
  for (const p of state.placements) {
    const key = p.blank ? '*' : p.letter.toUpperCase();
    for (let i = 0; i < rack.length; i++) {
      if (!usedIdx.has(i) && rack[i] === key) {
        usedIdx.add(i);
        break;
      }
    }
  }
  rack.forEach((l, i) => {
    const cls = ['tile'];
    if (usedIdx.has(i)) cls.push('placed');
    if (l === '*') cls.push('wildcard');
    const tile = h('div', {
      class: cls.join(' '),
      draggable: !usedIdx.has(i),
      'data-idx': i,
      html: (l === '*' ? '★' : l) + `<span class="pts">${LETTER_POINTS[l] || 0}</span>`,
    });
    tile.addEventListener('dragstart', (e) => {
      if (usedIdx.has(i)) { e.preventDefault(); return; }
      e.dataTransfer.setData('text/plain', String(i));
      tile.classList.add('dragging');
    });
    tile.addEventListener('dragend', () => tile.classList.remove('dragging'));
    tile.addEventListener('click', () => {
      if (usedIdx.has(i)) return;
      state.selectedRackIdx = state.selectedRackIdx === i ? null : i;
      $$('#rack .tile').forEach((t, j) => t.classList.toggle('selected', j === state.selectedRackIdx));
    });
    el.appendChild(tile);
  });
}

function onCellClick(r, c) {
  // Если есть placement на этой клетке — убрать
  const idx = state.placements.findIndex(p => p.row === r && p.col === c);
  if (idx >= 0) {
    state.placements.splice(idx, 1);
    renderBoard(state.gameState.board, state.placements);
    renderRack(state.gameState);
    updateMovePreview();
    updateCommitButtons();
    const mp = $('#move-preview');
    if (mp && (mp.classList.contains('ok') || mp.classList.contains('err'))) {
      mp.className = 'move-preview';
    }
    return;
  }
  const s = state.gameState;
  const myTurn = s && s.current_player_id === state.playerId;
  // Клик по уже стоящей на доске «звёздочке» — предложить выкупить её,
  // отдав со стойки реальную букву того же значения.
  const cell = s && s.board && s.board[r] && s.board[r][c];
  if (cell && cell.blank) {
    if (!myTurn) { toast('Сейчас не ваш ход', true); return; }
    if (state.placements.length > 0) {
      toast('Сначала верните выложенные фишки на стойку', true);
      return;
    }
    const L = (cell.letter || '').toUpperCase();
    if (s.you && Array.isArray(s.you.rack) && s.you.rack.includes(L)) {
      maybeSwapBlank(r, c, L);
    } else {
      toast(`Нужна буква «${L}» на стойке, чтобы выкупить «*»`, true);
    }
    return;
  }
  // Иначе — поставить выбранную фишку
  if (state.selectedRackIdx == null) return;
  if (!myTurn) { toast('Сейчас не ваш ход', true); return; }
  if (s.board[r][c]) return;
  placeTile(state.selectedRackIdx, r, c);
}

function maybeSwapBlank(r, c, letter) {
  const m = $('#modal-swap-blank');
  // Динамически создаём диалог, если он отсутствует в HTML.
  if (!m) {
    const overlay = h('div', { class: 'modal hidden', id: 'modal-swap-blank' },
      h('div', { class: 'modal-card' },
        h('h3', {}, 'Выкупить «*»?'),
        h('p', { id: 'swap-blank-text' }, ''),
        h('div', { class: 'modal-actions' },
          h('button', { class: 'btn', id: 'swap-blank-cancel' }, 'Отмена'),
          h('button', { class: 'btn primary', id: 'swap-blank-ok' }, 'Выкупить'),
        ),
      ),
    );
    document.body.appendChild(overlay);
  }
  const dlg = $('#modal-swap-blank');
  $('#swap-blank-text').textContent =
    `Поменять «*» на доске (обозначает «${letter}») на вашу настоящую «${letter}» со стойки? ` +
    `«*» вернётся к вам в стойку. Ход не переходит.`;
  $('#swap-blank-cancel').onclick = () => dlg.classList.add('hidden');
  $('#swap-blank-ok').onclick = () => {
    dlg.classList.add('hidden');
    send({ type: 'blank_swap', row: r, col: c, letter });
  };
  dlg.classList.remove('hidden');
}

async function placeTile(rackIdx, r, c) {
  const s = state.gameState;
  if (!s || !s.you) return;
  if (s.current_player_id !== state.playerId) { toast('Сейчас не ваш ход', true); return; }
  if (s.board[r][c]) return;
  if (state.placements.some(p => p.row === r && p.col === c)) return;
  Audio.tile(); // Звук выбора фишки

  const letter = s.you.rack[rackIdx];
  if (!letter) return;

  let actual = letter;
  let blank = false;
  if (letter === '*') {
    actual = await pickBlankLetter();
    if (!actual) return;
    blank = true;
  }
  state.placements.push({ row: r, col: c, letter: actual, blank });
  state.selectedRackIdx = null;
  renderBoard(s.board, state.placements);
  renderRack(s);
  updateMovePreview();
  updateCommitButtons();
  // Сбросим устаревшее предсказание «Проверить» — оно больше не соответствует выкладке
  const mp = $('#move-preview');
  if (mp && (mp.classList.contains('ok') || mp.classList.contains('err'))) {
    mp.className = 'move-preview';
  }
}

function pickBlankLetter() {
  return new Promise((resolve) => {
    const m = $('#modal-blank');
    const choices = $('#blank-choices');
    choices.innerHTML = '';
    for (const L of 'АБВГДЕЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ') {
      choices.appendChild(h('div', {
        class: 'tile',
        html: L + `<span class="pts">${LETTER_POINTS[L]}</span>`,
        onclick: () => { m.classList.add('hidden'); resolve(L); },
      }));
    }
    $('#blank-cancel').onclick = () => { m.classList.add('hidden'); resolve(null); };
    m.classList.remove('hidden');
  });
}

function recallTiles() {
  state.placements = [];
  state.pendingCommit = false;
  renderBoard(state.gameState.board, state.placements);
  renderRack(state.gameState);
  updateMovePreview();
  updateCommitButtons();
  const el = $('#move-preview');
  if (el) { el.textContent = ''; el.className = 'move-preview'; }
}

function shuffleRack() {
  if (!state.gameState.you) return;
  const r = state.gameState.you.rack;
  for (let i = r.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [r[i], r[j]] = [r[j], r[i]];
  }
  renderRack(state.gameState);
}

function commitMove() {
  if (!state.placements.length) { toast('Поставьте хотя бы одну букву', true); return; }
  // Если включено «подтверждение хода» — спросим перед отправкой.
  if (prefs.confirm === 'on') {
    const cnt = state.placements.length;
    if (!confirm(`Отправить ход (${cnt} ${cnt === 1 ? 'фишка' : 'фишек'})?`)) {
      return;
    }
  }
  // ВАЖНО: не очищаем state.placements оптимистично. Если сервер
  // отклонит ход (слова нет в словаре и т.п.) — фишки должны
  // остаться на доске, чтобы игрок мог их поправить.
  // Очистка произойдёт автоматически в applyGameState(), когда
  // доска сервера подтвердит, что клетки стали постоянными.
  send({ type: 'move', placements: state.placements });
  state.pendingCommit = true;
  updateCommitButtons();
}

function checkMove() {
  if (!state.placements.length) { toast('Поставьте хотя бы одну букву', true); return; }
  send({ type: 'check', placements: state.placements });
}

function showCheckResult(m) {
  const el = $('#move-preview');
  if (!el) return;
  if (m.ok) {
    const words = (m.words || []).join(', ');
    el.textContent = `✓ Ход валиден · слова: ${words} · очков: ${m.score}`;
    el.className = 'move-preview ok';
  } else {
    el.textContent = `✗ ${m.error || 'Ход невалиден'}`;
    el.className = 'move-preview err';
  }
}

function updateCommitButtons() {
  const s = state.gameState;
  if (!s) return;
  const isMyTurn = s.current_player_id === state.playerId;
  const canAct = s.started && !s.finished && isMyTurn;
  const has = state.placements.length > 0;
  $('#btn-commit').disabled = !has || state.pendingCommit;
  const chk = $('#btn-check');
  if (chk) chk.disabled = !has || state.pendingCommit;
  $('#btn-recall').disabled = !has;
  // «Пас» блокируем, только если уже отправили ход и ждём ответа
  $('#btn-pass').disabled = state.pendingCommit;
  $('#btn-exchange').disabled = state.pendingCommit;
  void canAct;
}

function updateMovePreview() {
  const el = $('#move-preview');
  if (!state.placements.length) { el.textContent = ''; el.className = 'move-preview'; return; }
  // В режиме свободного размещения буквы можно ставить где угодно — сервер валидирует.
  // Подсчёт ориентировочных очков по каждой новой фишке с учётом множителей клеток.
  let pts = 0;
  for (const p of state.placements) {
    const b = BONUS_MAP[`${p.row},${p.col}`];
    let lp = LETTER_POINTS[p.letter.toUpperCase()] || 0;
    if (b === 'TL') lp *= 3;
    if (b === 'DL') lp *= 2;
    pts += lp;
  }
  el.textContent = `Выложено ${state.placements.length} букв · ~${pts}+ очков (за буквы)`;
  el.className = 'move-preview';
}

function openExchangeModal() {
  const m = $('#modal-exchange');
  const box = $('#exchange-choices');
  box.innerHTML = '';
  const selected = new Set();
  state.gameState.you.rack.forEach((l, i) => {
    const tile = h('div', { class: 'tile' + (l === '*' ? ' wildcard' : ''),
      html: (l === '*' ? '★' : l) + `<span class="pts">${LETTER_POINTS[l] || 0}</span>` });
    tile.addEventListener('click', () => {
      if (selected.has(i)) { selected.delete(i); tile.classList.remove('selected'); }
      else { selected.add(i); tile.classList.add('selected'); }
    });
    box.appendChild(tile);
  });
  $('#exchange-confirm').onclick = () => {
    if (!selected.size) return;
    const letters = [...selected].map(i => state.gameState.you.rack[i]);
    send({ type: 'exchange', letters });
    m.classList.add('hidden');
  };
  $('#exchange-cancel').onclick = () => m.classList.add('hidden');
  m.classList.remove('hidden');
}

async function showDefinition(word) {
  const m = $('#modal-define');
  $('#define-word').textContent = word;
  $('#define-body').textContent = 'Загружаю...';
  $('#define-close').onclick = () => m.classList.add('hidden');
  m.classList.remove('hidden');
  try {
    const data = await api('/api/define?word=' + encodeURIComponent(word.toLowerCase()));
    $('#define-body').textContent = data.definition || 'Определение не найдено в Викисловаре.';
  } catch {
    $('#define-body').textContent = 'Не удалось загрузить определение.';
  }
}

function showGameOver(s) {
  const m = $('#modal-gameover');
  const winner = s.players.find(p => p.id === s.winner_id);
  const iWon = winner && winner.id === state.playerId;
  const ranked = [...s.players].sort((a, b) => b.score - a.score);
  const maxScore = Math.max(1, ranked[0] ? ranked[0].score : 1);
  const medals = ['🥇', '🥈', '🥉', '4️⃣'];

  const rows = ranked.map((p, i) => {
    const isWin = p.id === s.winner_id;
    const isMe = p.id === state.playerId;
    const pct = Math.round((p.score / maxScore) * 100);
    return `<div class="result-row${isWin ? ' winner' : ''}${isMe ? ' me' : ''}" style="--reveal-delay:${0.12 + i * 0.09}s">
      <span class="result-rank">${medals[i] || (i + 1)}</span>
      <span class="result-name">${escapeHtml(p.name)}${isMe ? ' <span class="me-tag">(вы)</span>' : ''}${p.is_bot ? ' <span class="bot-badge">бот</span>' : ''}</span>
      <span class="result-meta">${p.words_played} сл · реко́рд ${p.best_word_score || 0}</span>
      <span class="result-bar"><span class="result-bar-fill" style="--w:${pct}%"></span></span>
      <span class="result-score${isWin ? ' win' : ''}">${p.score}</span>
    </div>`;
  }).join('');

  $('#gameover-content').innerHTML = `
    <p class="gameover-verdict">
      ${iWon ? 'Победа за вами!' : (winner ? `Побеждает <b>${escapeHtml(winner.name)}</b>` : 'Ничья')}
    </p>
    <div class="result-list">${rows}</div>`;

  const isOwner = s.owner_player_id === state.playerId;
  const contBtn = $('#gameover-continue');
  const exitBtn = $('#gameover-exit');

  // «Продолжить» = реванш в этой же комнате (сброс в лобби с системой готовности).
  // Запускать новую партию может только владелец; остальные просто ждут.
  contBtn.textContent = isOwner ? 'Сыграть снова' : 'Ждать реванша';
  contBtn.disabled = false;
  contBtn.onclick = () => {
    if (isOwner) {
      send({ type: 'rematch' });
      // модалка закроется сама, когда придёт state с finished=false
    } else {
      toast('Только владелец может начать новую партию — ждём…');
    }
  };
  exitBtn.onclick = () => { m.classList.add('hidden'); go('/lobby'); };

  m.classList.remove('hidden');
  if (iWon && prefs.confetti !== 'off') spawnConfetti();
}

// Простой конфетти-эффект без зависимостей. Не запускается, если
// в настройках конфетти отключено или анимации выключены.
function spawnConfetti() {
  if (prefs.anim === 'off') return;
  const N = 80;
  const colors = ['#d4ae59', '#6fa884', '#c0664a', '#e0a82f', '#5a86b0'];
  const wrap = document.createElement('div');
  wrap.style.cssText = 'position:fixed; inset:0; pointer-events:none; z-index:9999; overflow:hidden;';
  document.body.appendChild(wrap);
  for (let i = 0; i < N; i++) {
    const p = document.createElement('span');
    const sz = 6 + Math.random() * 8;
    const left = Math.random() * 100;
    const delay = Math.random() * 0.6;
    const dur = 2 + Math.random() * 1.8;
    const rot = Math.floor(Math.random() * 360);
    const color = colors[i % colors.length];
    p.style.cssText = `
      position:absolute; top:-20px; left:${left}vw;
      width:${sz}px; height:${sz * 0.4}px;
      background:${color}; border-radius:1px;
      transform:rotate(${rot}deg);
      animation: confettiFall ${dur}s ${delay}s linear forwards;
    `;
    wrap.appendChild(p);
  }
  setTimeout(() => wrap.remove(), 5000);
}
// Inject the keyframe once
if (!document.getElementById('confetti-style')) {
  const st = document.createElement('style');
  st.id = 'confetti-style';
  st.textContent = `@keyframes confettiFall {
    0% { transform: translateY(0) rotate(0deg); opacity: 1; }
    100% { transform: translateY(110vh) rotate(720deg); opacity: 0.6; }
  }`;
  document.head.appendChild(st);
}

// Локальный таймер (визуальное обновление каждую секунду)
function startTimerTicker() {
  clearInterval(state.timerInterval);
  state.timerInterval = setInterval(updateTimerVisual, 500);
}

function updateTimerVisual() {
  const box = $('#timer-box');
  const txt = $('#timer-text');
  const ring = $('#ring-fg');
  if (!box || !state.gameState) return;
  const s = state.gameState;
  if (!s.started || s.finished || !s.turn_seconds) {
    box.classList.add('hidden');
    return;
  }
  box.classList.remove('hidden');
  const left = s.turn_deadline ? Math.max(0, s.turn_deadline - (Date.now() / 1000)) : s.turn_seconds;
  const pct = Math.max(0, Math.min(1, left / s.turn_seconds));
  const sec = Math.ceil(left);
  const mm = Math.floor(sec / 60).toString().padStart(1, '0');
  const ss = (sec % 60).toString().padStart(2, '0');
  txt.textContent = `${mm}:${ss}`;
  const circ = 2 * Math.PI * 16;
  if (ring) {
    ring.setAttribute('stroke-dasharray', circ.toFixed(2));
    ring.setAttribute('stroke-dashoffset', ((1 - pct) * circ).toFixed(2));
  }
  box.classList.toggle('warn', pct < 0.33 && pct >= 0.15);
  box.classList.toggle('danger', pct < 0.15);
}

// ---------- Скопировать ссылку-приглашение ----------
async function copyInviteLink() {
  if (!state.roomId) return;
  const url = `${location.origin}/join/${state.roomId}`;
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(url);
    } else {
      // фолбэк для старых браузеров
      const ta = document.createElement('textarea');
      ta.value = url;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      ta.remove();
    }
    toast('Ссылка-приглашение скопирована!');
  } catch {
    prompt('Скопируйте ссылку вручную:', url);
  }
}

// ---------- Настройки: тема / скин / анимации ----------
function openSettings() {
  const m = $('#modal-settings');
  m.classList.remove('hidden');
  selectSettingsTab('appearance');
  // Отметить текущие значения
  $$('#opt-theme .opt-card').forEach(b =>
    b.classList.toggle('active', b.dataset.val === prefs.theme));
  $$('#opt-skin .opt-card').forEach(b =>
    b.classList.toggle('active', b.dataset.val === prefs.skin));
  $('#opt-anim').checked = prefs.anim !== 'off';
  // Чипы
  $$('#opt-fontsize .opt-chip').forEach(b =>
    b.classList.toggle('active', b.dataset.val === prefs.fontsize));
  $$('#opt-fontface .opt-chip').forEach(b =>
    b.classList.toggle('active', b.dataset.val === prefs.fontface));
  $$('#opt-density .opt-chip').forEach(b =>
    b.classList.toggle('active', b.dataset.val === prefs.density));
  // Переключатели
  const sound = $('#opt-sound');     if (sound)    sound.checked    = prefs.sound !== 'off';
  const con   = $('#opt-contrast');  if (con)      con.checked      = prefs.contrast === 'on';
  const cnf   = $('#opt-confirm');   if (cnf)      cnf.checked      = prefs.confirm === 'on';
  const cft   = $('#opt-confetti');  if (cft)      cft.checked      = prefs.confetti !== 'off';
}
function closeSettings() { $('#modal-settings').classList.add('hidden'); }

function selectSettingsTab(name) {
  $$('#settings-tabs .settings-tab-btn').forEach(b =>
    b.classList.toggle('active', b.dataset.tab === name));
  $$('#modal-settings .settings-body .settings-tab').forEach(p =>
    p.classList.toggle('active', p.dataset.tab === name));
  const body = $('#modal-settings .settings-body');
  if (body) body.scrollTop = 0;
}

function bindChips(selector, key) {
  $$(selector + ' .opt-chip').forEach(b => {
    b.onclick = () => {
      prefs[key] = b.dataset.val;
      savePrefs(); applyPrefs();
      $$(selector + ' .opt-chip').forEach(x => x.classList.toggle('active', x === b));
    };
  });
}
function bindSwitch(elId, key, onValue, offValue) {
  const el = $('#' + elId);
  if (!el) return;
  el.onchange = (e) => {
    prefs[key] = e.target.checked ? onValue : offValue;
    savePrefs(); applyPrefs();
  };
}

function wireSettings() {
  const btn = $('#btn-settings');
  if (!btn) return;
  btn.onclick = openSettings;
  $('#settings-close').onclick = closeSettings;
  $('#modal-settings').addEventListener('click', (e) => {
    if (e.target === $('#modal-settings')) closeSettings();
  });
  // Вкладки настроек
  $$('#settings-tabs .settings-tab-btn').forEach(b => {
    b.onclick = () => selectSettingsTab(b.dataset.tab);
  });
  $$('#opt-theme .opt-card').forEach(b => {
    b.onclick = () => {
      prefs.theme = b.dataset.val;
      savePrefs(); applyPrefs();
      $$('#opt-theme .opt-card').forEach(x => x.classList.toggle('active', x === b));
    };
  });
  $$('#opt-skin .opt-card').forEach(b => {
    b.onclick = () => {
      prefs.skin = b.dataset.val;
      savePrefs(); applyPrefs();
      $$('#opt-skin .opt-card').forEach(x => x.classList.toggle('active', x === b));
    };
  });
  $('#opt-anim').onchange = (e) => {
    prefs.anim = e.target.checked ? 'on' : 'off';
    savePrefs(); applyPrefs();
  };
  // Новые группы:
  bindChips('#opt-fontsize', 'fontsize');
  bindChips('#opt-fontface', 'fontface');
  bindChips('#opt-density',  'density');
  bindSwitch('opt-sound',    'sound',    'on',  'off');
  bindSwitch('opt-contrast', 'contrast', 'on',  'off');
  bindSwitch('opt-confirm',  'confirm',  'on',  'off');
  bindSwitch('opt-confetti', 'confetti', 'on',  'off');
}

// ---------- Радио в навигации ----------
// Курируемый список станций. Можно добавить свой URL через popover.
const RADIO_STATIONS = [
  { id: 'record',   name: 'Радио Рекорд',     url: 'https://radiorecord.hostingradio.ru/rr_main96.aacp' },
  { id: 'europa',   name: 'Европа Плюс',      url: 'https://ep256.hostingradio.ru:8052/europaplus256.mp3' },
  { id: 'nashe',    name: 'Наше Радио',       url: 'https://nashe1.hostingradio.ru/nashe-256' },
  { id: 'chanson',  name: 'Шансон',           url: 'https://chanson.hostingradio.ru:8041/chanson256.mp3' },
  { id: 'anison',   name: 'Anison.fm (аниме)', url: 'https://pool.anison.fm/AniSonFM(320)' },
  { id: 'lofi',     name: 'Lo-fi (chill)',    url: 'https://streams.fluxfm.de/Chillhop/mp3-256/streams.fluxfm.de/' },
];
const RADIO_KEY = 'erudit.radio';

function wireRadio() {
  const root = document.getElementById('nav-radio');
  if (!root) return;
  const audio = document.getElementById('radio-audio');
  const playBtn = document.getElementById('radio-play');
  const toggle = document.getElementById('radio-toggle');
  const popover = document.getElementById('radio-popover');
  const stationsUl = document.getElementById('radio-stations');
  const stationLabel = document.getElementById('radio-station');
  const volume = document.getElementById('radio-vol');
  const customUrl = document.getElementById('radio-custom-url');
  const customPlay = document.getElementById('radio-custom-play');

  let saved = {};
  try { saved = JSON.parse(localStorage.getItem(RADIO_KEY) || '{}'); } catch {}
  const initialId = saved.id || RADIO_STATIONS[0].id;
  const initialVol = typeof saved.vol === 'number' ? saved.vol : 60;
  let current = RADIO_STATIONS.find(s => s.id === initialId) || RADIO_STATIONS[0];
  if (saved.id === 'custom' && saved.url) {
    current = { id: 'custom', name: saved.name || 'Свой поток', url: saved.url };
  }
  audio.volume = initialVol / 100;
  volume.value = initialVol;
  stationLabel.textContent = 'Радио · ' + current.name;

  function renderStations() {
    stationsUl.innerHTML = '';
    for (const s of RADIO_STATIONS) {
      const li = document.createElement('li');
      li.className = current.id === s.id ? 'active' : '';
      li.innerHTML = `<span class="dot"></span><span class="st-name">${s.name}</span>`;
      li.onclick = () => switchStation(s, true);
      stationsUl.appendChild(li);
    }
  }
  renderStations();

  function setState(s) { root.setAttribute('data-state', s); }

  // --- Реальный анализ частот через AnalyserNode -----------------------------
  // Поток идёт через серверный прокси (/api/radio/stream), поэтому он same-origin
  // и AnalyserNode имеет право читать его данные.
  const eqBars = [...root.querySelectorAll('.radio-equalizer span')];
  let audioCtx = null, srcNode = null, analyser = null, freqData = null, rafId = 0;

  function proxied(url) {
    return '/api/radio/stream?url=' + encodeURIComponent(url);
  }

  function ensureAnalyser() {
    if (analyser) return true;
    try {
      audioCtx = new (window.AudioContext || window.webkitAudioContext)();
      srcNode = audioCtx.createMediaElementSource(audio);
      analyser = audioCtx.createAnalyser();
      analyser.fftSize = 256;
      analyser.smoothingTimeConstant = 0.7;
      srcNode.connect(analyser);
      analyser.connect(audioCtx.destination);
      freqData = new Uint8Array(analyser.frequencyBinCount);
      return true;
    } catch (e) {
      console.warn('radio: analyser init failed', e);
      analyser = null;
      return false;
    }
  }

  function startViz() {
    if (!analyser || rafId) return;
    root.classList.add('analysing');
    const n = eqBars.length;
    const bins = analyser.frequencyBinCount;
    // Перцептивно: первые столбики — низкие частоты, дальше выше. Берём
    // логарифмическую раскладку, чтобы движение было живым по всему спектру.
    const loop = () => {
      analyser.getByteFrequencyData(freqData);
      for (let i = 0; i < n; i++) {
        const lo = Math.floor(Math.pow(i / n, 1.6) * bins);
        const hi = Math.max(lo + 1, Math.floor(Math.pow((i + 1) / n, 1.6) * bins));
        let sum = 0;
        for (let j = lo; j < hi; j++) sum += freqData[j];
        const avg = (sum / (hi - lo)) / 255;          // 0..1
        const v = Math.max(0.1, Math.min(1, avg * 1.55));
        eqBars[i].style.transform = 'scaleY(' + v.toFixed(3) + ')';
        // Яркость столбика растёт с амплитудой — движение читается «активнее».
        eqBars[i].style.opacity = (0.5 + v * 0.5).toFixed(3);
      }
      rafId = requestAnimationFrame(loop);
    };
    loop();
  }

  function stopViz() {
    if (rafId) { cancelAnimationFrame(rafId); rafId = 0; }
    root.classList.remove('analysing');
    eqBars.forEach(b => { b.style.transform = ''; b.style.opacity = ''; });
  }

  function persist() {
    try {
      localStorage.setItem(RADIO_KEY, JSON.stringify({
        id: current.id, url: current.url, name: current.name,
        vol: Math.round(audio.volume * 100),
      }));
    } catch {}
  }

  function switchStation(s, autoplay) {
    current = s;
    stationLabel.textContent = 'Радио · ' + s.name;
    renderStations();
    persist();
    const target = proxied(s.url);
    if (audio.src !== location.origin + target && audio.getAttribute('src') !== target) {
      audio.src = target;
    }
    if (autoplay) {
      play();
    }
  }

  function play() {
    setState('loading');
    if (!audio.getAttribute('src')) audio.src = proxied(current.url);
    // AudioContext должен создаваться/возобновляться по жесту пользователя.
    ensureAnalyser();
    if (audioCtx && audioCtx.state === 'suspended') audioCtx.resume();
    audio.play().then(() => {
      setState('playing');
      startViz();
    }).catch((err) => {
      console.warn('radio: play failed', err);
      setState('paused');
      toast('Не удалось включить станцию: ' + (err && err.message ? err.message : 'ошибка потока'), true);
    });
  }
  function pause() {
    audio.pause();
    setState('paused');
    stopViz();
  }

  playBtn.addEventListener('click', () => {
    if (root.getAttribute('data-state') === 'playing') pause();
    else play();
  });
  toggle.addEventListener('click', (e) => {
    e.stopPropagation();
    popover.classList.toggle('open');
  });
  // Закрыть popover по клику вне / Escape
  document.addEventListener('click', (e) => {
    if (!root.contains(e.target)) popover.classList.remove('open');
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') popover.classList.remove('open');
  });
  volume.addEventListener('input', () => {
    audio.volume = Math.max(0, Math.min(1, Number(volume.value) / 100));
    persist();
  });
  customPlay.addEventListener('click', () => {
    const url = (customUrl.value || '').trim();
    if (!url) return;
    // Простейшая защита: только http/https
    if (!/^https?:\/\//i.test(url)) {
      toast('URL должен начинаться с http:// или https://', true);
      return;
    }
    switchStation({ id: 'custom', name: 'Свой поток', url }, true);
  });

  audio.addEventListener('playing', () => { setState('playing'); startViz(); });
  audio.addEventListener('pause',   () => { setState('paused'); stopViz(); });
  audio.addEventListener('error',   () => {
    setState('paused');
    stopViz();
    toast('Поток недоступен или заблокирован браузером', true);
  });
}

// ---------- Инициализация ----------
function updateFooter() {
  const y = document.getElementById('footer-year');
  if (y) y.textContent = new Date().getFullYear();
  const ds = document.getElementById('footer-dict-size');
  if (ds && state.dictSize) ds.textContent = state.dictSize.toLocaleString('ru-RU');
}

(async () => {
  try {
    const data = await api('/api/rooms');
    state.dictSize = data.dictionary_size;
    state.oauth = data.oauth || { google: false, discord: false };
  } catch {}
  await loadMe();
  wireSettings();
  wireRadio();
  updateFooter();
  route();
})();
