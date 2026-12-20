/* UnHabit Telegram Mini App — клиентское приложение (vanilla JS, 0 ₽ API) */
(function () {
  "use strict";

  const Icons = window.UnHabitIcons;
  const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;

  const MONTHS_RU = [
    "январь", "февраль", "март", "апрель", "май", "июнь",
    "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь",
  ];
  const MONTHS_GEN_RU = [
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
  ];

  // Генерация стабильного демо-токена для обычного браузера
  function getDemoSession() {
    let token = localStorage.getItem("unhabit_demo_session");
    if (!token) {
      token = "demo-" + Math.random().toString(36).slice(2, 10) + "-" + Date.now().toString(36);
      localStorage.setItem("unhabit_demo_session", token);
    }
    return token;
  }

  const state = {
    boot: null,
    activeTab: "today",
    obStep: 1,
    obDraft: {
      name: "",
      age: "",
      habit_key: "smoking",
      habit_name: "",
      habit_duration: "6 месяцев – 2 года",
      motivation: "",
      penalty_mode: "tasks",
      penalty_categories: ["sport", "order", "mindfulness"],
      custom_penalty: "",
      reminder_enabled: true,
      reminder_time: "21:00",
      tz_offset: Math.round(-new Date().getTimezoneOffset() / 60) || 3,
    },
    calYear: new Date().getFullYear(),
    calMonth: new Date().getMonth() + 1,
    calData: null,
    adviceData: null,
    adviceFilter: "all",
    expandedAdvice: new Set(),
    penaltiesData: null,
    sheetOpen: false,
    sosOpen: false,
  };

  // --- Хелперы ---
  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function daysWord(n) {
    const abs = Math.abs(n) % 100;
    const n1 = abs % 10;
    if (abs >= 11 && abs <= 19) return "дней";
    if (n1 === 1) return "день";
    if (n1 >= 2 && n1 <= 4) return "дня";
    return "дней";
  }

  function formatDateRu(iso) {
    const [y, m, d] = iso.split("-").map(Number);
    return `${d} ${MONTHS_GEN_RU[(m - 1) % 12]} ${y}`;
  }

  function haptic(kind = "light") {
    try {
      if (tg && tg.HapticFeedback) {
        if (kind === "select") tg.HapticFeedback.selectionChanged();
        else tg.HapticFeedback.impactOccurred(kind);
      }
    } catch (_) {}
  }

  let toastTimer = null;
  function showToast(msg) {
    const el = document.getElementById("toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), 2600);
  }

  function applyTheme(pref) {
    let mode = pref || (state.boot && state.boot.user && state.boot.user.theme_pref) || "auto";
    if (mode === "auto") {
      if (tg && tg.colorScheme) mode = tg.colorScheme;
      else if (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches) mode = "dark";
      else mode = "light";
    }
    document.body.setAttribute("data-theme", mode === "dark" ? "dark" : "light");
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", mode === "dark" ? "#121614" : "#F6F4EF");
  }

  async function api(path, options = {}) {
    const headers = Object.assign({ "Content-Type": "application/json" }, options.headers || {});
    if (tg && tg.initData) {
      headers["X-Telegram-Init-Data"] = tg.initData;
    } else {
      headers["X-Demo-Session"] = getDemoSession();
    }
    const resp = await fetch(path, {
      method: options.method || "GET",
      headers,
      body: options.body ? JSON.stringify(options.body) : undefined,
    });
    if (!resp.ok) {
      let detail = "Ошибка запроса";
      try {
        const j = await resp.json();
        detail = j.detail || detail;
      } catch (_) {}
      throw new Error(detail);
    }
    return resp.json();
  }

  function updateBackButton() {
    if (!tg || !tg.BackButton) return;
    if (state.sheetOpen || state.sosOpen) tg.BackButton.show();
    else tg.BackButton.hide();
  }

  // --- Модальная шторка ---
  function openSheet(title, htmlContent, onBind) {
    document.getElementById("sheet-title").textContent = title;
    const body = document.getElementById("sheet-body");
    body.innerHTML = htmlContent;
    document.getElementById("sheet-backdrop").classList.remove("hidden");
    state.sheetOpen = true;
    updateBackButton();
    if (typeof onBind === "function") onBind(body);
  }

  function closeSheet() {
    document.getElementById("sheet-backdrop").classList.add("hidden");
    state.sheetOpen = false;
    updateBackButton();
  }

  // --- SOS таймер дыхания 4-7-8 ---
  let sosInterval = null;
  let sosSecondsLeft = 180;
  let sosCycleTick = 0;
  let sosRunning = false;

  function renderSosTimer() {
    const m = Math.floor(sosSecondsLeft / 60);
    const s = sosSecondsLeft % 60;
    document.getElementById("sos-countdown").textContent =
      `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  }

  function updateBreathPhase() {
    const circle = document.getElementById("breath-circle");
    const phaseEl = document.getElementById("breath-phase");
    const countEl = document.getElementById("breath-count");
    const pos = sosCycleTick % 19; // 4 вдох + 7 задержка + 8 выдох
    circle.classList.remove("inhale", "hold", "exhale");
    if (pos < 4) {
      circle.classList.add("inhale");
      phaseEl.textContent = "Вдох через нос";
      countEl.textContent = String(4 - pos);
    } else if (pos < 11) {
      circle.classList.add("hold");
      phaseEl.textContent = "Задержка";
      countEl.textContent = String(11 - pos);
    } else {
      circle.classList.add("exhale");
      phaseEl.textContent = "Медленный выдох";
      countEl.textContent = String(19 - pos);
    }
  }

  function stopSosTimer() {
    sosRunning = false;
    clearInterval(sosInterval);
    sosInterval = null;
    document.getElementById("sos-toggle-btn").textContent = "Начать дыхание";
    const circle = document.getElementById("breath-circle");
    circle.classList.remove("inhale", "hold", "exhale");
  }

  function openSos() {
    haptic("medium");
    const mot = state.boot && state.boot.user && state.boot.user.motivation;
    const motCard = document.getElementById("sos-motivation");
    if (mot) {
      motCard.classList.remove("hidden");
      motCard.innerHTML = `<div class="sos-card__title">Зачем вы это начали</div><p style="font-size:14px;">«${esc(mot)}»</p>`;
    } else {
      motCard.classList.add("hidden");
    }
    sosSecondsLeft = 180;
    sosCycleTick = 0;
    renderSosTimer();
    document.getElementById("breath-phase").textContent = "Готовы";
    document.getElementById("breath-count").textContent = "4–7–8";
    document.getElementById("sos-overlay").classList.remove("hidden");
    state.sosOpen = true;
    updateBackButton();
  }

  function closeSos() {
    stopSosTimer();
    document.getElementById("sos-overlay").classList.add("hidden");
    state.sosOpen = false;
    updateBackButton();
  }

  // --- Инициализация статичных иконок ---
  function hydrateStaticIcons() {
    document.querySelectorAll("[data-icon]").forEach((el) => {
      el.innerHTML = Icons.get(el.getAttribute("data-icon"));
    });
    document.getElementById("sheet-close").innerHTML = Icons.get("x");
    document.getElementById("sos-close").innerHTML = Icons.get("x");
  }

  // --- Рендер корня ---
  function render() {
    const root = document.getElementById("app-root");
    const tabBar = document.getElementById("tab-bar");
    const demoBanner = document.getElementById("demo-banner");

    if (!state.boot) return;
    if (state.boot.is_demo) {
      demoBanner.classList.remove("hidden");
      const seedBtn = document.getElementById("demo-seed-btn");
      if (seedBtn) {
        seedBtn.textContent = state.boot.stats.total_checkins > 0 ? "Обновить демо" : "Загрузить 20 демо-дней";
      }
    } else demoBanner.classList.add("hidden");

    applyTheme(state.boot.user.theme_pref);

    if (!state.boot.user.onboarded) {
      tabBar.classList.add("hidden");
      root.classList.add("no-tabs");
      renderOnboarding(root);
      return;
    }

    tabBar.classList.remove("hidden");
    root.classList.remove("no-tabs");
    document.querySelectorAll(".tab-item").forEach((btn) => {
      btn.classList.toggle("active", btn.getAttribute("data-tab") === state.activeTab);
    });

    if (state.activeTab === "today") renderToday(root);
    else if (state.activeTab === "calendar") renderCalendar(root);
    else if (state.activeTab === "advice") renderAdvice(root);
    else if (state.activeTab === "profile") renderProfile(root);
  }

  // --- 4-шаговая анкета ---
  function renderOnboarding(root) {
    const d = state.obDraft;
    const presets = state.boot.presets;
    const bars = [1, 2, 3, 4]
      .map((s) => `<div class="ob-step-bar ${s <= state.obStep ? "active" : ""}"></div>`)
      .join("");

    let content = "";
    if (state.obStep === 1) {
      content = `
        <h1 class="ob-title">Познакомимся перед стартом</h1>
        <p class="ob-desc">Короткая анкета на минуту поможет подстроить советы, напоминания и поддержку под вас.</p>
        <div class="field">
          <label class="field-label" for="ob-name">Как к вам обращаться?</label>
          <input id="ob-name" class="input" type="text" maxlength="60" placeholder="Например, Максим" value="${esc(d.name)}" />
        </div>
        <div class="field">
          <label class="field-label" for="ob-age">Возраст (необязательно)</label>
          <input id="ob-age" class="input" type="number" min="12" max="100" inputmode="numeric" placeholder="Например, 25" value="${esc(d.age)}" />
        </div>
      `;
    } else if (state.obStep === 2) {
      const habitChips = presets.habits
        .map(
          (h) => `<button type="button" class="chip ${d.habit_key === h.key ? "selected" : ""}" data-habit="${h.key}">${esc(h.name)}</button>`
        )
        .join("");
      const durChips = presets.durations
        .map(
          (dur) => `<button type="button" class="chip ${d.habit_duration === dur ? "selected" : ""}" data-dur="${esc(dur)}">${esc(dur)}</button>`
        )
        .join("");
      content = `
        <h1 class="ob-title">От какой привычки уходим?</h1>
        <p class="ob-desc">Выберите готовую или напишите свою. От этого зависят психологические советы.</p>
        <div class="field">
          <div class="chip-grid" id="ob-habits">${habitChips}</div>
        </div>
        <div class="field ${d.habit_key === "custom" ? "" : "hidden"}" id="ob-custom-habit-wrap">
          <label class="field-label" for="ob-habit-name">Своя привычка</label>
          <input id="ob-habit-name" class="input" type="text" maxlength="80" placeholder="Например, поздние перекусы" value="${esc(d.habit_name)}" />
        </div>
        <div class="field">
          <label class="field-label">Как давно она с вами?</label>
          <div class="chip-grid" id="ob-durations">${durChips}</div>
        </div>
        <div class="field">
          <label class="field-label" for="ob-motivation">Главная причина (покажем в SOS-момент)</label>
          <textarea id="ob-motivation" class="textarea" maxlength="500" placeholder="Например: хочу высыпаться, быть спокойнее и лучше чувствовать себя по утрам">${esc(d.motivation)}</textarea>
        </div>
      `;
    } else if (state.obStep === 3) {
      const modeCards = presets.penalty_modes
        .map(
          (m) => `
          <button type="button" class="choice-card ${d.penalty_mode === m.key ? "selected" : ""}" data-mode="${m.key}">
            <div class="choice-card__title">${esc(m.title)}</div>
            <div class="choice-card__desc">${esc(m.desc)}</div>
          </button>`
        )
        .join("");
      const catChips = presets.penalty_categories
        .map(
          (c) => `<button type="button" class="chip ${d.penalty_categories.includes(c.key) ? "selected" : ""}" data-pcat="${c.key}">${esc(c.label)}</button>`
        )
        .join("");
      content = `
        <h1 class="ob-title">Правило на случай срыва</h1>
        <p class="ob-desc">Наказание должно не унижать, а возвращать собранность. Выберите комфортный формат — его всегда можно сменить.</p>
        <div class="field choice-list" id="ob-modes">${modeCards}</div>
        <div class="field ${d.penalty_mode === "tasks" ? "" : "hidden"}" id="ob-cats-wrap">
          <label class="field-label">Какие задания предлагать?</label>
          <div class="chip-grid" id="ob-cats">${catChips}</div>
        </div>
        <div class="field ${d.penalty_mode === "custom" ? "" : "hidden"}" id="ob-custom-pen-wrap">
          <label class="field-label" for="ob-custom-pen">Ваше личное правило при срыве</label>
          <input id="ob-custom-pen" class="input" type="text" maxlength="240" placeholder="Например: 30 приседаний и 15 минут без телефона" value="${esc(d.custom_penalty)}" />
        </div>
      `;
    } else {
      const tzOpts = [2, 3, 4, 5, 6, 7, 8, 9, 10, 0, -5]
        .sort((a, b) => a - b)
        .map((tz) => `<option value="${tz}" ${Number(d.tz_offset) === tz ? "selected" : ""}>UTC${tz >= 0 ? "+" + tz : tz}${tz === 3 ? " (Москва)" : ""}</option>`)
        .join("");
      content = `
        <h1 class="ob-title">Ежедневное напоминание</h1>
        <p class="ob-desc">Раз в день бот в Telegram напомнит отметить настроение и зафиксировать итог дня.</p>
        <div class="card">
          <div class="profile-row">
            <div>
              <div style="font-weight:600;">Напоминать каждый день</div>
              <div class="muted-small">Уведомление придёт прямо в чат с ботом</div>
            </div>
            <input id="ob-rem-enabled" type="checkbox" ${d.reminder_enabled ? "checked" : ""} style="width:22px;height:22px;accent-color:var(--accent);" />
          </div>
          <div class="field" style="margin-top:14px;">
            <label class="field-label" for="ob-rem-time">Время напоминания</label>
            <input id="ob-rem-time" class="input mono" type="time" value="${esc(d.reminder_time)}" />
          </div>
          <div class="field" style="margin-bottom:0;">
            <label class="field-label" for="ob-tz">Часовой пояс</label>
            <select id="ob-tz" class="select">${tzOpts}</select>
          </div>
        </div>
      `;
    }

    root.innerHTML = `
      <div class="ob-wrap">
        <div class="ob-brand">${Icons.get("leaf")} UnHabit</div>
        <div class="ob-progress">${bars}</div>
        <div>${content}</div>
        <div class="ob-footer">
          ${state.obStep > 1 ? `<button type="button" id="ob-back" class="btn btn-ghost" style="width:auto;">${Icons.get("chevronLeft")}</button>` : ""}
          <button type="button" id="ob-next" class="btn btn-primary">${state.obStep === 4 ? "Начать путь" : "Далее"} ${state.obStep < 4 ? Icons.get("arrowRight") : Icons.get("check")}</button>
        </div>
      </div>
    `;

    // Привязка обработчиков онбординга
    if (state.obStep === 1) {
      root.querySelector("#ob-name").addEventListener("input", (e) => { d.name = e.target.value; });
      root.querySelector("#ob-age").addEventListener("input", (e) => { d.age = e.target.value; });
    } else if (state.obStep === 2) {
      root.querySelectorAll("[data-habit]").forEach((btn) => {
        btn.addEventListener("click", () => {
          haptic("select");
          d.habit_key = btn.getAttribute("data-habit");
          renderOnboarding(root);
        });
      });
      root.querySelectorAll("[data-dur]").forEach((btn) => {
        btn.addEventListener("click", () => {
          haptic("select");
          d.habit_duration = btn.getAttribute("data-dur");
          renderOnboarding(root);
        });
      });
      const hn = root.querySelector("#ob-habit-name");
      if (hn) hn.addEventListener("input", (e) => { d.habit_name = e.target.value; });
      root.querySelector("#ob-motivation").addEventListener("input", (e) => { d.motivation = e.target.value; });
    } else if (state.obStep === 3) {
      root.querySelectorAll("[data-mode]").forEach((btn) => {
        btn.addEventListener("click", () => {
          haptic("select");
          d.penalty_mode = btn.getAttribute("data-mode");
          renderOnboarding(root);
        });
      });
      root.querySelectorAll("[data-pcat]").forEach((btn) => {
        btn.addEventListener("click", () => {
          haptic("select");
          const key = btn.getAttribute("data-pcat");
          if (d.penalty_categories.includes(key)) {
            if (d.penalty_categories.length > 1) {
              d.penalty_categories = d.penalty_categories.filter((x) => x !== key);
            }
          } else {
            d.penalty_categories.push(key);
          }
          renderOnboarding(root);
        });
      });
      const cp = root.querySelector("#ob-custom-pen");
      if (cp) cp.addEventListener("input", (e) => { d.custom_penalty = e.target.value; });
    } else {
      root.querySelector("#ob-rem-enabled").addEventListener("change", (e) => { d.reminder_enabled = e.target.checked; });
      root.querySelector("#ob-rem-time").addEventListener("change", (e) => { d.reminder_time = e.target.value; });
      root.querySelector("#ob-tz").addEventListener("change", (e) => { d.tz_offset = Number(e.target.value); });
    }

    const backBtn = root.querySelector("#ob-back");
    if (backBtn) {
      backBtn.addEventListener("click", () => {
        haptic("light");
        state.obStep -= 1;
        renderOnboarding(root);
      });
    }

    root.querySelector("#ob-next").addEventListener("click", async () => {
      haptic("light");
      if (state.obStep === 1) {
        if (!d.name.trim()) { showToast("Пожалуйста, укажите имя"); return; }
        state.obStep = 2;
        renderOnboarding(root);
      } else if (state.obStep === 2) {
        if (d.habit_key === "custom" && !d.habit_name.trim()) {
          showToast("Напишите название своей привычки");
          return;
        }
        state.obStep = 3;
        renderOnboarding(root);
      } else if (state.obStep === 3) {
        if (d.penalty_mode === "custom" && !d.custom_penalty.trim()) {
          showToast("Опишите своё обещание или выберите другой режим");
          return;
        }
        state.obStep = 4;
        renderOnboarding(root);
      } else {
        try {
          const payload = {
            name: d.name.trim(),
            age: d.age ? Number(d.age) : null,
            habit_key: d.habit_key,
            habit_name: d.habit_name.trim(),
            habit_duration: d.habit_duration,
            motivation: d.motivation.trim(),
            penalty_mode: d.penalty_mode,
            penalty_categories: d.penalty_categories,
            custom_penalty: d.custom_penalty.trim(),
            reminder_enabled: d.reminder_enabled,
            reminder_time: d.reminder_time || "21:00",
            tz_offset: Number(d.tz_offset),
          };
          state.boot = await api("/api/onboarding", { method: "POST", body: payload });
          state.activeTab = "today";
          render();
          showToast("Анкета сохранена. Хорошего старта!");
        } catch (err) {
          showToast(err.message);
        }
      }
    });
  }

  // --- Вкладка «Сегодня» ---
  function renderToday(root) {
    const { user, stats, today_checkin, pending_penalties, daily_advice, today } = state.boot;
    const greetingName = user.name || "друг";
    const habitTitle = user.habit_name || "Моя привычка";

    let livesHtml = "";
    if (user.penalty_mode === "lives") {
      const left = Number(user.lives_left ?? 3);
      livesHtml = `<div class="lives-row" title="Жизни в этом месяце">${[1, 2, 3]
        .map((i) => `<span class="${i <= left ? "" : "is-lost"}">${Icons.get(i <= left ? "heart" : "heartEmpty")}</span>`)
        .join("")}</div>`;
    }

    const pendingBlock = pending_penalties.length
      ? `
      <section class="penalty-card section-gap">
        <div class="penalty-badge">${Icons.get("alert")} Активное задание · ${formatDateRu(pending_penalties[0].checkin_date)}</div>
        <div class="penalty-title">${esc(pending_penalties[0].title)}</div>
        <p class="penalty-desc">${esc(pending_penalties[0].description)}</p>
        <button type="button" class="btn btn-danger btn-sm" id="complete-top-penalty">${Icons.get("check")} Я выполнил</button>
      </section>`
      : "";

    let checkinCard = "";
    if (today_checkin) {
      const isClean = today_checkin.status === "clean";
      const moodObj = state.boot.presets.moods.find((m) => m.level === today_checkin.mood) || { label: "Ровно" };
      checkinCard = `
        <section class="card section-gap">
          <div class="today-done">
            <div class="today-done__left">
              ${Icons.moodSvg(today_checkin.mood, 38)}
              <div>
                <div class="today-done__title">${isClean ? "Сегодня чистый день" : "Сегодня отмечен срыв"}</div>
                <div class="muted-small">Настроение: ${esc(moodObj.label)} · Тяга: ${today_checkin.craving}/5</div>
              </div>
            </div>
            <button type="button" class="btn btn-ghost btn-sm" style="width:auto;" id="edit-today-btn">Изменить</button>
          </div>
          ${today_checkin.note ? `<p class="today-done__note">«${esc(today_checkin.note)}»</p>` : ""}
        </section>`;
    } else {
      checkinCard = `
        <section class="card section-gap">
          <div class="card-title-row">
            <h2 class="card-title">Отметка за сегодня</h2>
            <span class="muted-small mono">${today.slice(5).split("-").reverse().join(".")}</span>
          </div>
          <p class="muted-small">Зафиксируйте итог дня, настроение и пару слов о том, как всё прошло.</p>
          <div class="checkin-actions">
            <button type="button" class="btn btn-primary" id="btn-ci-clean">${Icons.get("checkCircle")} Чистый</button>
            <button type="button" class="btn btn-danger-soft" id="btn-ci-relapse">${Icons.get("alert")} Срыв</button>
          </div>
        </section>`;
    }

    const avgMoodStr = stats.avg_mood !== null ? `${stats.avg_mood}` : "—";
    const isBookmarked = state.boot.bookmarks.includes(daily_advice.id);

    root.innerHTML = `
      <header class="page-header">
        <div>
          <h1 class="page-title">Привет, ${esc(greetingName)}</h1>
          <p class="page-sub">${formatDateRu(today)}</p>
        </div>
        <button type="button" class="sos-pill" id="open-sos-btn">${Icons.get("wind")} SOS</button>
      </header>

      <section class="hero-card">
        <div class="hero-top">
          <span class="habit-tag">${Icons.get("leaf")} ${esc(habitTitle)}</span>
          ${livesHtml}
        </div>
        <div class="hero-streak">
          <span class="streak-num">${stats.current_streak}</span>
          <div class="streak-meta">
            <span class="streak-unit">${daysWord(stats.current_streak)} подряд</span>
            <span class="streak-caption">без привычки</span>
          </div>
        </div>
        <div class="progress-wrap">
          <div class="progress-labels">
            <span>До вехи ${stats.next_milestone} ${daysWord(stats.next_milestone)}</span>
            <span class="mono">${stats.milestone_progress}%</span>
          </div>
          <div class="progress-track">
            <div class="progress-fill" style="width:${stats.milestone_progress}%"></div>
          </div>
        </div>
        <div class="mini-metrics">
          <div class="mini-metric">
            <span class="mini-metric__val">${stats.best_streak}</span>
            <span class="mini-metric__lbl">Рекорд</span>
          </div>
          <div class="mini-metric">
            <span class="mini-metric__val">${stats.clean_rate}%</span>
            <span class="mini-metric__lbl">Чистых дней</span>
          </div>
          <div class="mini-metric">
            <span class="mini-metric__val">${avgMoodStr}</span>
            <span class="mini-metric__lbl">Ср. настроение</span>
          </div>
        </div>
      </section>

      ${pendingBlock}
      ${checkinCard}

      <section class="card section-gap">
        <div class="card-title-row">
          <span class="advice-card__badge">Совет дня</span>
          <button type="button" class="bookmark-btn ${isBookmarked ? "active" : ""}" id="daily-bm-btn" aria-label="В избранное">
            ${Icons.get(isBookmarked ? "bookmarkFilled" : "bookmark")}
          </button>
        </div>
        <h2 class="card-title">${esc(daily_advice.title)}</h2>
        <p class="advice-card__text">${esc(daily_advice.summary)}</p>
        <ol class="advice-steps">
          ${daily_advice.steps.map((s) => `<li>${esc(s)}</li>`).join("")}
        </ol>
        <div class="advice-card__footer">
          <span class="muted-small mono">~${daily_advice.minutes} мин</span>
          <button type="button" class="btn btn-soft btn-sm" style="width:auto;" id="goto-advice-btn">Все советы ${Icons.get("chevronRight")}</button>
        </div>
      </section>
    `;

    root.querySelector("#open-sos-btn").addEventListener("click", openSos);
    const cleanBtn = root.querySelector("#btn-ci-clean");
    if (cleanBtn) cleanBtn.addEventListener("click", () => openCheckinSheet(today, "clean"));
    const relBtn = root.querySelector("#btn-ci-relapse");
    if (relBtn) relBtn.addEventListener("click", () => openCheckinSheet(today, "relapse"));
    const editBtn = root.querySelector("#edit-today-btn");
    if (editBtn) editBtn.addEventListener("click", () => openCheckinSheet(today, today_checkin.status, today_checkin));
    const penBtn = root.querySelector("#complete-top-penalty");
    if (penBtn) {
      penBtn.addEventListener("click", async () => {
        try {
          haptic("medium");
          const res = await api(`/api/penalties/${pending_penalties[0].id}/complete`, { method: "POST", body: {} });
          state.boot.pending_penalties = res.pending_penalties;
          state.penaltiesData = null;
          render();
          showToast("Задание выполнено — двигаемся дальше!");
        } catch (err) {
          showToast(err.message);
        }
      });
    }
    root.querySelector("#daily-bm-btn").addEventListener("click", async () => {
      try {
        haptic("select");
        const res = await api(`/api/bookmarks/${daily_advice.id}`, { method: "POST" });
        state.boot.bookmarks = res.bookmarks;
        state.adviceData = null;
        renderToday(root);
      } catch (err) {
        showToast(err.message);
      }
    });
    root.querySelector("#goto-advice-btn").addEventListener("click", () => {
      state.activeTab = "advice";
      render();
    });
  }

  // --- Шторка ежедневной отметки ---
  function openCheckinSheet(dateStr, initialStatus = "clean", existing = null) {
    const presets = state.boot.presets;
    const draft = {
      status: existing ? existing.status : initialStatus,
      mood: existing ? existing.mood : (initialStatus === "clean" ? 4 : 2),
      craving: existing ? existing.craving : (initialStatus === "clean" ? 2 : 4),
      trigger: existing ? existing.trigger : "",
      tags: existing ? [...(existing.tags || [])] : [],
      note: existing ? existing.note : "",
    };

    const renderForm = (body) => {
      const moodBtns = presets.moods
        .map(
          (m) => `
          <button type="button" class="mood-btn ${draft.mood === m.level ? "selected" : ""}" data-mood="${m.level}">
            ${Icons.moodSvg(m.level, 26)}
            <span>${esc(m.short)}</span>
          </button>`
        )
        .join("");

      const cravingBtns = [1, 2, 3, 4, 5]
        .map((n) => `<button type="button" class="craving-btn ${draft.craving === n ? "selected" : ""}" data-crav="${n}">${n}</button>`)
        .join("");

      const trigChips = presets.triggers
        .map((t) => `<button type="button" class="chip danger ${draft.trigger === t ? "selected" : ""}" data-trig="${esc(t)}">${esc(t)}</button>`)
        .join("");

      const tagChips = presets.day_tags
        .map((t) => `<button type="button" class="chip ${draft.tags.includes(t) ? "selected" : ""}" data-tag="${esc(t)}">${esc(t)}</button>`)
        .join("");

      body.innerHTML = `
        <div class="field">
          <div class="checkin-actions" style="margin-top:0;">
            <button type="button" class="btn ${draft.status === "clean" ? "btn-primary" : "btn-ghost"}" data-st="clean">${Icons.get("checkCircle")} Чистый</button>
            <button type="button" class="btn ${draft.status === "relapse" ? "btn-danger" : "btn-ghost"}" data-st="relapse">${Icons.get("alert")} Срыв</button>
          </div>
        </div>
        <div class="field">
          <label class="field-label">Настроение</label>
          <div class="mood-row">${moodBtns}</div>
        </div>
        <div class="field">
          <label class="field-label">Сила тяги (1 — спокойно, 5 — очень сильно)</label>
          <div class="craving-row">${cravingBtns}</div>
        </div>
        ${draft.status === "relapse" ? `
        <div class="field">
          <label class="field-label">Что стало триггером?</label>
          <div class="chip-grid">${trigChips}</div>
        </div>` : ""}
        <div class="field">
          <label class="field-label">Что было сегодня?</label>
          <div class="chip-grid">${tagChips}</div>
        </div>
        <div class="field">
          <label class="field-label" for="ci-note">Как прошёл день?</label>
          <textarea id="ci-note" class="textarea" maxlength="1000" placeholder="Пару строк о мыслях, победах или сложных моментах…">${esc(draft.note)}</textarea>
        </div>
        <button type="button" id="ci-save" class="btn ${draft.status === "relapse" ? "btn-danger" : "btn-primary"}">Сохранить отметку</button>
      `;

      body.querySelectorAll("[data-st]").forEach((b) => {
        b.addEventListener("click", () => { haptic("select"); draft.status = b.getAttribute("data-st"); renderForm(body); });
      });
      body.querySelectorAll("[data-mood]").forEach((b) => {
        b.addEventListener("click", () => { haptic("select"); draft.mood = Number(b.getAttribute("data-mood")); renderForm(body); });
      });
      body.querySelectorAll("[data-crav]").forEach((b) => {
        b.addEventListener("click", () => { haptic("select"); draft.craving = Number(b.getAttribute("data-crav")); renderForm(body); });
      });
      body.querySelectorAll("[data-trig]").forEach((b) => {
        b.addEventListener("click", () => { haptic("select"); draft.trigger = b.getAttribute("data-trig"); renderForm(body); });
      });
      body.querySelectorAll("[data-tag]").forEach((b) => {
        b.addEventListener("click", () => {
          haptic("select");
          const t = b.getAttribute("data-tag");
          draft.tags = draft.tags.includes(t) ? draft.tags.filter((x) => x !== t) : [...draft.tags, t];
          renderForm(body);
        });
      });
      body.querySelector("#ci-note").addEventListener("input", (e) => { draft.note = e.target.value; });
      body.querySelector("#ci-save").addEventListener("click", async () => {
        try {
          const res = await api("/api/checkins", {
            method: "POST",
            body: {
              date: dateStr,
              status: draft.status,
              mood: draft.mood,
              craving: draft.craving,
              trigger: draft.status === "relapse" ? draft.trigger : "",
              tags: draft.tags,
              note: draft.note,
            },
          });
          state.boot.user = res.user;
          state.boot.stats = res.stats;
          state.boot.pending_penalties = res.pending_penalties;
          state.boot.daily_advice = res.daily_advice;
          if (dateStr === state.boot.today) state.boot.today_checkin = res.checkin;
          state.calData = null;
          state.penaltiesData = null;
          closeSheet();
          render();
          if (res.created_penalty) {
            showToast(`Назначено задание: ${res.created_penalty.title}`);
          } else {
            showToast("Отметка сохранена");
          }
        } catch (err) {
          showToast(err.message);
        }
      });
    };

    openSheet(`Отметка · ${formatDateRu(dateStr)}`, "", renderForm);
  }

  // --- Вкладка «Календарь» ---
  async function renderCalendar(root) {
    if (!state.calData || state.calData.year !== state.calYear || state.calData.month !== state.calMonth) {
      root.innerHTML = `<div class="boot-loader"><div class="boot-ring"></div><span>Загружаем календарь…</span></div>`;
      try {
        state.calData = await api(`/api/calendar/${state.calYear}/${state.calMonth}`);
      } catch (err) {
        root.innerHTML = `<div class="card empty-state">${esc(err.message)}</div>`;
        return;
      }
    }

    const cal = state.calData;
    const byDate = {};
    cal.checkins.forEach((c) => { byDate[c.date] = c; });
    const penByDate = {};
    cal.penalties.forEach((p) => { penByDate[p.checkin_date] = p; });
    const moodColor = {};
    state.boot.presets.moods.forEach((m) => { moodColor[m.level] = m.color; });

    const cells = [];
    for (let i = 0; i < cal.first_weekday; i++) {
      cells.push(`<div class="cal-day empty"></div>`);
    }
    for (let day = 1; day <= cal.days_in_month; day++) {
      const iso = `${cal.year}-${String(cal.month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
      const ci = byDate[iso];
      const cls = ["cal-day"];
      if (ci) cls.push(ci.status);
      if (iso === cal.today) cls.push("today");
      if (iso > cal.today) cls.push("future");
      const dot = ci ? `<span class="cal-dot" style="background:${moodColor[ci.mood] || "#999"}"></span>` : "";
      cells.push(`<button type="button" class="${cls.join(" ")}" data-date="${iso}" ${iso > cal.today ? "disabled" : ""}><span>${day}</span>${dot}</button>`);
    }

    const sum = cal.summary;
    const distTotal = Object.values(sum.mood_distribution).reduce((a, b) => a + b, 0);
    const barSegs = [1, 2, 3, 4, 5]
      .filter((lv) => sum.mood_distribution[String(lv)] > 0)
      .map((lv) => {
        const pct = (sum.mood_distribution[String(lv)] / Math.max(distTotal, 1)) * 100;
        return `<div class="mood-bar__seg" style="width:${pct}%;background:${moodColor[lv]}"></div>`;
      })
      .join("");

    const triggersHtml = sum.top_triggers.length
      ? `<div class="trigger-list">${sum.top_triggers
          .map((t) => `<div class="trigger-row"><span>${esc(t.name)}</span><span class="trigger-count">${t.count}</span></div>`)
          .join("")}</div>`
      : `<p class="muted-small" style="margin-top:6px;">В этом месяце срывов с триггерами не зафиксировано.</p>`;

    root.innerHTML = `
      <header class="page-header">
        <div>
          <h1 class="page-title">Календарь</h1>
          <p class="page-sub">Нажмите на день, чтобы посмотреть детали</p>
        </div>
      </header>

      <section class="card">
        <div class="cal-header">
          <button type="button" class="icon-btn" id="cal-prev" aria-label="Предыдущий месяц">${Icons.get("chevronLeft")}</button>
          <span class="cal-month-title">${MONTHS_RU[cal.month - 1]} ${cal.year}</span>
          <button type="button" class="icon-btn" id="cal-next" aria-label="Следующий месяц">${Icons.get("chevronRight")}</button>
        </div>
        <div class="cal-weekdays">
          <span>Пн</span><span>Вт</span><span>Ср</span><span>Чт</span><span>Пт</span><span>Сб</span><span>Вс</span>
        </div>
        <div class="cal-grid">${cells.join("")}</div>
        <div class="cal-legend">
          <span class="legend-item"><span class="legend-swatch" style="background:var(--accent-soft);border:1px solid var(--accent)"></span>Чистый день</span>
          <span class="legend-item"><span class="legend-swatch" style="background:var(--danger-soft);border:1px solid var(--danger)"></span>Срыв</span>
          <span class="legend-item"><span class="legend-swatch" style="background:var(--warn);border-radius:50%"></span>Точка — настроение</span>
        </div>
      </section>

      <section class="card section-gap">
        <h2 class="card-title">Сводка за месяц</h2>
        <div class="mini-metrics" style="border-top:0;padding-top:8px;margin-top:6px;">
          <div class="mini-metric">
            <span class="mini-metric__val" style="color:var(--accent)">${sum.clean_days}</span>
            <span class="mini-metric__lbl">Чистых дней</span>
          </div>
          <div class="mini-metric">
            <span class="mini-metric__val" style="color:var(--danger)">${sum.relapse_days}</span>
            <span class="mini-metric__lbl">Срывов</span>
          </div>
          <div class="mini-metric">
            <span class="mini-metric__val">${sum.clean_rate}%</span>
            <span class="mini-metric__lbl">Устойчивость</span>
          </div>
        </div>
        <div style="margin-top:14px;">
          <div class="muted-small">Распределение настроения ${sum.avg_mood ? `(среднее ${sum.avg_mood}/5)` : ""}</div>
          <div class="mood-bar">${barSegs}</div>
        </div>
        <div style="margin-top:14px;">
          <div class="muted-small" style="font-weight:600;color:var(--ink);">Главные триггеры</div>
          ${triggersHtml}
        </div>
      </section>
    `;

    root.querySelector("#cal-prev").addEventListener("click", () => {
      haptic("select");
      state.calMonth -= 1;
      if (state.calMonth < 1) { state.calMonth = 12; state.calYear -= 1; }
      renderCalendar(root);
    });
    root.querySelector("#cal-next").addEventListener("click", () => {
      haptic("select");
      state.calMonth += 1;
      if (state.calMonth > 12) { state.calMonth = 1; state.calYear += 1; }
      renderCalendar(root);
    });
    root.querySelectorAll("[data-date]").forEach((btn) => {
      btn.addEventListener("click", () => {
        haptic("light");
        const iso = btn.getAttribute("data-date");
        const ci = byDate[iso] || null;
        const pen = penByDate[iso] || null;
        openDayDetail(iso, ci, pen, cal.today);
      });
    });
  }

  function openDayDetail(iso, ci, pen, todayStr) {
    const diffDays = Math.round((new Date(todayStr) - new Date(iso)) / 86400000);
    const canEdit = diffDays >= 0 && diffDays <= 7;

    if (!ci) {
      openSheet(formatDateRu(iso), `
        <p class="muted-small" style="margin-bottom:16px;">За этот день отметки пока нет.</p>
        ${canEdit ? `<button type="button" class="btn btn-primary" id="dd-add">Отметить этот день</button>` : `<p class="muted-small">Редактировать можно только последние 7 дней.</p>`}
      `, (body) => {
        const addBtn = body.querySelector("#dd-add");
        if (addBtn) addBtn.addEventListener("click", () => openCheckinSheet(iso, "clean", null));
      });
      return;
    }

    const moodObj = state.boot.presets.moods.find((m) => m.level === ci.mood) || { label: "Нормально" };
    const tagsHtml = ci.tags && ci.tags.length
      ? `<div class="chip-grid" style="margin-top:10px;">${ci.tags.map((t) => `<span class="chip">${esc(t)}</span>`).join("")}</div>`
      : "";
    const penHtml = pen
      ? `<div class="card section-gap" style="background:var(--surface-2);box-shadow:none;">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:4px;">
            <span style="font-size:12px;font-weight:600;color:var(--muted);">Задание за день</span>
            <span class="status-pill ${pen.status}">${pen.status === "completed" ? "Выполнено" : "Активно"}</span>
          </div>
          <div style="font-weight:600;">${esc(pen.title)}</div>
          ${pen.completion_note ? `<div class="muted-small" style="margin-top:4px;">«${esc(pen.completion_note)}»</div>` : ""}
        </div>`
      : "";

    openSheet(formatDateRu(iso), `
      <div class="today-done">
        <div class="today-done__left">
          ${Icons.moodSvg(ci.mood, 42)}
          <div>
            <div class="today-done__title" style="color:${ci.status === "clean" ? "var(--accent)" : "var(--danger)"}">
              ${ci.status === "clean" ? "Чистый день" : "Был срыв"}
            </div>
            <div class="muted-small">Настроение: ${esc(moodObj.label)} · Тяга: ${ci.craving}/5</div>
          </div>
        </div>
      </div>
      ${ci.trigger ? `<div style="margin-top:12px;font-size:14px;"><strong>Триггер:</strong> ${esc(ci.trigger)}</div>` : ""}
      ${tagsHtml}
      ${ci.note ? `<div class="card section-gap" style="background:var(--surface-2);box-shadow:none;"><p style="font-size:14px;">${esc(ci.note)}</p></div>` : ""}
      ${penHtml}
      ${canEdit ? `<button type="button" class="btn btn-ghost section-gap" id="dd-edit">${Icons.get("edit")} Редактировать запись</button>` : ""}
    `, (body) => {
      const ed = body.querySelector("#dd-edit");
      if (ed) ed.addEventListener("click", () => openCheckinSheet(iso, ci.status, ci));
    });
  }

  // --- Вкладка «Советы» ---
  async function renderAdvice(root) {
    if (!state.adviceData) {
      root.innerHTML = `<div class="boot-loader"><div class="boot-ring"></div><span>Загружаем советы…</span></div>`;
      try {
        state.adviceData = await api("/api/advice");
      } catch (err) {
        root.innerHTML = `<div class="card empty-state">${esc(err.message)}</div>`;
        return;
      }
    }

    const data = state.adviceData;
    const bmSet = new Set(state.boot.bookmarks || []);
    const filtered = data.items.filter((item) => {
      if (state.adviceFilter === "all") return true;
      if (state.adviceFilter === "bookmarks") return bmSet.has(item.id);
      return item.category === state.adviceFilter;
    });

    const catPills = data.categories
      .map((c) => `<button type="button" class="filter-pill ${state.adviceFilter === c.key ? "active" : ""}" data-filter="${c.key}">${esc(c.label)}</button>`)
      .join("");

    const cards = filtered.length
      ? filtered
          .map((item) => {
            const open = state.expandedAdvice.has(item.id);
            const bm = bmSet.has(item.id);
            return `
            <article class="card advice-list-card" data-advice-id="${item.id}">
              <div class="advice-list-card__head">
                <div style="min-width:0;">
                  ${item.is_for_user_habit ? `<div style="margin-bottom:5px;"><span class="advice-card__badge">Под вашу привычку</span></div>` : ""}
                  <h2 class="card-title">${esc(item.title)}</h2>
                  <p class="muted-small" style="margin-top:4px;">${esc(item.summary)}</p>
                </div>
                <button type="button" class="bookmark-btn ${bm ? "active" : ""}" data-bm="${item.id}" aria-label="Сохранить">
                  ${Icons.get(bm ? "bookmarkFilled" : "bookmark")}
                </button>
              </div>
              ${open ? `
              <div class="advice-expand">
                <ol class="advice-steps">${item.steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ol>
                <div class="muted-small mono" style="margin-top:10px;">Время на технику: ~${item.minutes} мин</div>
              </div>` : ""}
            </article>`;
          })
          .join("")
      : `<div class="card empty-state">В этой категории пока пусто. Нажмите на флажок у любого совета, чтобы сохранить его.</div>`;

    root.innerHTML = `
      <header class="page-header">
        <div>
          <h1 class="page-title">Психосоветы</h1>
          <p class="page-sub">Локальная база КПТ-техник (бесплатно)</p>
        </div>
      </header>

      <div class="sos-banner" id="advice-sos-banner" role="button" tabindex="0">
        <div>
          <div class="sos-banner__title">Прямо сейчас сильно тянет?</div>
          <div class="muted-small">Откройте дыхание 4–7–8 и 3-минутный таймер</div>
        </div>
        <span style="color:var(--danger);">${Icons.get("wind")}</span>
      </div>

      <div class="filter-scroll">${catPills}</div>
      <div>${cards}</div>
    `;

    root.querySelector("#advice-sos-banner").addEventListener("click", openSos);
    root.querySelectorAll("[data-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        haptic("select");
        state.adviceFilter = btn.getAttribute("data-filter");
        renderAdvice(root);
      });
    });
    root.querySelectorAll("[data-bm]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        const id = btn.getAttribute("data-bm");
        try {
          haptic("select");
          const res = await api(`/api/bookmarks/${id}`, { method: "POST" });
          state.boot.bookmarks = res.bookmarks;
          renderAdvice(root);
        } catch (err) {
          showToast(err.message);
        }
      });
    });
    root.querySelectorAll("[data-advice-id]").forEach((card) => {
      card.addEventListener("click", () => {
        haptic("light");
        const id = card.getAttribute("data-advice-id");
        if (state.expandedAdvice.has(id)) state.expandedAdvice.delete(id);
        else state.expandedAdvice.add(id);
        renderAdvice(root);
      });
    });
  }

  // --- Вкладка «Профиль» ---
  async function renderProfile(root) {
    if (!state.penaltiesData) {
      try {
        const res = await api("/api/penalties");
        state.penaltiesData = res.penalties;
      } catch (_) {
        state.penaltiesData = [];
      }
    }

    const user = state.boot.user;
    const modeObj = state.boot.presets.penalty_modes.find((m) => m.key === user.penalty_mode) || { title: user.penalty_mode };
    const penHistory = state.penaltiesData.length
      ? state.penaltiesData
          .map(
            (p) => `
          <div class="history-item">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
              <span style="font-weight:600;font-size:14px;">${esc(p.title)}</span>
              <span class="status-pill ${p.status}">${p.status === "completed" ? "Готово" : "Ждёт"}</span>
            </div>
            <div class="muted-small" style="margin-top:2px;">${formatDateRu(p.checkin_date)}</div>
            ${p.status === "pending" ? `<button type="button" class="btn btn-soft btn-sm section-gap" data-complete-pen="${p.id}">${Icons.get("check")} Отметить выполненным</button>` : ""}
          </div>`
          )
          .join("")
      : `<p class="muted-small">История наказаний пуста — так держать!</p>`;

    root.innerHTML = `
      <header class="page-header">
        <div>
          <h1 class="page-title">Профиль</h1>
          <p class="page-sub">${esc(user.name)}${user.age ? `, ${user.age} лет` : ""}</p>
        </div>
        <button type="button" class="icon-btn" id="edit-profile-btn" aria-label="Редактировать анкету">${Icons.get("edit")}</button>
      </header>

      <section class="card">
        <div class="profile-row">
          <div>
            <div class="muted-small">Привычка</div>
            <div style="font-weight:600;">${esc(user.habit_name || "Не указана")}</div>
          </div>
          <span class="muted-small">${esc(user.habit_duration || "")}</span>
        </div>
        <div class="profile-row">
          <div>
            <div class="muted-small">Наказание при срыве</div>
            <div style="font-weight:600;">${esc(modeObj.title)}</div>
          </div>
          <button type="button" class="btn btn-ghost btn-sm" style="width:auto;" id="edit-penalty-btn">Изменить</button>
        </div>
        <div class="profile-row">
          <div>
            <div class="muted-small">Ежедневное напоминание</div>
            <div style="font-weight:600;" class="mono">${user.reminder_enabled ? esc(user.reminder_time) : "Выключено"}</div>
          </div>
          <button type="button" class="btn btn-ghost btn-sm" style="width:auto;" id="toggle-rem-btn">${user.reminder_enabled ? "Выкл" : "Вкл"}</button>
        </div>
        <div class="profile-row">
          <div>
            <div style="font-weight:600;">Тема оформления</div>
          </div>
          <div class="segmented">
            ${["auto", "light", "dark"]
              .map(
                (t) => `<button type="button" class="seg-btn ${user.theme_pref === t ? "active" : ""}" data-theme-pref="${t}">${t === "auto" ? "Авто" : t === "light" ? "Свет" : "Тёмная"}</button>`
              )
              .join("")}
          </div>
        </div>
      </section>

      <section class="card section-gap">
        <h2 class="card-title" style="margin-bottom:8px;">История заданий после срывов</h2>
        ${penHistory}
      </section>

      <section class="card section-gap">
        <h2 class="card-title" style="margin-bottom:10px;">Данные</h2>
        <div style="display:flex;flex-direction:column;gap:8px;">
          <button type="button" class="btn btn-ghost" id="export-btn">${Icons.get("download")} Экспортировать JSON</button>
          <button type="button" class="btn btn-danger-soft" id="reset-progress-btn">${Icons.get("refresh")} Сбросить прогресс</button>
          <button type="button" class="btn btn-ghost" id="reset-full-btn">${Icons.get("trash")} Пройти анкету заново</button>
        </div>
      </section>
    `;

    root.querySelector("#edit-profile-btn").addEventListener("click", openEditProfileSheet);
    root.querySelector("#edit-penalty-btn").addEventListener("click", openEditPenaltySheet);
    root.querySelector("#toggle-rem-btn").addEventListener("click", async () => {
      try {
        state.boot = await api("/api/profile", {
          method: "PATCH",
          body: { reminder_enabled: !user.reminder_enabled },
        });
        renderProfile(root);
        showToast(state.boot.user.reminder_enabled ? "Напоминания включены" : "Напоминания выключены");
      } catch (err) {
        showToast(err.message);
      }
    });
    root.querySelectorAll("[data-theme-pref]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        haptic("select");
        const pref = btn.getAttribute("data-theme-pref");
        state.boot = await api("/api/profile", { method: "PATCH", body: { theme_pref: pref } });
        applyTheme(pref);
        renderProfile(root);
      });
    });
    root.querySelectorAll("[data-complete-pen]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const pid = btn.getAttribute("data-complete-pen");
        try {
          const res = await api(`/api/penalties/${pid}/complete`, { method: "POST", body: {} });
          state.boot.pending_penalties = res.pending_penalties;
          state.penaltiesData = null;
          renderProfile(root);
          showToast("Задание отмечено выполненным");
        } catch (err) {
          showToast(err.message);
        }
      });
    });
    root.querySelector("#export-btn").addEventListener("click", async () => {
      try {
        const data = await api("/api/export");
        const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = "unhabit-export.json";
        a.click();
        URL.revokeObjectURL(url);
        showToast("Файл выгружен");
      } catch (err) {
        showToast(err.message);
      }
    });
    root.querySelector("#reset-progress-btn").addEventListener("click", async () => {
      if (!confirm("Очистить все отметки календаря и задания? Анкета сохранится.")) return;
      state.boot = await api("/api/reset", { method: "POST", body: { full_reset: false } });
      state.calData = null;
      state.penaltiesData = null;
      render();
      showToast("Прогресс сброшен");
    });
    root.querySelector("#reset-full-btn").addEventListener("click", async () => {
      if (!confirm("Удалить историю и пройти анкету с нуля?")) return;
      state.boot = await api("/api/reset", { method: "POST", body: { full_reset: true } });
      state.obStep = 1;
      state.calData = null;
      state.penaltiesData = null;
      render();
    });
  }

  function openEditProfileSheet() {
    const u = state.boot.user;
    openSheet("Анкета и напоминания", `
      <div class="field">
        <label class="field-label" for="ep-name">Имя</label>
        <input id="ep-name" class="input" value="${esc(u.name)}" />
      </div>
      <div class="field">
        <label class="field-label" for="ep-age">Возраст</label>
        <input id="ep-age" class="input" type="number" min="12" max="100" value="${esc(u.age || "")}" />
      </div>
      <div class="field">
        <label class="field-label" for="ep-habit">Привычка</label>
        <input id="ep-habit" class="input" value="${esc(u.habit_name)}" />
      </div>
      <div class="field">
        <label class="field-label" for="ep-mot">Моя мотивация (для SOS)</label>
        <textarea id="ep-mot" class="textarea">${esc(u.motivation)}</textarea>
      </div>
      <div class="field">
        <label class="field-label" for="ep-time">Время напоминания</label>
        <input id="ep-time" class="input mono" type="time" value="${esc(u.reminder_time)}" />
      </div>
      <button type="button" id="ep-save" class="btn btn-primary">Сохранить</button>
    `, (body) => {
      body.querySelector("#ep-save").addEventListener("click", async () => {
        try {
          state.boot = await api("/api/profile", {
            method: "PATCH",
            body: {
              name: body.querySelector("#ep-name").value.trim(),
              age: body.querySelector("#ep-age").value ? Number(body.querySelector("#ep-age").value) : null,
              habit_name: body.querySelector("#ep-habit").value.trim(),
              motivation: body.querySelector("#ep-mot").value.trim(),
              reminder_time: body.querySelector("#ep-time").value || "21:00",
            },
          });
          closeSheet();
          render();
          showToast("Профиль обновлён");
        } catch (err) {
          showToast(err.message);
        }
      });
    });
  }

  function openEditPenaltySheet() {
    const u = state.boot.user;
    const draft = {
      mode: u.penalty_mode || "tasks",
      cats: [...(u.penalty_categories || ["sport", "order", "mindfulness"])],
      custom: u.custom_penalty || "",
    };
    const renderBody = (body) => {
      body.innerHTML = `
        <div class="field choice-list">
          ${state.boot.presets.penalty_modes
            .map(
              (m) => `<button type="button" class="choice-card ${draft.mode === m.key ? "selected" : ""}" data-pm="${m.key}">
                <div class="choice-card__title">${esc(m.title)}</div>
                <div class="choice-card__desc">${esc(m.desc)}</div>
              </button>`
            )
            .join("")}
        </div>
        ${draft.mode === "tasks" ? `
        <div class="field">
          <label class="field-label">Категории заданий</label>
          <div class="chip-grid">
            ${state.boot.presets.penalty_categories
              .map((c) => `<button type="button" class="chip ${draft.cats.includes(c.key) ? "selected" : ""}" data-pc="${c.key}">${esc(c.label)}</button>`)
              .join("")}
          </div>
        </div>` : ""}
        ${draft.mode === "custom" ? `
        <div class="field">
          <label class="field-label" for="epn-custom">Ваше обещание</label>
          <input id="epn-custom" class="input" value="${esc(draft.custom)}" placeholder="Например: 30 приседаний" />
        </div>` : ""}
        <button type="button" id="epn-save" class="btn btn-primary">Сохранить режим</button>
      `;
      body.querySelectorAll("[data-pm]").forEach((b) => {
        b.addEventListener("click", () => { draft.mode = b.getAttribute("data-pm"); renderBody(body); });
      });
      body.querySelectorAll("[data-pc]").forEach((b) => {
        b.addEventListener("click", () => {
          const k = b.getAttribute("data-pc");
          if (draft.cats.includes(k)) { if (draft.cats.length > 1) draft.cats = draft.cats.filter((x) => x !== k); }
          else draft.cats.push(k);
          renderBody(body);
        });
      });
      const inp = body.querySelector("#epn-custom");
      if (inp) inp.addEventListener("input", (e) => { draft.custom = e.target.value; });
      body.querySelector("#epn-save").addEventListener("click", async () => {
        try {
          state.boot = await api("/api/profile", {
            method: "PATCH",
            body: { penalty_mode: draft.mode, penalty_categories: draft.cats, custom_penalty: draft.custom },
          });
          closeSheet();
          render();
          showToast("Режим наказания обновлён");
        } catch (err) {
          showToast(err.message);
        }
      });
    };
    openSheet("Режим наказания", "", renderBody);
  }

  // --- Глобальные события ---
  function bindEvents() {
    document.querySelectorAll(".tab-item").forEach((btn) => {
      btn.addEventListener("click", () => {
        haptic("select");
        state.activeTab = btn.getAttribute("data-tab");
        render();
      });
    });

    document.getElementById("sheet-close").addEventListener("click", closeSheet);
    document.getElementById("sheet-backdrop").addEventListener("click", (e) => {
      if (e.target.id === "sheet-backdrop") closeSheet();
    });

    document.getElementById("sos-close").addEventListener("click", closeSos);
    document.getElementById("sos-toggle-btn").addEventListener("click", () => {
      if (sosRunning) {
        stopSosTimer();
        return;
      }
      haptic("medium");
      sosRunning = true;
      document.getElementById("sos-toggle-btn").textContent = "Пауза";
      updateBreathPhase();
      sosInterval = setInterval(() => {
        sosCycleTick += 1;
        if (sosSecondsLeft > 0) sosSecondsLeft -= 1;
        updateBreathPhase();
        renderSosTimer();
        if (sosSecondsLeft === 0) {
          stopSosTimer();
          document.getElementById("breath-phase").textContent = "Отлично";
          document.getElementById("breath-count").textContent = "Готово";
          showToast("3 минуты позади — волна тяги ослабевает!");
        }
      }, 1000);
    });
    document.getElementById("sos-reset-btn").addEventListener("click", () => {
      stopSosTimer();
      sosSecondsLeft = 180;
      sosCycleTick = 0;
      renderSosTimer();
      document.getElementById("breath-phase").textContent = "Готовы";
      document.getElementById("breath-count").textContent = "4–7–8";
    });
    document.querySelectorAll(".halt-chip").forEach((btn) => {
      btn.addEventListener("click", () => {
        haptic("select");
        btn.classList.toggle("active");
      });
    });

    document.getElementById("demo-seed-btn").addEventListener("click", async () => {
      try {
        haptic("medium");
        state.boot = await api("/api/demo/seed", { method: "POST" });
        state.calData = null;
        state.adviceData = null;
        state.penaltiesData = null;
        state.activeTab = "today";
        render();
        showToast("Демо-данные загружены");
      } catch (err) {
        showToast(err.message);
      }
    });
  }

  async function init() {
    hydrateStaticIcons();
    bindEvents();

    if (tg) {
      try {
        tg.ready();
        tg.expand();
        tg.onEvent("themeChanged", () => applyTheme());
        if (tg.BackButton) {
          tg.BackButton.onClick(() => {
            if (state.sosOpen) closeSos();
            else if (state.sheetOpen) closeSheet();
          });
        }
      } catch (_) {}
    }

    try {
      state.boot = await api("/api/bootstrap");
      const [y, m] = state.boot.today.split("-").map(Number);
      state.calYear = y;
      state.calMonth = m;
      render();
    } catch (err) {
      document.getElementById("app-root").innerHTML = `
        <div class="card empty-state" style="margin-top:40px;">
          <h2 class="card-title" style="margin-bottom:6px;">Не удалось загрузить данные</h2>
          <p class="muted-small">${esc(err.message)}</p>
        </div>`;
    }
  }

  document.addEventListener("DOMContentLoaded", init);
})();
