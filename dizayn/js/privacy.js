(() => {
  const byId = id => document.getElementById(id);
  const modal = byId("privacy-modal");
  const settings = byId("privacy-settings");
  const removal = byId("privacy-delete");
  const status = byId("privacy-status");
  const save = settings.querySelector("button[type=submit]");
  const erase = removal.querySelector("button[type=submit]");
  let view = 0, pending = false, previousRetention = "";

  function displaySettings(data) {
    settings.elements.allow_cv_processing.checked = data.allow_cv_processing;
    settings.elements.mask_contacts.checked = data.mask_contacts;
    previousRetention = String(data.retention_days ?? "");
    settings.elements.retention_days.value = previousRetention;
  }

  async function run(action, success, allowSaveAfterError = true) {
    const epoch = accountEpoch, thisView = view;
    const active = () => epoch === accountEpoch && thisView === view && modal.open;
    pending = save.disabled = erase.disabled = true;
    status.textContent = "Yüklənir…";
    try {
      const data = await action();
      if (active()) {
        status.textContent = "";
        success(data);
      }
    } catch (error) {
      if (active()) status.textContent = error.message;
      return false;
    } finally {
      if (active()) {
        pending = erase.disabled = false;
        save.disabled = !allowSaveAfterError;
      }
    }
    return active();
  }

  byId("privacy-open").onclick = async () => {
    if (!getCurrentUser() || modal.open) return;
    view++;
    settings.reset();
    removal.reset();
    settings.hidden = true;
    removal.hidden = true;
    modal.showModal();
    const loaded = await run(() => api("/api/account/privacy"), displaySettings, false);
    if (loaded) {
      settings.hidden = removal.hidden = false;
      save.disabled = false;
    }
  };
  byId("privacy-close").onclick = () => { if (!pending) modal.close(); };
  modal.addEventListener("cancel", event => { if (pending) event.preventDefault(); });
  modal.addEventListener("close", () => {
    if (modal.open) return;
    view++;
    pending = false;
    removal.reset();
  });

  settings.addEventListener("submit", event => {
    event.preventDefault();
    if (!getCurrentUser() || pending || save.disabled) return;
    const value = settings.elements.retention_days.value;
    if (value && value !== previousRetention &&
        !confirmUi("Yeni müddətdən köhnə analizlər və bağlı planlar silinəcək. Davam edilsin?")) return;
    run(() => sendJson("/api/account/privacy", {
      allow_cv_processing: settings.elements.allow_cv_processing.checked,
      mask_contacts: settings.elements.mask_contacts.checked,
      retention_days: value ? Number(value) : null,
    }, "PUT"), data => {
      displaySettings(data);
      status.textContent = "Məxfilik ayarları yadda saxlanıldı.";
      historyRead = null;
      if (!cabinet.hidden) refreshApiCabinet();
    });
  });

  removal.addEventListener("submit", event => {
    event.preventDefault();
    if (!getCurrentUser() || pending) return;
    const categories = new FormData(removal).getAll("categories");
    if (!categories.length) {
      status.textContent = "Ən azı bir məlumat növünü seç.";
      return;
    }
    if (!confirmUi("Seçilən məlumatlar birdəfəlik silinsin?")) return;
    run(() => sendJson("/api/account/privacy/delete-data", {categories, confirmed: true}), () => {
      if (categories.includes("analyses")) {
        applyHistoryDeletion(apiHistory.map(entry => entry.id));
        currentAnalysis = null;
        result.hidden = true;
        apiRoadmaps.clear();
        roadmapReads.clear();
      }
      if (categories.includes("applications")) window.kmResetApplicationUndo?.();
      if (categories.includes("mentor")) resetChat();
      removal.reset();
      status.textContent = "Seçilən məlumatlar silindi.";
    });
  });
})();
