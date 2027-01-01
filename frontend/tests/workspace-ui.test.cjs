const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const dir = path.join(__dirname, "../../dizayn");
const html = fs.readFileSync(path.join(dir, "index.html"), "utf8");
const css = fs.readFileSync(path.join(dir, "css/workspace-ui.css"), "utf8");
const modalIds = ["security-modal", "help-modal", "support-modal", "preferences-modal", "privacy-modal",
  "history-delete-modal", "signup-verification", "account-identity", "authenticator-prompt",
  "cv-preview", "roadmap-workspace", "roadmap-library", "history-compare-modal", "history-edit-modal",
  "sessions-modal", "applications-modal", "mentor-library", "mentor-report"];

test("workspace dialogs keep labels and use the scoped responsive design", () => {
  assert.match(html, /href="css\/workspace-ui\.css\?v=heydar-1"/);
  for (const id of modalIds) {
    const tag = [...html.matchAll(/<dialog\b[^>]+>/g)].map(match => match[0])
      .find(tag => tag.includes('id="' + id + '"'));
    assert.ok(tag, id);
    assert.match(tag, /class="[^"]*workspace-modal/);
    assert.match(tag, /aria-labelledby="[^"]+"/);
  }
  assert.match(css, /max-height: calc\(100dvh - /);
  assert.match(css, /\[data-theme="dark"\]/);
  assert.match(css, /@media \(max-width: 540px\)/);
  assert.match(css, /prefers-reduced-motion/);
  assert.match(css, /\[hidden\]/);
  assert.doesNotMatch(html, /\(temporary(?: ui)?\)/i);
  for (const file of ["script.js", "i18n-data.js", "account-identity.js", "mentor-conversations.js", "applications.js"]) {
    assert.doesNotMatch(fs.readFileSync(path.join(dir, "js", file), "utf8"), /\(temporary(?: ui)?\)/i, file);
  }
});

test("final workspace copy is translated in English and Russian", () => {
  const window = {};
  vm.runInNewContext(fs.readFileSync(path.join(dir, "js/i18n-data.js"), "utf8"), {window});
  for (const label of ["Tarixçə filtrləri", "Məxfilik və məlumatlar", "Mentor söhbətləri",
    "CV analizlərinin müqayisəsi", "Aktiv sessiyalar", "Arxivlə", "Planı idarə et"]) {
    for (const lang of ["en", "ru"]) {
      assert.ok(window.KM_I18N[lang][label], lang + ": " + label);
      assert.doesNotMatch(window.KM_I18N[lang][label], /temporary/i);
    }
  }
});
