(() => {
  const byId = id => document.getElementById(id);
  const root = document.documentElement;
  const prefsForm = byId("preferences-form");
  const supportForm = byId("support-form");
  const onboarding = byId("usability-onboarding");
  let ownerId = null, expires = null, lastCheck = 0, profileDirty = false, seen = false;

  function open(id) {
    const modal = byId(id);
    if (!document.querySelector("dialog[open]")) modal.showModal();
  }

  document.querySelectorAll("[data-usability-close], [data-usability-link]").forEach(control =>
    control.addEventListener("click", () => control.closest("dialog").close()));
  byId("help-open").onclick = () => open("help-modal");
  byId("support-open").onclick = () => {
    byId("support-status").textContent = "";
    open("support-modal");
  };
  byId("retry-history").onclick = refreshApiCabinet;
  document.querySelectorAll("[data-settings-target]").forEach(button => button.addEventListener("click", () => {
    byId("preferences-modal").close();
    byId(button.dataset.settingsTarget).click();
  }));

  function syncSupportEmail() {
    const contact = supportForm.elements.kind.value === "support";
    supportForm.elements.email.required = contact;
  }
  supportForm.elements.kind.addEventListener("change", syncSupportEmail);
  supportForm.addEventListener("submit", async event => {
    event.preventDefault();
    const button = supportForm.querySelector("button[type=submit]");
    if (button.disabled) return;
    button.disabled = true;
    const status = byId("support-status");
    status.textContent = "Yüklənir…";
    const data = Object.fromEntries(new FormData(supportForm));
    try {
      await sendJson("/api/support", {...data, email: data.email.trim() || null});
      supportForm.reset();
      syncSupportEmail();
      status.textContent = "Mesaj qeydə alındı.";
    } catch (error) {
      status.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });

  function accessibility(values) {
    root.toggleAttribute("data-large-text", values.large_text);
    root.toggleAttribute("data-reduce-motion", values.reduce_motion);
    reduceMotion = systemReducedMotion.matches || values.reduce_motion;
    root.classList.toggle("motion", !reduceMotion);
    document.dispatchEvent(new CustomEvent("km:motion"));
  }

  systemReducedMotion.addEventListener("change", () => accessibility(currentValues()));

  function apply(values) {
    if (values.theme === "system") {
      try { localStorage.removeItem("tema"); } catch {}
      setTheme(systemDark.matches ? "dark" : "light");
    } else {
      writeStorage("tema", values.theme);
      setTheme(values.theme);
    }
    document.querySelector(`[data-lang="${values.language}"]`)?.click();
    accessibility(values);
    seen = values.onboarding_seen;
  }

  function currentValues() {
    return {
      theme: readStorage("tema") || "system", language: window.kmLang(),
      large_text: root.hasAttribute("data-large-text"), reduce_motion: root.hasAttribute("data-reduce-motion"),
      onboarding_seen: seen,
    };
  }

  function updateClock() {
    const remaining = expires ? expires - Date.now() : null;
    byId("session-notice").hidden = remaining === null || remaining <= 0 || remaining > 120000;
    if (remaining === null || remaining > 0 || !getCurrentUser()) return;
    const cabinetOpen = location.hash === "#kabinet";
    expires = null;
    clearAccountState();
    renderUser();
    sessionExpired(cabinetOpen);
  }

  async function loadAccountSettings(user, applySaved) {
    const epoch = accountEpoch;
    lastCheck = Date.now();
    try {
      const result = await api("/api/account/preferences", {}, 10000);
      if (getCurrentUser()?.id !== user.id || accountEpoch !== epoch) return;
      if (applySaved && result.preferences) apply(result.preferences);
      expires = Date.parse(result.expires_at);
      if (applySaved) onboarding.hidden = seen || readStorage("km-onboarding-" + user.id) === "done";
      updateClock();
    } catch (error) {
      if (error.status !== 401 && applySaved && epoch === accountEpoch) {
        byId("preferences-status").textContent = error.message;
      }
    }
  }

  function accountChanged(user) {
    const next = user?.id ?? null;
    if (next === ownerId) return;
    if (ownerId !== null) accessibility({large_text: false, reduce_motion: false});
    ownerId = next;
    expires = null;
    seen = profileDirty = false;
    onboarding.hidden = true;
    byId("session-notice").hidden = true;
    if (user) loadAccountSettings(user, true);
    else byId("preferences-modal").close();
  }

  function sessionExpired(cabinetOpen) {
    if (!authModal.open) {
      const modal = document.querySelector("dialog[open]");
      if (modal) modal.close();
      if (cabinetOpen) location.hash = "";
      openAuth("tab-login");
    }
    if (cabinetOpen) pendingCabinet = true;
    byId("login-notice").textContent = "Sessiya bitib. Yenidən daxil ol.";
  }

  byId("preferences-open").onclick = () => {
    byId("preferences-status").textContent = "";
    const values = currentValues();
    for (const key of ["theme", "language"]) prefsForm.elements[key].value = values[key];
    for (const key of ["large_text", "reduce_motion"]) prefsForm.elements[key].checked = values[key];
    open("preferences-modal");
  };
  prefsForm.addEventListener("submit", async event => {
    event.preventDefault();
    if (!getCurrentUser()) return;
    const button = prefsForm.querySelector("button[type=submit]");
    if (button.disabled) return;
    const epoch = accountEpoch;
    button.disabled = true;
    const values = currentValues();
    for (const key of ["theme", "language"]) values[key] = prefsForm.elements[key].value;
    for (const key of ["large_text", "reduce_motion"]) values[key] = prefsForm.elements[key].checked;
    try {
      const saved = await sendJson("/api/account/preferences", values, "PUT");
      if (epoch !== accountEpoch) return;
      apply(saved);
      byId("preferences-status").textContent = "Ayarlar yadda saxlanıldı.";
    } catch (error) {
      if (epoch === accountEpoch) byId("preferences-status").textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });
  byId("onboarding-dismiss").onclick = () => {
    const user = getCurrentUser();
    if (!user) return;
    seen = true;
    onboarding.hidden = true;
    writeStorage("km-onboarding-" + user.id, "done");
  };

  function updateOffline() {
    byId("offline-notice").hidden = navigator.onLine;
  }
  window.addEventListener("online", updateOffline);
  window.addEventListener("offline", updateOffline);
  document.addEventListener("visibilitychange", () => {
    const user = getCurrentUser();
    if (!document.hidden && user && Date.now() - lastCheck > 30000) loadAccountSettings(user, false);
  });
  setInterval(updateClock, 1000);
  updateOffline();

  byId("profile-form").addEventListener("input", () => { profileDirty = true; });
  byId("profile-form").addEventListener("change", () => { profileDirty = true; });
  window.addEventListener("beforeunload", event => {
    if (!profileDirty) return;
    event.preventDefault();
    event.returnValue = "";
  });
  document.addEventListener("click", event => {
    if (!profileDirty || location.hash !== "#kabinet") return;
    const link = event.target.closest('a[href^="#"]');
    if (link && link.getAttribute("href") !== "#kabinet" && !confirmUi("Profil dəyişiklikləri yadda saxlanılmayıb. Səhifədən çıxılsın?")) {
      event.preventDefault();
      event.stopImmediatePropagation();
    }
  }, true);
  document.addEventListener("keydown", event => {
    if (!event.altKey || !event.shiftKey || event.ctrlKey || event.metaKey || event.repeat) return;
    if (event.target.closest?.("input,textarea,select,[contenteditable]") || document.querySelector("dialog[open]")) return;
    if (event.code === "KeyH") { event.preventDefault(); open("help-modal"); }
    if (event.code === "KeyC") {
      if (profileDirty && !confirmUi("Profil dəyişiklikləri yadda saxlanılmayıb. Səhifədən çıxılsın?")) return;
      event.preventDefault();
      location.hash = "#cv-yoxla";
    }
  });
  let collapsedResult;
  byId("result-print").onclick = () => {
    collapsedResult = document.querySelector("#result .km-details:not([open])");
    if (collapsedResult) collapsedResult.open = true;
    root.classList.add("print-analysis");
    window.print();
  };
  window.addEventListener("afterprint", () => {
    root.classList.remove("print-analysis");
    if (collapsedResult) collapsedResult.open = false;
    collapsedResult = null;
  });
  window.kmUsability = {accountChanged, sessionExpired, profileSaved() { profileDirty = false; }};
  accountChanged(getCurrentUser());
})();
