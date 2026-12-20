const MAX_MB = 5;
// Same wording as the server-mode note on the /dizayn/ page
const CV_PRIVACY_NOTE =
  "Analiz üçün PDF serverə göndərilir. PDF-in özü daimi saxlanmır, lakin ondan çıxarılan mətnin ilk 15 000 simvolu analiz üçün Gemini-yə ötürülə bilər. Analiz nəticəsi, fayl adı və CV-dən götürülən sitatlar tarixçədə (ən son 50 nəticə), fayl adı olmadan isə analiz keşində qala bilər. Kabinetdə analizi, ona bağlı planı və analiz keşini silə bilərsən; ətraflı məlumat FAQ-dadır.";

const state = { fields: [], history: [], latest: null, current: null, evaluating: false, user: null };
let routeToken = 0;
let sessionEpoch = 0;
let otpActive = false;

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g,
  (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtDate = (iso) => {
  const d = new Date(iso);
  return isNaN(d) ? "" : d.toLocaleString("az-AZ", { dateStyle: "medium", timeStyle: "short" });
};
const fieldName = (id) => (state.fields.find((f) => f.id === id) || {}).name || id;

/* API */

async function api(path, options = {}, timeoutMs = 60000) {
  const epoch = sessionEpoch;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);

  try {
    const res = await fetch(path, {
      ...options,
      signal: controller.signal,
      headers: options.headers || {},
    });

    if (!res.ok) {
      let msg = "Xəta baş verdi. Yenidən cəhd et.";

      try {
        const data = await res.json();
        if (typeof data.detail === "string") msg = data.detail;
        else if (Array.isArray(data.detail) && data.detail.length) msg = validationMessage(data.detail[0]);
      } catch { }

      if (res.status === 401 && epoch === sessionEpoch && !path.startsWith("/api/auth/")) {
        setSession(null);
        renderAuth();
      }
      throw Object.assign(new Error(msg), {
        status: res.status, retryAfter: Number(res.headers?.get("Retry-After")),
      });
    }

    return await res.json();
  } catch (e) {
    if (e.name === "AbortError") {
      throw new Error(
        "Cavab çox gec gəldi. Bir az sonra yenidən cəhd et."
      );
    }
    throw e;
  } finally {
    clearTimeout(timer);
  }
}

// FastAPI 422 returns a list of field errors; show the first one in Azerbaijani.
function validationMessage(err) {
  const field = Array.isArray(err.loc) ? err.loc[err.loc.length - 1] : "";
  const names = { email: "E-poçt", password: "Şifrə", first_name: "Ad", last_name: "Soyad", specialty_id: "İxtisas", company: "Şirkət", position: "Vəzifə", notes: "Qeyd", next_step: "Növbəti addım" };
  const name = names[field] || "Sahə";
  if (err.type === "string_too_short") return `${name} çox qısadır (minimum ${err.ctx?.min_length ?? ""} simvol).`;
  if (err.type === "string_too_long") return `${name} çox uzundur (maksimum ${err.ctx?.max_length ?? ""} simvol).`;
  if (field === "email") return "E-poçt ünvanı düzgün deyil.";
  if (field === "consent") return "Davam etmək üçün razılığını təsdiqlə.";
  if (field === "specialty_id") return "İxtisasını siyahıdan seç.";
  return `${name} düzgün doldurulmayıb.`;
}

async function loadFields() {
  if (!state.fields.length) state.fields = await api("/api/match/fields");
  return state.fields;
}

async function loadHistory() {
  const epoch = sessionEpoch;
  const entries = await api("/api/history?kind=evaluation");
  if (epoch !== sessionEpoch) return [];
  return state.history = entries;
}

async function loadLatest() {
  const epoch = sessionEpoch;
  const hist = await loadHistory();
  if (epoch !== sessionEpoch) return null;
  const last = hist[0];
  if (!last) {
    state.latest = null;
    return null;
  }
  if (!state.latest || state.latest._id !== last.id) {
    const d = await api("/api/history/" + last.id);
    if (epoch !== sessionEpoch) return null;
    state.latest = { ...d.result, _id: last.id, _at: last.created_at };
  }
  state.latest._at = last.created_at;
  return state.latest;
}

/* Visual helpers */
const ICON_PATHS = {
  dashboard: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
  cv: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/><path d="M9 13h6M9 17h6"/>',
  roadmap: '<circle cx="6" cy="19" r="3"/><path d="M9 19h8.5a3.5 3.5 0 0 0 0-7h-11a3.5 3.5 0 0 1 0-7H15"/><circle cx="18" cy="5" r="3"/>',
  jobs: '<rect x="2" y="7" width="20" height="14" rx="2"/><path d="M16 21V5a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v16"/>',
  applications: '<rect x="5" y="4" width="14" height="17" rx="2"/><path d="M9 4h6v3H9z"/><path d="M9 12h6M9 16h6"/>',
  profile: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
  mentor: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
};

