/* =========================================================
   Dil seçimi: AZ / EN / RU
   Saytın mətnləri Azərbaycan dilində yazılır. Bu fayl səhifədəki
   mətnləri js/i18n-data.js lüğətinə görə seçilmiş dilə çevirir.
   Sonradan JS ilə əlavə olunan mətnlər (bildirişlər, nəticələr,
   çat) də avtomatik çevrilir.
   ========================================================= */
(function () {
  "use strict";

  var LANGS = ["az", "en", "ru"];
  var DICT = window.KM_I18N || { en: {}, ru: {} };
  var ATTRS = ["placeholder", "aria-label", "title", "alt", "label"];
  var SKIP = "script,style,noscript,code,pre,[data-no-i18n]";

  // Rəqəmli və dəyişkən mətnlər üçün qaydalar.
  // Hər qayda: [nümunə, ingiliscə, rusca]. Funksiya olanda m = tapılan hissələr,
  // p(x) = həmin hissəni də lüğətdən çevir (məs. bacarıq və ya ixtisas adı).
  var RULES = [
    [/^Gün (\d+)(–\d+)?$/, "Day $1$2", "День $1$2"],
    [/^(\d+) gün$/, "$1 days", "$1 дн."],
    [/^7 \/ 14 \/ 21 gün$/, "7 / 14 / 21 days", "7 / 14 / 21 дн."],
    [/^(\d+) \/ (\d+) tapşırıq · (\d+)%$/, "$1 / $2 tasks · $3%", "$1 / $2 заданий · $3%"],
    [/^Nümunə uyğunluq (\d+) faiz$/, "Sample match $1 percent", "Пример совпадения: $1%"],
    [/^(.+) kimi endir$/, "Download as $1", "Скачать как $1"],
    [/^Kart endirildi \((\w+)\)\.$/, "Card downloaded ($1).", "Карточка скачана ($1)."],
    [/^Yenidən göndər \((\d+) san\.\)$/, "Resend ($1 s)", "Отправить снова ($1 с)"],
    [/^Kodu yenidən göndər \((\d+) s\)$/, "Resend code ($1 s)", "Отправить код повторно ($1 с)"],
    [/^(.+) \((\d+) san\)$/, function (m, p) { return p(m[1]) + " (" + m[2] + " s)"; },
      function (m, p) { return p(m[1]) + " (" + m[2] + " с)"; }],
    [/^\(min\. (\d+) simvol\)$/, "(min. $1 characters)", "(мин. $1 символов)"],
    [/^Fayl çox böyükdür \(maksimum (\d+) MB\)\.$/, "The file is too large (maximum $1 MB).", "Файл слишком большой (максимум $1 МБ)."],
    [/^CV maksimum (\d+) səhifə ola bilər\.$/, "Your CV can be up to $1 pages long.", "Резюме может содержать не более $1 страниц."],
    [/^Maksimum müraciət sayına çatdın \((\d+)\)\. Köhnələrini sil\.$/, "You have reached the application limit ($1). Delete older applications.", "Достигнут лимит откликов ($1). Удалите старые отклики."],
    [/^Növbəti addım: (.+)$/, "Next step: $1", "Следующий шаг: $1"],
    [/^(.+) müraciəti silinsin\?$/, "Delete the application for $1?", "Удалить отклик на вакансию «$1»?"],
    [/^(.+) müraciətini sil$/, "Delete the application for $1", "Удалить отклик на вакансию «$1»"],
    [/^(.+) üçün status$/, "Status for $1", "Статус отклика на вакансию «$1»"],
    [/^(.+): analizi sil$/, "Delete analysis: $1", "Удалить анализ: $1"],
    [/^(.+): seç$/, "Select: $1", "Выбрать: $1"],
    [/^Həftə (\d+)(?: · (.+))?$/, function (m, p) { return "Week " + m[1] + (m[2] ? " · " + p(m[2]) : ""); },
      function (m, p) { return "Неделя " + m[1] + (m[2] ? " · " + p(m[2]) : ""); }],
    [/^Gün (\d+) · (.+)$/, function (m, p) { return "Day " + m[1] + " · " + p(m[2]); },
      function (m, p) { return "День " + m[1] + " · " + p(m[2]); }],
    [/^(.+) çox qısadır \(minimum (\d*) simvol\)\.$/,
      function (m, p) { return p(m[1]) + " is too short (minimum " + m[2] + " characters)."; },
      function (m, p) { return p(m[1]) + ": слишком коротко (минимум " + m[2] + " символов)."; }],
    [/^(.+) çox uzundur \(maksimum (\d*) simvol\)\.$/,
      function (m, p) { return p(m[1]) + " is too long (maximum " + m[2] + " characters)."; },
      function (m, p) { return p(m[1]) + ": слишком длинно (максимум " + m[2] + " символов)."; }],
    [/^(.+) boş ola bilməz\.$/,
      function (m, p) { return p(m[1]) + " can't be empty."; },
      function (m, p) { return p(m[1]) + ": поле не может быть пустым."; }],
    [/^(.+) düzgün doldurulmayıb\.$/,
      function (m, p) { return p(m[1]) + " isn't filled in correctly."; },
      function (m, p) { return p(m[1]) + ": заполнено неверно."; }],
    [/^(.+) \(qismən\)$/,
      function (m, p) { return p(m[1]) + " (partial)"; },
      function (m, p) { return p(m[1]) + " (частично)"; }],
    [/^Fayl çox böyükdür \((.+)\)\. Maksimum 5 MB\.$/, "The file is too large ($1). Maximum 5 MB.", "Файл слишком большой ($1). Максимум 5 МБ."],
    [/^Sahəyə uyğunluq: (\d+)%\. (\d+) bacarıq tam təsdiqləndi\.$/, "Field fit: $1%. $2 skills fully confirmed.", "Соответствие сфере: $1%. Полностью подтверждено навыков: $2."],
    [/^Sahənin (\d+) əsas bacarığından (\d+)-i CV-ində var \((\d+)%\)\.$/, "Your CV has $2 of the field's $1 key skills ($3%).", "В резюме есть $2 из $1 ключевых навыков сферы ($3%)."],
    [/^(.+): əsasları öyrən — pulsuz video kurs və ya məqalə \(1–2 saat\)$/,
      function (m, p) { return p(m[1]) + ": learn the basics — a free video course or article (1–2 hours)"; },
      function (m, p) { return p(m[1]) + ": изучите основы — бесплатный видеокурс или статья (1–2 часа)"; }],
    [/^(.+): kiçik praktik tapşırıq et və nəticəni yadda saxla$/,
      function (m, p) { return p(m[1]) + ": do a small practical task and save the result"; },
      function (m, p) { return p(m[1]) + ": выполните небольшое практическое задание и сохраните результат"; }],
    [/^(.+): mini layihə hazırla və portfolioya əlavə et$/,
      function (m, p) { return p(m[1]) + ": prepare a mini project and add it to your portfolio"; },
      function (m, p) { return p(m[1]) + ": подготовьте мини-проект и добавьте в портфолио"; }],
    [/^“(.+)” bacarığını CV-yə və LinkedIn profilinə əlavə et$/,
      function (m, p) { return "Add the “" + p(m[1]) + "” skill to your CV and LinkedIn profile"; },
      function (m, p) { return "Добавьте навык «" + p(m[1]) + "» в резюме и профиль LinkedIn"; }],
    [/^(.+) · (\d+) gün$/,
      function (m, p) { return p(m[1]) + " · " + m[2] + " days"; },
      function (m, p) { return p(m[1]) + " · " + m[2] + " дн."; }],
    [/^Nəticə: (.+)$/, "Result: $1", "Результат: $1"],
    [/^(.+) Nəticə: (.+)$/, "$1 Result: $2", "$1 Результат: $2"],
    [/^(.+) — təcrübə proqramı$/,
      function (m, p) { return p(m[1]) + " — internship program"; },
      function (m, p) { return p(m[1]) + " — программа стажировки"; }],
    [/^(.+) köməkçisi$/,
      function (m, p) { return p(m[1]) + " assistant"; },
      function (m, p) { return "Помощник: " + p(m[1]); }],
    [/^Xoş gəldin, (.+)!$/, "Welcome, $1!", "Добро пожаловать, $1!"],
    [/^Şifrə ən azı (\d+) simvol olmalıdır\.$/, "Password must be at least $1 characters.", "Пароль должен содержать не менее $1 символов."],
    [/^Salam, (.+)! Burada bütün CV analizlərin və irəliləyişin var\.$/, "Hi, $1! Here are all your CV analyses and progress.", "Привет, $1! Здесь все ваши анализы резюме и прогресс."],
    [/^əvvəlki analizə görə · (.+)$/, "vs. previous analysis · $1", "по сравнению с прошлым анализом · $1"],
    [/^İlk analiz · (.+)$/, "First analysis · $1", "Первый анализ · $1"],
    [/^Son analizlər · (\d+) fərqli ixtisas$/, "Latest analyses · $1 different specialties", "Последние анализы · специальностей: $1"],
    [/^(\d+) fərqli ixtisas üzrə$/, "across $1 specialties", "по специальностям: $1"],
    [/^(\d+) günlük plan · (\d+) \/ (\d+) tapşırıq$/, "$1-day plan · $2 / $3 tasks", "План на $1 дн. · $2 / $3 заданий"],
    [/^(.+) tarixli analizin nəticəsinə bax$/, "View the analysis result from $1", "Открыть результат анализа от $1"]
  ];

  // Lüğətdə {ad} kimi yer tutanı olan açarlardan qayda düzəlt
  function escapeRe(s) { return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"); }
  Object.keys(DICT.en || {}).forEach(function (key) {
    if (key.indexOf("{ad}") === -1) return;
    var re = new RegExp("^" + escapeRe(key).replace("\\{ad\\}", "(.*?)") + "$");
    RULES.push([re, DICT.en[key].replace("{ad}", "$1"), (DICT.ru[key] || key).replace("{ad}", "$1")]);
  });

  var lang = "az";
  try {
    var saved = localStorage.getItem("dil");
    if (LANGS.indexOf(saved) !== -1) lang = saved;
  } catch (e) {}

  var textOrig = new WeakMap(); // mətn düyünü → Azərbaycan dilindəki əsli
  var textLast = new WeakMap(); // mətn düyünü → bizim yazdığımız tərcümə
  var attrOrig = new WeakMap(); // element → { atribut: əsli }

  function norm(s) { return s.replace(/\s+/g, " ").trim(); }

  function translate(src) {
    if (lang === "az" || !src) return src;
    var key = norm(src);
    if (!key) return src;
    var table = DICT[lang] || {};
    var out = table[key];
    if (out === undefined) {
      var col = lang === "en" ? 1 : 2;
      var part = function (x) { var v = table[norm(x)]; return v === undefined ? x : v; };
      for (var i = 0; i < RULES.length; i++) {
        var m = key.match(RULES[i][0]);
        if (!m) continue;
        var r = RULES[i][col];
        out = typeof r === "function" ? r(m, part) : key.replace(RULES[i][0], r);
        break;
      }
    }
    if (out === undefined) return src;
    // Əvvəldəki və sondakı boşluqları saxla
    var lead = src.match(/^\s*/)[0], trail = src.match(/\s*$/)[0];
    return lead + out + trail;
  }

  function skipped(el) {
    return !el || el.closest(SKIP);
  }

  function doText(node) {
    if (skipped(node.parentElement) || node.parentElement.closest("textarea")) return;
    var current = node.nodeValue;
    // Tətbiq mətni dəyişibsə, yeni əsli yadda saxla
    if (!textOrig.has(node) || textLast.get(node) !== current) textOrig.set(node, current);
    var next = translate(textOrig.get(node));
    textLast.set(node, next);
    if (next !== current) node.nodeValue = next;
  }

  function doAttrs(el) {
    if (skipped(el)) return;
    var store = attrOrig.get(el);
    if (!store) { store = { orig: {}, last: {} }; attrOrig.set(el, store); }
    ATTRS.forEach(function (a) {
      if (!el.hasAttribute(a)) return;
      var current = el.getAttribute(a);
      if (!(a in store.orig) || store.last[a] !== current) store.orig[a] = current;
      var next = translate(store.orig[a]);
      store.last[a] = next;
      if (next !== current) el.setAttribute(a, next);
    });
  }

  function walk(root) {
    if (root.nodeType === 3) { doText(root); return; }
    if (root.nodeType !== 1 || skipped(root)) return;
    doAttrs(root);
    var tw = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
    var n;
    while ((n = tw.nextNode())) {
      if (n.nodeType === 3) doText(n);
      else doAttrs(n);
    }
  }

  var headOrig = null;
  function doHead() {
    var meta = document.querySelector('meta[name="description"]');
    if (!headOrig) headOrig = { title: document.title, desc: meta ? meta.content : "" };
    document.title = translate(headOrig.title);
    if (meta) meta.content = translate(headOrig.desc);
    document.documentElement.lang = lang;
  }

  function applyAll() {
    paused = true;
    doHead();
    walk(document.body);
    observer.takeRecords();
    paused = false;
    updateSwitch();
    document.documentElement.classList.remove("i18n-pending");
  }

  // Sonradan əlavə olunan və dəyişən mətnlər
  var paused = false;
  var observer = new MutationObserver(function (records) {
    if (paused) return;
    paused = true;
    records.forEach(function (r) {
      if (r.type === "characterData") doText(r.target);
      else if (r.type === "attributes") doAttrs(r.target);
      else r.addedNodes.forEach(walk);
    });
    observer.takeRecords();
    paused = false;
  });

  function updateSwitch() {
    document.querySelectorAll("[data-lang]").forEach(function (b) {
      b.setAttribute("aria-pressed", String(b.dataset.lang === lang));
    });
  }

  function setLang(next) {
    if (LANGS.indexOf(next) === -1 || next === lang) return;
    lang = next;
    try { localStorage.setItem("dil", lang); } catch (e) {}
    applyAll();
    document.dispatchEvent(new CustomEvent("km:lang", { detail: lang }));
  }

  // Digər skriptlər üçün: kətan (canvas) və birləşdirilmiş mətnlər
  window.kmT = function (s) { return translate(s); };
  window.kmLang = function () { return lang; };

  document.addEventListener("click", function (e) {
    var b = e.target.closest("[data-lang]");
    if (b) setLang(b.dataset.lang);
  });

  function start() {
    applyAll();
    observer.observe(document.body, {
      childList: true, subtree: true, characterData: true,
      attributes: true, attributeFilter: ATTRS
    });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
