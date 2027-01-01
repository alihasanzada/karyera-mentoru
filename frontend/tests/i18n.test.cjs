const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");

const dir = path.join(__dirname, "../../dizayn");
const scripts = ["i18n-data.js", "i18n.js"].map(file => fs.readFileSync(path.join(dir, "js", file), "utf8"));

function translator(savedLanguage) {
  const attrs = (initial) => ({
    nodeType: 1, closest: () => null,
    hasAttribute: key => Object.hasOwn(initial, key),
    getAttribute: key => initial[key],
    setAttribute: (key, value) => { initial[key] = value; },
  });
  const group = attrs({ label: "Mühəndislik və sənaye" });
  const textarea = attrs({ placeholder: "Adını yaz." });
  const listeners = {};
  const window = {};
  const document = {
    readyState: "loading", body: attrs({}), title: "Məxfilik və istifadə şərtləri | Karyera Mentoru",
    documentElement: { classList: { remove() {} } },
    addEventListener: (name, fn) => { listeners[name] = fn; },
    dispatchEvent() {},
    querySelector: () => null, querySelectorAll: () => [],
    createTreeWalker() {
      const elements = [group, textarea];
      return { nextNode: () => elements.shift() };
    },
  };
  const context = vm.createContext({
    window, document, localStorage: { getItem: () => savedLanguage, setItem() {} },
    MutationObserver: class { takeRecords() {} observe() {} },
    NodeFilter: { SHOW_TEXT: 4, SHOW_ELEMENT: 1 },
    CustomEvent: class {},
  });
  scripts.forEach(script => vm.runInContext(script, context));
  listeners.DOMContentLoaded();
  const switchTo = next => listeners.click({ target: { closest: () => ({ dataset: { lang: next } }) } });
  return { window, document, group, textarea, switchTo };
}

test("language switches restore the source labels and also translate group and textarea attributes", () => {
  const { document, group, textarea, switchTo } = translator("en");
  assert.equal(group.getAttribute("label"), "Engineering and industry");
  assert.notEqual(textarea.getAttribute("placeholder"), "Adını yaz.");
  assert.equal(document.title, "Privacy and terms of use | Karyera Mentoru");
  switchTo("ru");
  assert.equal(group.getAttribute("label"), "Инженерия и промышленность");
  assert.equal(document.documentElement.lang, "ru");
  switchTo("az");
  assert.equal(group.getAttribute("label"), "Mühəndislik və sənaye");
  assert.equal(textarea.getAttribute("placeholder"), "Adını yaz.");
});

test("recovery countdowns, errors, and application confirmations use the selected language", () => {
  const { window, switchTo } = translator("en");
  assert.equal(window.kmT("Kodu yenidən göndər (23 s)"), "Resend code (23 s)");
  assert.equal(window.kmT("Demo Engineer müraciəti silinsin?"), "Delete the application for Demo Engineer?");
  assert.equal(window.kmT("E-poçt və ya parol yanlışdır."), "Incorrect email address or password.");
  switchTo("ru");
  assert.equal(window.kmT("Kodu yenidən göndər (23 s)"), "Отправить код повторно (23 с)");
  assert.equal(window.kmT("Fayl çox böyükdür (maksimum 5 MB)."), "Файл слишком большой (максимум 5 МБ).");
});