const icon = (name, size = 18) =>
  `<svg viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" class="shrink-0">${ICON_PATHS[name] || ""}</svg>`;

const READY = {
  ready: ["Hazırdır", "bg-green-600"],
  almost_ready: ["Az qalıb", "bg-amber-500"],
  needs_work: ["İnkişaf lazımdır", "bg-red-600"],
};

const clampScore = (n) => Math.max(0, Math.min(100, Math.round(Number(n) || 0)));

function tone(score) {
  if (score >= 75) return { bar: "bg-green-500", text: "text-green-600", hex: "#22c55e" };
  if (score >= 50) return { bar: "bg-amber-500", text: "text-amber-600", hex: "#f59e0b" };
  return { bar: "bg-red-500", text: "text-red-600", hex: "#ef4444" };
}

function readyBadge(key) {
  const [label, cls] = READY[key] || READY.needs_work;
  return `<span class="text-white text-xs px-3 py-1 rounded-full ${cls}">${label}</span>`;
}

function progressBar(score) {
  const s = clampScore(score);
  return `<div class="h-2.5 bg-slate-200 rounded-full overflow-hidden">
    <div class="h-full ${tone(s).bar} rounded-full" style="width:${s}%"></div></div>`;
}

function scoreRing(score, size = 140) {
  const s = clampScore(score);
  const r = 54, c = 2 * Math.PI * r, off = c * (1 - s / 100);
  return `<div class="relative shrink-0" style="width:${size}px;height:${size}px">
    <svg viewBox="0 0 120 120" width="${size}" height="${size}" class="-rotate-90">
      <circle cx="60" cy="60" r="${r}" fill="none" stroke="#e2e8f0" stroke-width="10"/>
      <circle cx="60" cy="60" r="${r}" fill="none" stroke="${tone(s).hex}" stroke-width="10"
              stroke-linecap="round" stroke-dasharray="${c.toFixed(1)}" stroke-dashoffset="${off.toFixed(1)}"/>
    </svg>
    <div class="absolute inset-0 flex flex-col items-center justify-center">
      <span class="text-3xl font-bold ${tone(s).text}">${s}</span>
      <span class="text-xs text-slate-500">/ 100</span>
    </div>
  </div>`;
}

const CARD = "bg-white rounded-xl border border-slate-200 shadow-sm";

function fieldWarning(r) {
  const score = r?.match?.match_score;
  if (typeof score !== "number" || score >= 35) return "";
  return `<div role="status" class="rounded-lg border border-amber-300 bg-amber-50 p-4 text-sm text-amber-950">
    <strong>Bu CV seçilən ixtisasa uyğun görünmür.</strong>
    İxtisas tələblərinə uyğunluq ${clampScore(score)}/100-dür. CV-də bu ixtisasa aid təcrübə və bacarıqlar görünmürsə, başqa ixtisas seç və ya CV-ni hədəf vəzifəyə uyğunlaşdır.
  </div>`;
}

const pageHeader = (title, subtitle) => `
  <div class="mb-6">
    <h1 class="text-2xl font-bold">${esc(title)}</h1>
    <p class="text-sm text-slate-500 mt-1">${esc(subtitle)}</p>
  </div>`;

const loadingHtml = () => `<p class="text-sm text-slate-500">Yüklənir...</p>`;

function showError(msg) {
  $("view").innerHTML = `<div role="alert" class="${CARD} p-6 text-red-600 text-sm">${esc(msg)}</div>`;
}

let toastTimer = null;
function notify(msg, isError = false) {
  const el = $("toast");
  if (!el) return;
  el.textContent = msg;
  el.className = `fixed top-4 right-4 z-50 max-w-sm rounded-lg px-4 py-3 text-sm text-white shadow-lg ${isError ? "bg-red-600" : "bg-emerald-600"}`;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.className = "hidden"; }, 3500);
}

const MIN_PASSWORD = 8;
const INPUT_CLS = "mt-1 w-full border border-slate-300 rounded-lg p-2 text-sm bg-white";

// <option>s grouped like the site: groups in API order, names alphabetical, "Digər" last.
function specialtyOptions(fields, selected = "") {
  const groups = new Map();
  fields.forEach((f) => {
    if (!groups.has(f.group)) groups.set(f.group, []);
    groups.get(f.group).push(f);
  });
  return [...groups].map(([group, items]) => `<optgroup label="${esc(group)}">${[...items]
    .sort((a, b) => (a.name === "Digər") - (b.name === "Digər") || a.name.localeCompare(b.name, "az"))
    .map((f) => `<option value="${esc(f.id)}" ${f.id === selected ? "selected" : ""}>${esc(f.name)}</option>`).join("")}</optgroup>`).join("");
}

