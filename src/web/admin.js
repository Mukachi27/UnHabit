/* UnHabit — панель владельца (/admin) */
(function () {
  "use strict";

  const Icons = window.UnHabitIcons;
  const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
  const TOKEN_KEY = "unhabit_admin_token";

  const state = {
    token: localStorage.getItem(TOKEN_KEY) || "",
    useTgAuth: false,
    includeDemo: false,
    tab: "users",
    userSearch: "",
    userFilter: "all",
    ciQuery: "",
    ciStatus: "all",
    penStatus: "all",
    overview: null,
    users: [],
    checkins: [],
    penalties: [],
  };

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatBytes(bytes) {
    if (!bytes) return "0 Б";
    if (bytes < 1024) return `${bytes} Б`;
    return `${(bytes / 1024).toFixed(1)} КБ`;
  }

  function formatIsoShort(iso) {
    if (!iso) return "—";
    try {
      const d = new Date(iso);
      return d.toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
    } catch (_) {
      return iso;
    }
  }

  function moodLabel(lv) {
    const map = { 1: "Очень тяжело", 2: "Тяжело", 3: "Нормально", 4: "Спокойно", 5: "Отлично" };
    return map[lv] || "";
  }

  function penaltyModeLabel(mode) {
    const map = {
      tasks: "Полезные задания",
      custom: "Своё обещание",
      lives: "3 жизни на месяц",
    };
    return map[mode] || mode || "—";
  }

  let toastTimer = null;
  function showToast(msg) {
    const el = document.getElementById("toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), 2500);
  }

  function applyTheme(mode) {
    const saved = mode || localStorage.getItem("unhabit_admin_theme") || (tg && tg.colorScheme) || "light";
    document.body.setAttribute("data-theme", saved === "dark" ? "dark" : "light");
    const themeBtn = document.getElementById("btn-theme");
    if (themeBtn) themeBtn.innerHTML = Icons.get(saved === "dark" ? "sun" : "moon");
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", saved === "dark" ? "#121614" : "#F6F4EF");
  }

  function authHeaders() {
    const h = {};
    if (tg && tg.initData && state.useTgAuth) {
      h["X-Telegram-Init-Data"] = tg.initData;
    }
    if (state.token) {
      h["X-Admin-Token"] = state.token;
    }
    return h;
  }

  async function api(path, options = {}) {
    const headers = Object.assign({ "Content-Type": "application/json" }, authHeaders(), options.headers || {});
    const resp = await fetch(path, {
      method: options.method || "GET",
      headers,
      body: options.body ? JSON.stringify(options.body) : undefined,
    });
    if (!resp.ok) {
      let detail = `Ошибка ${resp.status}`;
      try {
        const j = await resp.json();
        detail = j.detail || detail;
      } catch (_) {}
      const err = new Error(detail);
      err.status = resp.status;
      throw err;
    }
    return resp.json();
  }

  async function downloadFile(path, fallbackName) {
    try {
      const resp = await fetch(path, { headers: authHeaders() });
      if (!resp.ok) throw new Error("Не удалось скачать файл");
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = fallbackName;
      a.click();
      URL.revokeObjectURL(url);
      showToast(`Файл ${fallbackName} скачан`);
    } catch (err) {
      showToast(err.message);
    }
  }

  function hydrateIcons() {
    document.querySelectorAll("[data-icon]").forEach((el) => {
      el.innerHTML = Icons.get(el.getAttribute("data-icon"));
    });
    document.getElementById("drawer-close").innerHTML = Icons.get("x");
  }

  function showAuthScreen(errText = "") {
    document.getElementById("auth-screen").classList.remove("hidden");
    document.getElementById("admin-app").classList.add("hidden");
    const errEl = document.getElementById("auth-error");
    if (errText) {
      errEl.textContent = errText;
      errEl.classList.remove("hidden");
    } else {
      errEl.classList.add("hidden");
    }
  }

  function showAdminApp() {
    document.getElementById("auth-screen").classList.add("hidden");
    document.getElementById("admin-app").classList.remove("hidden");
    const logoutBtn = document.getElementById("btn-logout");
    if (state.token && !state.useTgAuth) logoutBtn.classList.remove("hidden");
    else logoutBtn.classList.add("hidden");
  }

  // --- Загрузка данных ---
  async function loadAll() {
    const qDemo = `include_demo=${state.includeDemo ? "true" : "false"}`;
    const [overview, usersRes, ciRes, penRes] = await Promise.all([
      api(`/api/admin/overview?${qDemo}`),
      api(`/api/admin/users?${qDemo}&search=${encodeURIComponent(state.userSearch)}&filter=${encodeURIComponent(state.userFilter)}`),
      api(`/api/admin/checkins?${qDemo}&status=${encodeURIComponent(state.ciStatus)}&q=${encodeURIComponent(state.ciQuery)}`),
      api(`/api/admin/penalties?${qDemo}&status=${encodeURIComponent(state.penStatus)}`),
    ]);
    state.overview = overview;
    state.users = usersRes.users;
    state.checkins = ciRes.checkins;
    state.penalties = penRes.penalties;
    renderHeaderAndKpis();
    renderTab();
  }

  function renderHeaderAndKpis() {
    const ov = state.overview;
    if (!ov) return;
    const k = ov.kpis;
    document.getElementById("kpi-users").textContent = k.total_users;
    document.getElementById("kpi-users-sub").textContent = `прошли анкету: ${k.onboarded_users}`;
    document.getElementById("kpi-checkins").textContent = k.total_checkins;
    document.getElementById("kpi-checkins-sub").textContent = `сегодня: ${k.active_today}`;
    document.getElementById("kpi-rate").textContent = `${k.clean_rate}%`;
    document.getElementById("kpi-mood-sub").textContent = `ср. настроение: ${k.avg_mood !== null ? k.avg_mood + "/5" : "—"}`;
    document.getElementById("kpi-penalties").textContent = k.pending_penalties;
    document.getElementById("kpi-db-size").textContent = ov.owner_db.exists
      ? `база: ${formatBytes(ov.owner_db.size_bytes)}`
      : "база не создана";
    document.getElementById("db-sync-meta").textContent = ov.owner_db.exists
      ? `owner_db.sqlite · обновлено ${formatIsoShort(ov.owner_db.updated_at)} · ${formatBytes(ov.owner_db.size_bytes)}`
      : "owner_db.sqlite · ожидает синхронизации";
  }

  function renderTab() {
    document.querySelectorAll(".tab-pill").forEach((b) => {
      b.classList.toggle("active", b.getAttribute("data-tab") === state.tab);
    });
    const host = document.getElementById("tab-content");
    if (state.tab === "users") renderUsersTab(host);
    else if (state.tab === "checkins") renderCheckinsTab(host);
    else if (state.tab === "penalties") renderPenaltiesTab(host);
    else renderAnalyticsTab(host);
  }

  // --- Вкладка «Люди» ---
  function renderUsersTab(host) {
    const rowsHtml = state.users
      .map((u) => {
        const displayName = u.name || (u.username ? `@${u.username}` : `ID ${u.tg_id}`);
        const sub = [u.username ? `@${u.username}` : "", `ID ${u.tg_id}`, u.age ? `${u.age} лет` : ""]
          .filter(Boolean)
          .join(" · ");
        const lastHtml = u.last_checkin_date
          ? `<div><span class="badge ${u.last_checkin_status}">${u.last_checkin_status === "clean" ? "Чистый" : "Срыв"}</span> <span class="mono muted-small">${u.last_checkin_date}</span></div>
             ${u.last_checkin_note ? `<div class="muted-small" style="margin-top:3px;">${esc(u.last_checkin_note.slice(0, 60))}${u.last_checkin_note.length > 60 ? "…" : ""}</div>` : ""}`
          : `<span class="muted-small">Пока нет отметок</span>`;
        const demoBadge = u.is_demo ? `<span class="badge neutral" style="margin-left:5px;">демо</span>` : "";
        return `
        <tr data-user-id="${u.tg_id}">
          <td>
            <div class="user-cell-name">${esc(displayName)}${demoBadge}</div>
            <div class="user-cell-meta mono">${esc(sub)}</div>
          </td>
          <td>${esc(u.habit_name || "—")}</td>
          <td>${u.onboarded ? `<span class="badge clean">Пройдена</span>` : `<span class="badge neutral">Нет</span>`}</td>
          <td class="mono">${u.current_streak} / ${u.best_streak}</td>
          <td class="mono">${u.total_clean} / ${u.total_relapses} (${u.clean_rate}%)</td>
          <td class="mono">${u.avg_mood !== null ? u.avg_mood + "/5" : "—"}</td>
          <td>${u.active_penalties > 0 ? `<span class="badge pending">${u.active_penalties}</span>` : `<span class="muted-small">0</span>`}</td>
          <td>${lastHtml}</td>
        </tr>`;
      })
      .join("");

    const mobileCards = state.users
      .map((u) => {
        const displayName = u.name || (u.username ? `@${u.username}` : `ID ${u.tg_id}`);
        return `
        <div class="m-card clickable" data-user-id="${u.tg_id}">
          <div class="m-card__top">
            <div>
              <div class="user-cell-name">${esc(displayName)} ${u.is_demo ? `<span class="badge neutral">демо</span>` : ""}</div>
              <div class="user-cell-meta mono">${u.username ? `@${esc(u.username)} · ` : ""}ID ${u.tg_id}</div>
            </div>
            ${u.active_penalties > 0 ? `<span class="badge pending">Задание: ${u.active_penalties}</span>` : u.onboarded ? `<span class="badge clean">Активен</span>` : `<span class="badge neutral">Без анкеты</span>`}
          </div>
          <div style="margin-top:7px;font-size:13px;">Цель: <strong>${esc(u.habit_name || "не указана")}</strong></div>
          <div class="m-card__stats mono">
            <span>Серия: ${u.current_streak}</span>
            <span>Чист/срыв: ${u.total_clean}/${u.total_relapses}</span>
            <span>Настр: ${u.avg_mood !== null ? u.avg_mood : "—"}</span>
          </div>
        </div>`;
      })
      .join("");

    host.innerHTML = `
      <div class="panel">
        <div class="toolbar">
          <input id="u-search" class="input" type="search" placeholder="Поиск: имя, @username, привычка, ID…" value="${esc(state.userSearch)}" />
          <select id="u-filter" class="select">
            <option value="all" ${state.userFilter === "all" ? "selected" : ""}>Все пользователи</option>
            <option value="onboarded" ${state.userFilter === "onboarded" ? "selected" : ""}>Прошли анкету</option>
            <option value="pending_penalty" ${state.userFilter === "pending_penalty" ? "selected" : ""}>Есть активное задание</option>
            <option value="has_relapses" ${state.userFilter === "has_relapses" ? "selected" : ""}>Были срывы</option>
          </select>
          <span class="muted-small" style="margin-left:auto;">Найдено: ${state.users.length}</span>
        </div>
        ${state.users.length ? `
          <div class="table-wrap">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Пользователь</th>
                  <th>Привычка</th>
                  <th>Анкета</th>
                  <th>Серия / рек.</th>
                  <th>Чист / срыв</th>
                  <th>Ср. настр.</th>
                  <th>Задания</th>
                  <th>Последняя отметка</th>
                </tr>
              </thead>
              <tbody>${rowsHtml}</tbody>
            </table>
          </div>
          <div class="mobile-list">${mobileCards}</div>
        ` : `<div class="empty-state">Пользователей по текущему фильтру нет.</div>`}
      </div>
    `;

    let deb = null;
    host.querySelector("#u-search").addEventListener("input", (e) => {
      state.userSearch = e.target.value;
      clearTimeout(deb);
      deb = setTimeout(loadUsersOnly, 240);
    });
    host.querySelector("#u-filter").addEventListener("change", (e) => {
      state.userFilter = e.target.value;
      loadUsersOnly();
    });
    host.querySelectorAll("[data-user-id]").forEach((el) => {
      el.addEventListener("click", () => openUserDrawer(Number(el.getAttribute("data-user-id"))));
    });
  }

  async function loadUsersOnly() {
    const qDemo = `include_demo=${state.includeDemo ? "true" : "false"}`;
    const res = await api(`/api/admin/users?${qDemo}&search=${encodeURIComponent(state.userSearch)}&filter=${encodeURIComponent(state.userFilter)}`);
    state.users = res.users;
    renderUsersTab(document.getElementById("tab-content"));
  }

  // --- Вкладка «Лента отметок» ---
  function renderCheckinsTab(host) {
    const rows = state.checkins
      .map((c) => {
        const who = c.user_name || (c.username ? `@${c.username}` : `ID ${c.tg_id}`);
        const tagsHtml = c.tags && c.tags.length
          ? `<div class="tag-row">${c.tags.map((t) => `<span class="tag-chip">${esc(t)}</span>`).join("")}</div>`
          : "";
        return `
        <tr data-user-id="${c.tg_id}">
          <td class="mono">${c.date}</td>
          <td>
            <div class="user-cell-name">${esc(who)}</div>
            <div class="user-cell-meta">${esc(c.habit_name || "—")}</div>
          </td>
          <td><span class="badge ${c.status}">${c.status === "clean" ? "Чистый день" : "Срыв"}</span></td>
          <td><span style="display:inline-flex;align-items:center;gap:6px;">${Icons.moodSvg(c.mood, 20)}<span>${c.mood}/5</span></span></td>
          <td class="mono">${c.craving}/5</td>
          <td>${c.trigger ? `<span class="badge relapse">${esc(c.trigger)}</span>` : `<span class="muted-small">—</span>`}</td>
          <td class="note-snippet">${c.note ? esc(c.note) : `<span class="muted-small">Без заметки</span>`}${tagsHtml}</td>
        </tr>`;
      })
      .join("");

    const mCards = state.checkins
      .map((c) => {
        const who = c.user_name || (c.username ? `@${c.username}` : `ID ${c.tg_id}`);
        return `
        <div class="m-card clickable" data-user-id="${c.tg_id}">
          <div class="m-card__top">
            <div>
              <div class="user-cell-name">${esc(who)}</div>
              <div class="user-cell-meta mono">${c.date} · ${esc(c.habit_name || "—")}</div>
            </div>
            <span class="badge ${c.status}">${c.status === "clean" ? "Чистый" : "Срыв"}</span>
          </div>
          ${c.note ? `<p style="margin-top:8px;font-size:13px;">${esc(c.note)}</p>` : ""}
          <div class="m-card__stats">
            <span>Настр: ${c.mood}/5</span>
            <span>Тяга: ${c.craving}/5</span>
            ${c.trigger ? `<span style="color:var(--danger)">Триггер: ${esc(c.trigger)}</span>` : ""}
          </div>
        </div>`;
      })
      .join("");

    host.innerHTML = `
      <div class="panel">
        <div class="toolbar">
          <input id="c-search" class="input" type="search" placeholder="Поиск: заметка, триггер или имя…" value="${esc(state.ciQuery)}" />
          <select id="c-status" class="select">
            <option value="all" ${state.ciStatus === "all" ? "selected" : ""}>Все статусы</option>
            <option value="clean" ${state.ciStatus === "clean" ? "selected" : ""}>Только чистые дни</option>
            <option value="relapse" ${state.ciStatus === "relapse" ? "selected" : ""}>Только срывы</option>
          </select>
          <button id="c-export-csv" type="button" class="btn btn-ghost btn-sm" style="margin-left:auto;">CSV отметок</button>
        </div>
        ${state.checkins.length ? `
          <div class="table-wrap">
            <table class="data-table">
              <thead>
                <tr>
                  <th>Дата</th>
                  <th>Пользователь</th>
                  <th>Статус</th>
                  <th>Настроение</th>
                  <th>Тяга</th>
                  <th>Триггер</th>
                  <th>Заметка и теги</th>
                </tr>
              </thead>
              <tbody>${rows}</tbody>
            </table>
          </div>
          <div class="mobile-list">${mCards}</div>
        ` : `<div class="empty-state">Отметок пока нет.</div>`}
      </div>
    `;

    let deb = null;
    host.querySelector("#c-search").addEventListener("input", (e) => {
      state.ciQuery = e.target.value;
      clearTimeout(deb);
      deb = setTimeout(loadCheckinsOnly, 240);
    });
    host.querySelector("#c-status").addEventListener("change", (e) => {
      state.ciStatus = e.target.value;
      loadCheckinsOnly();
    });
    host.querySelector("#c-export-csv").addEventListener("click", () => {
      downloadFile(`/api/admin/export/csv?table=checkins&include_demo=${state.includeDemo}`, "unhabit-checkins.csv");
    });
    host.querySelectorAll("[data-user-id]").forEach((el) => {
      el.addEventListener("click", () => openUserDrawer(Number(el.getAttribute("data-user-id"))));
    });
  }

  async function loadCheckinsOnly() {
    const qDemo = `include_demo=${state.includeDemo ? "true" : "false"}`;
    const res = await api(`/api/admin/checkins?${qDemo}&status=${encodeURIComponent(state.ciStatus)}&q=${encodeURIComponent(state.ciQuery)}`);
    state.checkins = res.checkins;
    renderCheckinsTab(document.getElementById("tab-content"));
  }

  // --- Вкладка «Наказания» ---
  function renderPenaltiesTab(host) {
    const rows = state.penalties
      .map((p) => {
        const who = p.user_name || (p.username ? `@${p.username}` : `ID ${p.tg_id}`);
        return `
        <tr data-user-id="${p.tg_id}">
          <td class="mono">${p.checkin_date}</td>
          <td><div class="user-cell-name">${esc(who)}</div><div class="user-cell-meta mono">ID ${p.tg_id}</div></td>
          <td><div style="font-weight:600;">${esc(p.title)}</div><div class="muted-small">${esc(p.description || "")}</div></td>
          <td><span class="badge neutral">${esc(p.category)}</span></td>
          <td><span class="badge ${p.status}">${p.status === "completed" ? "Выполнено" : "Активно"}</span></td>
          <td class="muted-small">${p.completion_note ? esc(p.completion_note) : "—"}</td>
        </tr>`;
      })
      .join("");

    const mCards = state.penalties
      .map((p) => {
        const who = p.user_name || (p.username ? `@${p.username}` : `ID ${p.tg_id}`);
        return `
        <div class="m-card clickable" data-user-id="${p.tg_id}">
          <div class="m-card__top">
            <div><div class="user-cell-name">${esc(who)}</div><div class="user-cell-meta mono">${p.checkin_date}</div></div>
            <span class="badge ${p.status}">${p.status === "completed" ? "Выполнено" : "Активно"}</span>
          </div>
          <div style="font-weight:600;margin-top:7px;">${esc(p.title)}</div>
          ${p.completion_note ? `<div class="muted-small" style="margin-top:4px;">«${esc(p.completion_note)}»</div>` : ""}
        </div>`;
      })
      .join("");

    host.innerHTML = `
      <div class="panel">
        <div class="toolbar">
          <select id="p-status" class="select">
            <option value="all" ${state.penStatus === "all" ? "selected" : ""}>Все задания</option>
            <option value="pending" ${state.penStatus === "pending" ? "selected" : ""}>Только активные</option>
            <option value="completed" ${state.penStatus === "completed" ? "selected" : ""}>Выполненные</option>
          </select>
          <span class="muted-small" style="margin-left:auto;">Всего: ${state.penalties.length}</span>
        </div>
        ${state.penalties.length ? `
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>Дата срыва</th><th>Пользователь</th><th>Задание</th><th>Категория</th><th>Статус</th><th>Комментарий</th></tr></thead>
              <tbody>${rows}</tbody>
            </table>
          </div>
          <div class="mobile-list">${mCards}</div>
        ` : `<div class="empty-state">Назначенных заданий пока нет.</div>`}
      </div>
    `;

    host.querySelector("#p-status").addEventListener("change", async (e) => {
      state.penStatus = e.target.value;
      const res = await api(`/api/admin/penalties?include_demo=${state.includeDemo}&status=${state.penStatus}`);
      state.penalties = res.penalties;
      renderPenaltiesTab(host);
    });
    host.querySelectorAll("[data-user-id]").forEach((el) => {
      el.addEventListener("click", () => openUserDrawer(Number(el.getAttribute("data-user-id"))));
    });
  }

  // --- Вкладка «Аналитика и выгрузки» ---
  function renderAnalyticsTab(host) {
    const ov = state.overview;
    const hMax = Math.max(1, ...ov.habits_breakdown.map((x) => x.count));
    const tMax = Math.max(1, ...ov.top_triggers.map((x) => x.count));

    const habitsHtml = ov.habits_breakdown.length
      ? ov.habits_breakdown
          .map(
            (h) => `
          <div class="bar-row">
            <div class="bar-row__top"><span>${esc(h.name)}</span><span class="mono">${h.count}</span></div>
            <div class="bar-track"><div class="bar-fill" style="width:${(h.count / hMax) * 100}%"></div></div>
          </div>`
          )
          .join("")
      : `<div class="muted-small">Данных пока нет.</div>`;

    const trigsHtml = ov.top_triggers.length
      ? ov.top_triggers
          .map(
            (t) => `
          <div class="bar-row">
            <div class="bar-row__top"><span>${esc(t.name)}</span><span class="mono">${t.count}</span></div>
            <div class="bar-track"><div class="bar-fill danger" style="width:${(t.count / tMax) * 100}%"></div></div>
          </div>`
          )
          .join("")
      : `<div class="muted-small">Срывов с указанными триггерами пока нет.</div>`;

    host.innerHTML = `
      <div class="analytics-grid">
        <div class="panel">
          <h2 style="font-family:var(--font-display);font-size:17px;">Популярные привычки</h2>
          <div class="bar-list">${habitsHtml}</div>
        </div>
        <div class="panel">
          <h2 style="font-family:var(--font-display);font-size:17px;">Главные триггеры срывов</h2>
          <div class="bar-list">${trigsHtml}</div>
        </div>
      </div>
      <div class="panel" style="margin-top:14px;">
        <h2 style="font-family:var(--font-display);font-size:17px;">Выгрузка отдельной базы владельца</h2>
        <p class="muted-small" style="margin-top:4px;">Файл <code>owner_db.sqlite</code> автоматически обновляется при каждом действии реальных пользователей (демо-аккаунты исключены).</p>
        <div class="export-grid">
          <button type="button" class="btn btn-primary" id="an-dl-sqlite">Скачать owner_db.sqlite</button>
          <button type="button" class="btn btn-ghost" id="an-dl-xlsx">Скачать Excel (.xlsx)</button>
          <button type="button" class="btn btn-ghost" id="an-dl-csv-u">Скачать CSV (Люди)</button>
        </div>
      <div class="panel" style="margin-top:14px;">
        <h2 style="font-family:var(--font-display);font-size:17px;">Подключение Telegram-бота (для Vercel)</h2>
        <p class="muted-small" style="margin-top:4px;">После первого деплоя на Vercel нажмите кнопку ниже — бот автоматически переключится на этот HTTPS-адрес и обновит кнопку меню Mini App.</p>
        <div style="margin-top:12px;">
          <button type="button" class="btn btn-primary" id="an-setup-webhook">Подключить Webhook бота</button>
        </div>
      </div>
    `;

    host.querySelector("#an-dl-sqlite").addEventListener("click", () => downloadFile("/api/admin/export/sqlite", "unhabit-owner-db.sqlite"));
    host.querySelector("#an-dl-xlsx").addEventListener("click", () => downloadFile(`/api/admin/export/xlsx?include_demo=${state.includeDemo}`, "unhabit-owner-report.xlsx"));
    host.querySelector("#an-dl-csv-u").addEventListener("click", () => downloadFile(`/api/admin/export/csv?table=users&include_demo=${state.includeDemo}`, "unhabit-users.csv"));
    host.querySelector("#an-setup-webhook").addEventListener("click", async () => {
      try {
        const res = await api("/api/admin/setup-webhook", { method: "POST" });
        showToast(`Webhook подключён: ${res.webapp_url}`);
      } catch (err) {
        showToast(err.message);
      }
    });
  }

  // --- Карточка пользователя (Drawer) ---
  async function openUserDrawer(tgId) {
    const backdrop = document.getElementById("drawer-backdrop");
    const body = document.getElementById("drawer-body");
    document.getElementById("drawer-title").textContent = "Загружаем профиль…";
    document.getElementById("drawer-sub").textContent = `ID ${tgId}`;
    body.innerHTML = `<div class="empty-state">Загрузка…</div>`;
    backdrop.classList.remove("hidden");

    try {
      const data = await api(`/api/admin/users/${tgId}`);
      const u = data.user;
      const s = data.stats;
      const displayName = u.name || (u.username ? `@${u.username}` : `ID ${u.tg_id}`);
      document.getElementById("drawer-title").textContent = displayName;
      document.getElementById("drawer-sub").textContent = `${u.username ? "@" + u.username + " · " : ""}ID ${u.tg_id}${u.is_demo ? " · демо" : ""}`;

      const ciHtml = data.checkins.length
        ? data.checkins
            .map((c) => {
              const tagsHtml = c.tags && c.tags.length
                ? `<div class="tag-row">${c.tags.map((t) => `<span class="tag-chip">${esc(t)}</span>`).join("")}</div>`
                : "";
              return `
              <div class="timeline-item">
                <div class="timeline-head">
                  <span class="mono" style="font-weight:600;">${c.date}</span>
                  <span class="badge ${c.status}">${c.status === "clean" ? "Чистый день" : "Срыв"}</span>
                </div>
                <div style="display:flex;align-items:center;gap:10px;margin-top:8px;font-size:13px;">
                  ${Icons.moodSvg(c.mood, 22)}
                  <span>${moodLabel(c.mood)} (${c.mood}/5)</span>
                  <span class="muted-small">· Тяга: ${c.craving}/5</span>
                </div>
                ${c.trigger ? `<div style="margin-top:6px;font-size:13px;color:var(--danger);"><strong>Триггер:</strong> ${esc(c.trigger)}</div>` : ""}
                ${c.note ? `<p style="margin-top:7px;font-size:13px;">${esc(c.note)}</p>` : ""}
                ${tagsHtml}
              </div>`;
            })
            .join("")
        : `<div class="muted-small">Пользователь ещё не делал ежедневных отметок.</div>`;

      const penHtml = data.penalties.length
        ? data.penalties
            .map(
              (p) => `
            <div class="timeline-item">
              <div class="timeline-head">
                <span style="font-weight:600;">${esc(p.title)}</span>
                <span class="badge ${p.status}">${p.status === "completed" ? "Выполнено" : "Активно"}</span>
              </div>
              <div class="muted-small mono" style="margin-top:3px;">${p.checkin_date}</div>
              ${p.completion_note ? `<p style="margin-top:5px;font-size:13px;">«${esc(p.completion_note)}»</p>` : ""}
            </div>`
            )
            .join("")
        : `<div class="muted-small">Наказаний нет.</div>`;

      body.innerHTML = `
        <div class="profile-grid">
          <div><div class="kv-label">Привычка</div><div class="kv-val">${esc(u.habit_name || "—")}</div></div>
          <div><div class="kv-label">Возраст / стаж</div><div class="kv-val">${u.age ? u.age + " лет" : "—"}${u.habit_duration ? " · " + esc(u.habit_duration) : ""}</div></div>
          <div><div class="kv-label">Серия / рекорд</div><div class="kv-val mono">${s.current_streak} / ${s.best_streak} дн.</div></div>
          <div><div class="kv-label">Устойчивость</div><div class="kv-val mono">${s.clean_rate}% (${s.total_clean} / ${s.total_relapses})</div></div>
          <div><div class="kv-label">Режим наказания</div><div class="kv-val">${esc(penaltyModeLabel(u.penalty_mode))}</div></div>
          <div><div class="kv-label">Напоминания</div><div class="kv-val mono">${u.reminder_enabled ? u.reminder_time + " UTC+" + u.tz_offset : "Выкл"}</div></div>
        </div>
        ${u.motivation ? `<div><div class="kv-label" style="margin-bottom:4px;">Личная мотивация</div><p style="font-size:13px;background:var(--surface-2);padding:11px 13px;border-radius:10px;">«${esc(u.motivation)}»</p></div>` : ""}
        <div>
          <h3 style="font-family:var(--font-display);font-size:16px;margin-bottom:8px;">Отметки (${data.checkins.length})</h3>
          <div style="display:flex;flex-direction:column;gap:8px;">${ciHtml}</div>
        </div>
        <div>
          <h3 style="font-family:var(--font-display);font-size:16px;margin-bottom:8px;">Задания после срывов (${data.penalties.length})</h3>
          <div style="display:flex;flex-direction:column;gap:8px;">${penHtml}</div>
        </div>
      `;
    } catch (err) {
      body.innerHTML = `<div class="auth-error">${esc(err.message)}</div>`;
    }
  }

  function closeDrawer() {
    document.getElementById("drawer-backdrop").classList.add("hidden");
  }

  // --- События ---
  function bindEvents() {
    document.getElementById("toggle-token-vis").addEventListener("click", (e) => {
      const inp = document.getElementById("admin-token-input");
      const show = inp.type === "password";
      inp.type = show ? "text" : "password";
      e.target.textContent = show ? "Скрыть" : "Показать";
    });

    document.getElementById("auth-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const val = document.getElementById("admin-token-input").value.trim();
      if (!val) {
        showAuthScreen("Введите ключ владельца.");
        return;
      }
      state.token = val;
      state.useTgAuth = false;
      try {
        await loadAll();
        localStorage.setItem(TOKEN_KEY, val);
        showAdminApp();
      } catch (err) {
        state.token = "";
        showAuthScreen(err.message || "Неверный ключ владельца");
      }
    });

    document.getElementById("btn-logout").addEventListener("click", () => {
      localStorage.removeItem(TOKEN_KEY);
      state.token = "";
      showAuthScreen("");
    });

    document.getElementById("include-demo-cb").addEventListener("change", (e) => {
      state.includeDemo = e.target.checked;
      loadAll().catch((err) => showToast(err.message));
    });

    document.getElementById("btn-sync").addEventListener("click", async () => {
      try {
        await api("/api/admin/sync", { method: "POST" });
        await loadAll();
        showToast("База владельца синхронизирована");
      } catch (err) {
        showToast(err.message);
      }
    });

    document.getElementById("btn-dl-sqlite").addEventListener("click", () => {
      downloadFile("/api/admin/export/sqlite", "unhabit-owner-db.sqlite");
    });

    document.getElementById("btn-dl-xlsx").addEventListener("click", () => {
      downloadFile(`/api/admin/export/xlsx?include_demo=${state.includeDemo}`, "unhabit-owner-report.xlsx");
    });

    document.getElementById("btn-theme").addEventListener("click", () => {
      const cur = document.body.getAttribute("data-theme") === "dark" ? "light" : "dark";
      localStorage.setItem("unhabit_admin_theme", cur);
      applyTheme(cur);
    });

    document.querySelectorAll(".tab-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.tab = btn.getAttribute("data-tab");
        renderTab();
      });
    });

    document.getElementById("drawer-close").addEventListener("click", closeDrawer);
    document.getElementById("drawer-backdrop").addEventListener("click", (e) => {
      if (e.target.id === "drawer-backdrop") closeDrawer();
    });
  }

  async function init() {
    hydrateIcons();
    applyTheme();
    bindEvents();

    if (tg) {
      try {
        tg.ready();
        tg.expand();
      } catch (_) {}
    }

    // 1. Попытка авто-входа через Telegram WebApp владельца
    if (tg && tg.initData) {
      state.useTgAuth = true;
      try {
        await loadAll();
        showAdminApp();
        return;
      } catch (err) {
        state.useTgAuth = false;
        if (err.status === 403 && !state.token) {
          showAuthScreen("Этот Telegram-аккаунт не указан в ADMIN_TG_IDS. Войдите по ключу владельца.");
          return;
        }
      }
    }

    // 2. Попытка авто-входа по сохранённому ADMIN_TOKEN
    if (state.token) {
      try {
        await loadAll();
        showAdminApp();
        return;
      } catch (_) {
        localStorage.removeItem(TOKEN_KEY);
        state.token = "";
      }
    }

    showAuthScreen("");
  }

  document.addEventListener("DOMContentLoaded", init);
})();
