(() => {
  const panel = document.querySelector("#sessions-modal");
  const list = document.querySelector("#sessions-list");
  const status = document.querySelector("#sessions-status");
  const activity = document.querySelector("#login-activity");
  const activityList = document.querySelector("#login-activity-list");
  const activityStatus = document.querySelector("#login-activity-status");
  const devices = new Map([["mobile", "Mobil cihaz"], ["tablet", "Planşet"], ["desktop", "Kompüter"]]);
  let view = 0;

  function element(tag, text) {
    const node = document.createElement(tag);
    node.textContent = text;
    return node;
  }

  function dateLine(label, value) {
    const row = document.createElement("p");
    const time = element("time", new Intl.DateTimeFormat(document.documentElement.lang || "az", {
      dateStyle: "medium", timeStyle: "short",
    }).format(new Date(value)));
    time.dateTime = value;
    row.append(element("span", label), " ", time);
    return row;
  }

  function sessionCard(session, active) {
    const card = document.createElement("li");
    card.className = "card";
    card.append(element("strong", session.is_current ? "Cari sessiya" : devices.get(session.device_kind) || "Cihaz məlum deyil"));
    if (session.started_at) card.append(dateLine("Giriş vaxtı", session.started_at));
    card.append(dateLine("Sessiyanın bitmə vaxtı", session.expires_at));
    if (session.is_current) return card;

    const revoke = element("button", "Sessiyanı bitir");
    revoke.type = "button";
    revoke.className = "btn btn-ghost";
    revoke.addEventListener("click", async () => {
      revoke.disabled = true;
      status.textContent = "Yüklənir…";
      try {
        await api("/api/account/sessions/" + encodeURIComponent(session.id), {method: "DELETE"});
        if (!active()) return;
        card.remove();
        status.textContent = "Sessiya bitirildi.";
        document.querySelector("#sessions-close").focus();
      } catch (error) {
        if (!active()) return;
        status.textContent = error.message;
        revoke.disabled = false;
      }
    });
    card.append(revoke);
    return card;
  }

  document.querySelector("#account-sessions").addEventListener("click", async () => {
    if (!getCurrentUser() || panel.open) return;
    const openView = ++view;
    const epoch = accountEpoch;
    const active = () => panel.open && view === openView && epoch === accountEpoch;
    list.replaceChildren();
    activity.open = false;
    activityList.replaceChildren();
    activityStatus.textContent = "";
    status.textContent = "Yüklənir…";
    panel.showModal();
    try {
      const sessions = await api("/api/account/sessions");
      if (!active()) return;
      list.replaceChildren(...sessions.map(session => sessionCard(session, active)));
      status.textContent = sessions.length ? "" : "Aktiv sessiya tapılmadı.";
    } catch (error) {
      if (active()) status.textContent = error.message;
    }
  });
  let activityRequest = 0;
  activity.addEventListener("toggle", async () => {
    const request = ++activityRequest;
    if (!activity.open || !panel.open || !getCurrentUser()) return;
    const openView = view;
    const epoch = accountEpoch;
    const active = () => activity.open && panel.open && view === openView &&
      epoch === accountEpoch && request === activityRequest;
    activityList.replaceChildren();
    activityStatus.textContent = "Yüklənir…";
    try {
      const entries = await api("/api/account/login-activity");
      if (!active()) return;
      activityList.replaceChildren(...entries.map(entry => {
        const card = element("li", "");
        card.className = "card";
        card.append(element("strong", devices.get(entry.device_kind) || "Cihaz məlum deyil"),
          dateLine("Giriş vaxtı", entry.started_at));
        return card;
      }));
      activityStatus.textContent = entries.length ? "" : "Giriş qeydi tapılmadı.";
    } catch (error) {
      if (active()) activityStatus.textContent = error.message;
    }
  });
  document.querySelector("#sessions-close").addEventListener("click", () => panel.close());
})();