const fullName = (u) => [u.first_name, u.last_name].filter(Boolean).join(" ");

function renderAuth(signup = false, notice = "") {
  $("sidebar").classList.add("hidden");
  $("menu-btn").classList.add("hidden");
  $("main").classList.remove("lg:pl-64");
  const signupFields = signup ? `
      <div class="grid gap-4 sm:grid-cols-2">
        <label class="block text-sm">Ad<input name="first_name" autocomplete="given-name" required minlength="2" maxlength="60" class="${INPUT_CLS}"></label>
        <label class="block text-sm">Soyad<input name="last_name" autocomplete="family-name" required minlength="2" maxlength="60" class="${INPUT_CLS}"></label>
      </div>` : "";
  const signupTail = signup ? `
      <label class="block text-sm">Şifrə təkrarı<input name="password2" type="password" autocomplete="new-password" required minlength="${MIN_PASSWORD}" maxlength="128" class="${INPUT_CLS}"></label>
      <div class="text-sm">
        <label for="signup-specialty">İxtisas</label>
        <input id="signup-specialty-search" type="search" aria-label="İxtisas axtar" aria-controls="signup-specialty" placeholder="İxtisas axtar" class="${INPUT_CLS}">
        <select id="signup-specialty" name="specialty_id" required class="${INPUT_CLS}"><option value="">Yüklənir...</option></select>
      </div>
      <label class="flex items-start gap-2 text-sm"><input name="consent" type="checkbox" required class="mt-1 h-4 w-4 accent-indigo-600">
        <span>Məxfilik siyasəti və istifadə şərtləri ilə razıyam.</span></label>
      <p class="text-xs"><a href="/dizayn/legal.html#privacy" target="_blank" rel="noopener">Məxfilik siyasəti</a> · <a href="/dizayn/legal.html#terms" target="_blank" rel="noopener">İstifadə şərtləri</a></p>` : "";
  $("view").innerHTML = `<div class="max-w-md mx-auto mt-12 ${CARD} p-8">
    <h1 class="text-2xl font-bold mb-2">Karyera Mentoru</h1>
    <p class="text-sm text-slate-500 mb-6">${signup ? "Yeni hesab yarat" : "Hesabına daxil ol"}</p>
    <form id="auth-form" class="space-y-4">
      ${signupFields}
      <label class="block text-sm">E-poçt<input name="email" type="email" autocomplete="email" required maxlength="254" class="${INPUT_CLS}"></label>
      <label class="block text-sm">Şifrə<input name="password" type="password" autocomplete="${signup ? "new-password" : "current-password"}" required ${signup ? `minlength="${MIN_PASSWORD}"` : ""} maxlength="128" ${signup ? 'aria-describedby="password-hint"' : ""} class="${INPUT_CLS}"></label>
      ${signup ? `<p id="password-hint" class="text-xs text-slate-500 -mt-2">Ən azı ${MIN_PASSWORD} simvol.</p>` : ""}
      ${signupTail}
      <button type="submit" class="w-full bg-indigo-600 text-white p-2.5 rounded-lg disabled:opacity-50">${signup ? "Qeydiyyatdan keç" : "Daxil ol"}</button>
      <p id="auth-notice" role="status" class="text-sm text-emerald-600">${esc(notice)}</p>
      <p id="auth-error" role="alert" class="text-sm text-red-600"></p>
    </form>
    <button id="auth-switch" class="mt-4 text-sm text-indigo-600">${signup ? "Hesabın var? Daxil ol" : "Hesabın yoxdur? Qeydiyyatdan keç"}</button>
  </div>`;
  $("auth-switch").addEventListener("click", () => renderAuth(!signup));

  if (signup) {
    loadFields().then((fields) => {
      const select = $("auth-form") && $("auth-form").elements.specialty_id;
      if (select && typeof bindSpecialtySearch === "function") {
        bindSpecialtySearch($("signup-specialty-search"), select, fields, "");
      }
    }).catch((e) => { if ($("auth-error")) $("auth-error").textContent = e.message; });
  }

  $("auth-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const form = ev.currentTarget;
    const f = form.elements;
    const button = form.querySelector("button");
    if (signup && f.password.value !== f.password2.value) {
      $("auth-error").textContent = "Şifrələr eyni deyil.";
      return;
    }
    button.disabled = true;
    const switchButton = $("auth-switch");
    switchButton.disabled = true;
    try {
      const email = f.email.value;
      const body = signup
        ? { email, password: f.password.value, first_name: f.first_name.value, last_name: f.last_name.value,
            specialty_id: f.specialty_id.value, consent: f.consent.checked }
        : { email, password: f.password.value };
      const result = await api(`/api/auth/${signup ? "signup" : "login"}`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      });
      if (form.isConnected === false) {
        if (!signup && Number.isInteger(result.expires_in)) await api("/api/auth/otp/cancel", { method: "POST" });
        return;
      }
      if (signup) {
        renderAuth(false, "Hesab yaradıldı. İndi daxil ol.");
        $("auth-form").elements.email.value = email;
        $("auth-form").elements.password.focus();
        return;
      }
      f.password.value = "";
      if (Number.isInteger(result.expires_in)) renderOtp(result, email);
      else completeSignIn(result);
    } catch (e) {
      if (form.isConnected !== false) $("auth-error").textContent = e.message;
      button.disabled = false;
      switchButton.disabled = false;
    }
  });
}

function setSession(user) {
  sessionEpoch++;
  routeToken++;
  state.user = user;
  state.history = [];
  state.latest = state.current = null;
  state.evaluating = false;
  appItems = [];
  appFilter = "all";
  rmData = rmGenerating = null;
}

function completeSignIn(user) {
  otpActive = false;
  setSession(user);
  showApp();
  route();
}

function renderOtp(challenge, email) {
  otpActive = true;
  $("view").innerHTML = `<div class="max-w-md mx-auto mt-12 ${CARD} p-8">
    <h1 id="otp-title" class="text-2xl font-bold mb-2">E-poçt təsdiqi</h1>
    <p id="otp-hint" class="text-sm text-slate-500 mb-6">E-poçtuna göndərilən altı rəqəmli kodu daxil et. Kod 5 dəqiqə qüvvədədir.</p>
    <form id="otp-form" class="space-y-4" novalidate aria-labelledby="otp-title">
      <label class="block text-sm" for="otp-code">Giriş kodu
        <input id="otp-code" name="code" inputmode="numeric" autocomplete="one-time-code"
          maxlength="6" aria-describedby="otp-hint otp-error" required class="${INPUT_CLS}">
      </label>
      <p id="otp-error" data-otp-error role="alert" class="text-sm text-red-600"></p>
      <button type="submit" class="w-full bg-indigo-600 text-white p-2.5 rounded-lg disabled:opacity-50">Kodu təsdiqlə</button>
      <button type="button" data-otp-resend class="block text-sm text-indigo-600 disabled:opacity-50">Kodu yenidən göndər</button>
      <button type="button" data-otp-back class="block text-sm text-indigo-600">Şifrə ilə girişə qayıt</button>
      <p data-otp-notice role="status" class="text-sm text-emerald-600"></p>
    </form>
  </div>`;
  startEmailOtp($("otp-form"), {
    challenge,
    request: (path, body) => api(path, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    }),
    onVerified: completeSignIn,
    onCancel: () => {
      otpActive = false;
      renderAuth();
      $("auth-form").elements.email.value = email;
      $("auth-form").elements.password.focus();
    },
  });
}

function showApp() {
  $("sidebar").classList.remove("hidden");
  $("menu-btn").classList.remove("hidden");
  $("main").classList.add("lg:pl-64");
  $("account-email").textContent = fullName(state.user) || state.user.email;
}

function comingSoon(iconName, bullets) {
  return `<div class="bg-white rounded-xl border border-dashed border-slate-300 p-8 text-center">
    <div class="text-slate-300 mb-3 flex justify-center">${icon(iconName, 40)}</div>
    <p class="font-medium">Bu bölmə hazırlanır</p>
    <ul class="text-sm text-slate-500 mt-3 space-y-1">${bullets.map((b) => `<li>${esc(b)}</li>`).join("")}</ul>
  </div>`;
}

/* Score cards */
function criteriaList(items) {
  if (!items || !items.length) return "";
  const rows = items.map((c) => {
    const st = RM_STATUS[c.status] || RM_STATUS.missing;
    return `<li class="flex items-start gap-2 py-1.5">
      ${rmStatusIcon(c.status)}
      <div class="min-w-0">
        <div class="text-sm">${esc(c.label)}</div>
        ${c.evidence ? `<div class="text-xs text-slate-400 break-words">${esc(c.evidence)}</div>` : ""}
      </div>
      <span class="ml-auto text-[11px] px-2 py-0.5 rounded-full whitespace-nowrap ${st.cls}">${st.label}</span>
    </li>`;
  }).join("");
  return `<details class="mt-3">
    <summary class="text-sm text-indigo-600 cursor-pointer">Meyarlara bax (${items.length})</summary>
    <ul class="mt-2 divide-y divide-slate-100">${rows}</ul>
  </details>`;
}

function categoryCard(c) {
  const s = clampScore(c.score);
  const note = c.key === "ats"
    ? `<p class="text-[11px] text-slate-400 mt-2">Mətn əsaslı yoxlamadır: sütun, cədvəl və şəkil kimi vizual dizayn nəzərə alınmır.</p>`
    : "";
  const fixes = c.fixes && c.fixes.length
    ? `<div class="mt-3">
        <p class="text-xs uppercase tracking-wide text-slate-400 mb-1">Düzəliş təklifləri</p>
        <ul class="list-disc pl-5 text-sm text-slate-600 space-y-1">${c.fixes.slice(0, 3).map((f) => `<li>${esc(f)}</li>`).join("")}</ul>
      </div>`
    : "";
  return `<div class="${CARD} p-5">
    <div class="flex items-start justify-between gap-3">
      <h3 class="font-semibold text-sm">${esc(c.label)}</h3>
      <span class="text-xl font-bold ${tone(s).text}">${s}</span>
    </div>
    <div class="mt-3">${progressBar(s)}</div>
    <p class="text-sm text-slate-600 mt-3">${esc(c.reasoning)}</p>
    ${fixes}
    ${criteriaList(c.criteria)}
    ${note}
  </div>`;
}

function renderResult(r) {
  if (!r) {
    return `<div class="${CARD} p-8 text-center text-sm text-slate-500">
      Nəticə burada görünəcək. CV-ni yüklə və <strong>Analiz et</strong> düyməsini bas.</div>`;
  }
  const roadmapLink = r._id
    ? `<div class="text-right"><a href="#/roadmap/${encodeURIComponent(r._id)}" class="inline-block bg-indigo-600 hover:bg-indigo-700 text-white text-sm font-medium px-5 py-2.5 rounded-lg">Yol xəritəsini aç</a></div>`
    : "";
  return `<div class="space-y-6">
    <div class="${CARD} p-6 flex flex-col sm:flex-row gap-6 items-center">
      ${scoreRing(r.overall_score)}
      <div class="flex-1 space-y-2 w-full">
        <div class="flex flex-wrap items-center gap-2">
          <h2 class="text-lg font-semibold">${esc(r.field_name)}</h2>${readyBadge(r.readiness)}
        </div>
        <p class="text-xs text-slate-400">Bal ixtisasa uyğunluğa əsaslanır; CV keyfiyyəti onu tənzimləyir · ${esc(r.filename)}</p>
        <p class="text-sm text-slate-700">${esc(r.summary)}</p>
      </div>
    </div>
    ${fieldWarning(r)}
    <div class="grid gap-4 sm:grid-cols-2">${r.categories.map(categoryCard).join("")}</div>
    ${roadmapLink}
  </div>`;
}

/* Pages */
async function renderDashboard() {
  const t = routeToken;
  const header = pageHeader("İdarə paneli", "Karyera hazırlığının ümumi görünüşü");
  $("view").innerHTML = header + loadingHtml();

  let latest;
  try {
    [, latest] = await Promise.all([loadFields(), loadLatest()]);
  } catch (e) {
    if (t === routeToken) showError(e.message);
    return;
  }
  if (t !== routeToken) return;

  if (!latest) {
    $("view").innerHTML = header + `
      <div class="${CARD} p-10 text-center">
        <div class="text-slate-300 mb-3 flex justify-center">${icon("dashboard", 48)}</div>
        <h2 class="text-lg font-semibold">Hələ analiz yoxdur</h2>
        <p class="text-sm text-slate-500 mt-1 mb-5">İlk CV-ni yüklə və karyera hazırlıq balını gör.</p>
        <a href="#/cv" class="inline-block bg-indigo-600 hover:bg-indigo-700 text-white text-sm font-medium px-5 py-2.5 rounded-lg">CV-ni analiz et</a>
      </div>`;
    return;
  }

  const miniBar = (c) => {
    const s = clampScore(c.score);
    return `<div>
      <div class="flex justify-between text-sm mb-1">
        <span class="text-slate-600 pr-2">${esc(c.label)}</span><strong class="${tone(s).text}">${s}</strong>
      </div>${progressBar(s)}</div>`;
  };

  const recent = state.history;
  const recentHtml = recent.map((h) => `
    <li>
      <button data-open="${h.id}" class="w-full flex items-center justify-between gap-3 py-3 px-2 text-left hover:bg-slate-50 rounded-lg">
        <div class="min-w-0">
          <div class="text-sm font-medium truncate">${esc(fieldName(h.field_id))}</div>
          <div class="text-xs text-slate-400 truncate">${esc(h.filename)} · ${fmtDate(h.created_at)}</div>
        </div>
        <span class="font-bold ${tone(h.score ?? 0).text}">${h.score ?? "-"}</span>
      </button>
      <button data-delete-analysis="${h.id}" class="text-sm text-red-700 px-2 pb-2">Analizi sil</button>
    </li>`).join("");

  $("view").innerHTML = header + `
    <div class="grid gap-6 lg:grid-cols-3">
      <div class="lg:col-span-2 ${CARD} p-6">
        <p class="text-xs uppercase tracking-wide text-slate-400 mb-4">Karyera Hazırlıq Balı</p>
        <div class="flex flex-col sm:flex-row items-center gap-6">
          ${scoreRing(latest.overall_score)}
          <div class="flex-1 space-y-2 w-full">
            <div class="flex flex-wrap items-center gap-2">
              <h2 class="font-semibold">${esc(latest.field_name)}</h2>${readyBadge(latest.readiness)}
            </div>
            ${fieldWarning(latest)}
            <p class="text-sm text-slate-600">${esc(latest.summary)}</p>
            <p class="text-xs text-slate-400">${esc(latest.filename)} · ${fmtDate(latest._at)}</p>
            <button data-open="${latest._id}" class="text-sm text-indigo-600 hover:text-indigo-800 font-medium">Tam hesabata bax</button>
          </div>
        </div>
      </div>
      <div class="${CARD} p-6 space-y-4">
        <p class="text-xs uppercase tracking-wide text-slate-400">Kateqoriya balları</p>
        ${latest.categories.map(miniBar).join("")}
      </div>
    </div>
    <div class="mt-6 ${CARD} p-6">
      <div class="flex items-center justify-between mb-2">
        <h3 class="font-semibold">Son analizlər</h3>
        <a href="#/cv" class="text-sm text-indigo-600 hover:text-indigo-800 font-medium">Yeni analiz</a>
      </div>
      <ul class="divide-y divide-slate-100">${recentHtml}</ul>
    </div>`;
}

async function renderCV() {
  const t = routeToken;
  const header = pageHeader("CV Mərkəzi", "CV-ni yüklə və 4 kateqoriya üzrə izah olunan qiymətləndirmə al");
  $("view").innerHTML = header + loadingHtml();

  let fields;
  try {
    [fields] = await Promise.all([loadFields(), loadLatest().catch(() => null)]);
  } catch (e) {
    if (t === routeToken) showError(e.message);
    return;
  }
  if (t !== routeToken) return;

  const shown = state.current || state.latest;
  $("view").innerHTML = header + `
    <div class="${CARD} p-5 space-y-4">
      <div>
        <label class="block text-sm font-medium mb-1">CV (PDF, maksimum ${MAX_MB} MB)</label>
        <input id="cv-file" type="file" accept="application/pdf,.pdf" aria-describedby="cv-privacy" class="block w-full text-sm border border-slate-300 rounded-lg p-2 bg-white">
      </div>
      <div>
        <label for="cv-field" class="block text-sm font-medium mb-1">İxtisas</label>
        <input id="cv-specialty-search" type="search" aria-label="İxtisas axtar" aria-controls="cv-field" placeholder="İxtisas axtar" class="${INPUT_CLS} mb-1">
        <select id="cv-field" class="block w-full border border-slate-300 rounded-lg p-2 text-sm bg-white">
          ${specialtyOptions(fields, (shown && shown.field_id) || state.user.specialty_id)}
        </select>
      </div>
      <label class="flex gap-2 text-sm">
        <input id="cv-consent" type="checkbox" class="h-4 w-4 accent-indigo-600">
        <span>CV mətninin analiz üçün Gemini-yə göndərilməsinə razıyam.</span>
      </label>
      <button id="cv-run" ${state.evaluating ? "disabled" : ""} class="bg-indigo-600 hover:bg-indigo-700 disabled:opacity-50 text-white px-5 py-2.5 rounded-lg text-sm font-medium">Analiz et</button>
      <p id="cv-privacy" class="text-xs text-slate-500">${CV_PRIVACY_NOTE}</p>
      <p id="cv-status" class="text-sm" aria-live="polite">${state.evaluating ? "AI analiz edir..." : ""}</p>
    </div>
    <div id="cv-result" class="mt-6">${renderResult(shown)}</div>`;

  bindSpecialtySearch($("cv-specialty-search"), $("cv-field"), fields, (shown && shown.field_id) || state.user.specialty_id);
  $("cv-run").addEventListener("click", runEvaluate);
}

function setCvStatus(msg, isError = false) {
  const el = $("cv-status");
  if (!el) return;
  el.textContent = msg;
  el.className = "text-sm " + (isError ? "text-red-600" : "text-slate-600");
}

async function runEvaluate() {
  if (state.evaluating) return;
  const file = $("cv-file").files[0];
  if (!file) return setCvStatus("Əvvəlcə PDF faylı seç.", true);
  if (!file.name.toLowerCase().endsWith(".pdf")) return setCvStatus("Yalnız PDF faylı qəbul olunur.", true);
  if (file.size > MAX_MB * 1024 * 1024) return setCvStatus(`Fayl çox böyükdür (maksimum ${MAX_MB} MB).`, true);
  if (!$("cv-field").value) return setCvStatus("İxtisasını siyahıdan seç.", true);
  if (!$("cv-consent").checked) return setCvStatus("Analiz üçün CV məlumatlarının emalına razılıq ver.", true);

  const form = new FormData();
  const epoch = sessionEpoch;
  const token = routeToken;
  form.append("file", file);
  form.append("field_id", $("cv-field").value);
  form.append("consent", "true");

  state.evaluating = true;
  $("cv-run").disabled = true;
  const started = Date.now();
  setCvStatus("AI analiz edir...");
  const ticker = setInterval(() => {
    if (token === routeToken) setCvStatus(`AI analiz edir... ${Math.round((Date.now() - started) / 1000)} san`);
  }, 1000);

  try {
    const data = await api("/api/evaluate", { method: "POST", body: form }, 180000);
    if (epoch !== sessionEpoch) return;
    state.latest = { ...data, _id: data.evaluation_id };
    if (token !== routeToken) return;
    state.current = state.latest;
    setCvStatus("");
    const box = $("cv-result");
    if (box) {
      box.innerHTML = renderResult(state.current);
      box.scrollIntoView({ behavior: "smooth" });
    }
  } catch (e) {
    if (token === routeToken) setCvStatus(e.message, true);
  } finally {
    clearInterval(ticker);
    if (epoch === sessionEpoch) {
      state.evaluating = false;
      const btn = $("cv-run");
      if (btn) btn.disabled = false;
    }
  }
}

async function renderProfile() {
  const t = routeToken;
  const header = pageHeader("Profil", "Ad, soyad və ixtisas məlumatların");
  $("view").innerHTML = header + loadingHtml();
  let fields;
  try { fields = await loadFields(); }
  catch (e) { if (t === routeToken) showError(e.message); return; }
  if (t !== routeToken) return;
  const u = state.user;
  $("view").innerHTML = header + `
    <form id="profile-form" class="${CARD} p-5 grid gap-4 sm:grid-cols-2 max-w-2xl">
      <label class="block text-sm">Ad<input name="first_name" required minlength="2" maxlength="60" value="${esc(u.first_name)}" class="${INPUT_CLS}"></label>
      <label class="block text-sm">Soyad<input name="last_name" required minlength="2" maxlength="60" value="${esc(u.last_name)}" class="${INPUT_CLS}"></label>
      <div class="text-sm sm:col-span-2">
        <label for="profile-specialty">İxtisas</label>
        <input id="profile-specialty-search" type="search" aria-label="İxtisas axtar" aria-controls="profile-specialty" placeholder="İxtisas axtar" class="${INPUT_CLS}">
        <select id="profile-specialty" name="specialty_id" required class="${INPUT_CLS}"></select>
      </div>
      <p class="text-sm text-slate-500 sm:col-span-2">E-poçt: ${esc(u.email)}</p>
      <a class="text-indigo-700 underline text-sm sm:col-span-2" href="/dizayn/#kabinet">Ətraflı profil və CV-dən bacarıq təklifləri</a>
      <div class="sm:col-span-2 flex items-center gap-3">
        <button type="submit" class="bg-indigo-600 hover:bg-indigo-700 disabled:opacity-50 text-white px-5 py-2.5 rounded-lg text-sm font-medium">Yadda saxla</button>
        <p id="profile-error" role="alert" class="text-sm text-red-600"></p>
      </div>
    </form>`;
  bindSpecialtySearch($("profile-specialty-search"), $("profile-specialty"), fields, u.specialty_id);
  $("profile-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const f = ev.currentTarget.elements;
    const button = ev.currentTarget.querySelector("button");
    button.disabled = true;
    $("profile-error").textContent = "";
    try {
      const updated = await api("/api/auth/me", {
        method: "PATCH", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ first_name: f.first_name.value, last_name: f.last_name.value, specialty_id: f.specialty_id.value }),
      });
      if (t !== routeToken) return;
      state.user = updated;
      showApp();
      notify("Profil yeniləndi.");
    } catch (e) {
      if (t === routeToken) $("profile-error").textContent = e.message;
    } finally {
      button.disabled = false;
    }
  });
}

function renderPlaceholder(iconName, title, subtitle, bullets) {
  $("view").innerHTML = pageHeader(title, subtitle) + comingSoon(iconName, bullets);
}

/* Navigation */

// renderRoadmap and renderApplications are defined in roadmap.js and applications.js, which load before this file
const ROUTES = {
  dashboard: { label: "İdarə paneli", render: renderDashboard },
  cv: { label: "CV Mərkəzi", render: renderCV },
  roadmap: { label: "Yol Xəritəsi", render: renderRoadmap },
  jobs: {
    label: "Vakansiyalar", soon: true,
    render: () => renderPlaceholder("jobs", "Vakansiyalar", "Bazar uyğunluğu",
      ["Real vakansiyalarla CV uyğunluğu", "Sahə üzrə bazar tələbləri", "Uyğunluq balına görə sıralama"]),
  },
  applications: { label: "Müraciətlər", render: renderApplications },
  profile: { label: "Profil", render: renderProfile },
  mentor: {
    label: "AI Mentor",
    render: () => {
      $("view").innerHTML = pageHeader("AI Mentor", "CV nəticələrin və inkişaf planın əsasında karyera məsləhəti") +
        `<a href="/dizayn/#ai-mentor" class="inline-block rounded-lg bg-indigo-600 px-5 py-2.5 text-white">Mentor çatını aç</a>`;
    },
  },
};

// Hash format: #/<route>[/<param>], e.g. #/roadmap/42
const hashParts = () => location.hash.replace(/^#\/?/, "").split("/");

function currentRoute() {
  const key = hashParts()[0];
  return ROUTES[key] ? key : "dashboard";
}

const routeParam = () => decodeURIComponent(hashParts()[1] || "");

function renderNav() {
  const active = currentRoute();
  $("nav").innerHTML = Object.entries(ROUTES).map(([key, r]) => `
    <a href="#/${key}" class="flex items-center gap-3 px-3 py-2.5 rounded-lg text-sm transition ${key === active ? "bg-indigo-600 text-white" : "hover:bg-slate-800 hover:text-white"}">
      ${icon(key)}<span>${r.label}</span>
      ${r.soon ? '<span class="ml-auto text-[10px] uppercase tracking-wide bg-slate-700 text-slate-300 px-1.5 py-0.5 rounded">tezliklə</span>' : ""}
    </a>`).join("");
}

function openMenu() {
  $("sidebar").classList.remove("-translate-x-full");
  $("backdrop").classList.remove("hidden");
  $("menu-btn").setAttribute("aria-expanded", "true");
}

function closeMenu() {
  $("sidebar").classList.add("-translate-x-full");
  $("backdrop").classList.add("hidden");
  $("menu-btn").setAttribute("aria-expanded", "false");
}

async function route() {
  if (!state.user) {
    if (!otpActive) renderAuth();
    return;
  }
  routeToken++;
  renderNav();
  closeMenu();
  const t = routeToken;
  await ROUTES[currentRoute()].render();
  if (t !== routeToken) return;
  window.scrollTo(0, 0);
  // Move keyboard and screen-reader focus to the new page title.
  const h1 = $("view").querySelector("h1");
  if (h1 && h1.focus) {
    h1.tabIndex = -1;
    h1.focus({ preventScroll: true });
  }
}

/* Startup */
$("menu-btn").addEventListener("click", openMenu);
$("backdrop").addEventListener("click", closeMenu);
document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") closeMenu(); });
$("logout-btn").addEventListener("click", async () => {
  try { await api("/api/auth/logout", { method: "POST" }); }
  catch (error) {
    notify(error.message, true);
    return;
  }
  setSession(null);
  state.fields = [];
  renderAuth();
});
window.addEventListener("hashchange", route);

$("view").addEventListener("click", async (ev) => {
  const remove = ev.target.closest("[data-delete-analysis]");
  if (remove && !remove.disabled) {
    if (!window.confirm("Analiz və ona bağlı yol xəritəsi silinsin?")) return;
    const epoch = sessionEpoch;
    remove.disabled = true;
    try {
      const id = Number(remove.dataset.deleteAnalysis);
      await api("/api/history/" + id, { method: "DELETE" });
      if (epoch !== sessionEpoch) return;
      state.history = state.history.filter((entry) => entry.id !== id);
      if (state.latest?._id === id) state.latest = null;
      if (state.current?._id === id) state.current = null;
      await route();
    } catch (error) {
      if (epoch === sessionEpoch) notify(error.message, true);
    } finally {
      remove.disabled = false;
    }
    return;
  }
  const btn = ev.target.closest("[data-open]");
  if (!btn || btn.disabled) return;
  btn.disabled = true;
  const token = routeToken;
  btn.setAttribute("aria-busy", "true");
  try {
    const d = await api("/api/history/" + btn.dataset.open);
    if (token !== routeToken) return;
    state.current = { ...d.result, _id: d.id, _at: d.created_at };
    location.hash = "#/cv";
  } catch (e) {
    if (token === routeToken) notify(e.message, true);
  } finally {
    btn.disabled = false;
    btn.removeAttribute("aria-busy");
  }
});

async function boot() {
  try {
    setSession(await api("/api/auth/me"));
    showApp();
    route();
  } catch { renderAuth(); }
}
boot();
