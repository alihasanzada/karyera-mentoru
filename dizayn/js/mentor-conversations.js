(() => {
  const byId = id => document.getElementById(id);
  const library = byId("mentor-library");
  const report = byId("mentor-report");
  const toolbar = byId("mentor-toolbar");
  const title = byId("mentor-current-title");
  const stop = byId("mentor-stop");
  const chatStatus = byId("mentor-chat-status");
  const libraryStatus = byId("mentor-library-status");
  const reportStatus = byId("mentor-report-status");
  const searchForm = byId("mentor-search");
  const renameForm = byId("mentor-rename");
  const contextForm = byId("mentor-context");
  const reportForm = byId("mentor-report-form");
  const t = text => window.kmT ? window.kmT(text) : text;
  const base = "/api/mentor/conversations";
  let thread = null;
  let selected = 0;
  let threadRead;
  let currentRequest;
  let libraryOperation = null;
  let catalogRead = 0;
  let reportTarget = null;

  function say(text) {
    chatStatus.textContent = text;
    chatStatus.hidden = !text;
  }

  function button(text, click) {
    const element = document.createElement("button");
    element.type = "button";
    element.className = "chat-chip";
    element.textContent = text;
    element.onclick = click;
    return element;
  }

  function actionMenu(turn) {
    const menu = document.createElement("details");
    menu.className = "mentor-turn-actions";
    const summary = document.createElement("summary");
    summary.textContent = "Cavab seçimləri";
    const actions = document.createElement("div");
    actions.className = "mentor-actions";
    const copy = button("Cavabı kopyala", async () => {
      try {
        await navigator.clipboard.writeText(turn.answer);
        say("Cavab kopyalandı.");
      } catch {
        say("Kopyalama alınmadı.");
      }
    });
    const edit = button("Sualı redaktə et", () => {
      if (currentRequest) return;
      chatInput.value = turn.question;
      chatInput.focus();
      say("Sualı dəyiş və yeni mesaj kimi göndər.");
    });
    const up = button("Faydalı", () => rate(turn, "up"));
    const down = button("Faydasız", () => rate(turn, "down"));
    up.setAttribute("aria-pressed", String(turn.rating === "up"));
    down.setAttribute("aria-pressed", String(turn.rating === "down"));
    actions.append(copy, edit, button("Cavabı yenidən yarat", () => generate("", turn.id)), up, down);
    if (!turn.reported) actions.append(button("Yanlış cavabı bildir", () => openReport(turn.id)));
    else {
      const sent = document.createElement("span");
      sent.textContent = "Bildiriş göndərilib.";
      actions.append(sent);
    }
    menu.append(summary, actions);
    return menu;
  }

  function render() {
    if (!thread) return;
    title.textContent = thread.title;
    chatLog.replaceChildren();
    if (!thread.turns.length) addMessage("bot", "Söhbətə başlamaq üçün sualını yaz.");
    for (const turn of thread.turns) {
      addMessage("user", turn.question);
      addMessage("bot", turn.answer).append(actionMenu(turn));
    }
    chatLog.scrollTop = chatLog.scrollHeight;
  }

  function replaceTurn(turn) {
    thread.turns = thread.turns.map(item => item.id === turn.id ? turn : item);
    render();
  }

  async function loadThread(identifier = selected) {
    if (!chatUsesAI()) return null;
    if (thread?.id === identifier) return thread;
    if (threadRead?.identifier === identifier) return threadRead.promise;
    const epoch = accountEpoch;
    const reading = {identifier};
    reading.promise = api(`${base}/${identifier}`).then(data => {
      if (epoch !== accountEpoch || threadRead !== reading) return null;
      selected = identifier;
      thread = data;
      render();
      return data;
    }).finally(() => {
      if (threadRead === reading) threadRead = null;
    });
    threadRead = reading;
    return reading.promise;
  }

  async function generate(question, messageId = null) {
    if (currentRequest || !chatUsesAI()) return;
    const epoch = accountEpoch;
    const controller = new AbortController();
    currentRequest = controller;
    const active = () => epoch === accountEpoch && currentRequest === controller;
    chatSend.disabled = true;
    stop.hidden = false;
    byId("mentor-library-open").disabled = true;
    let waiting;
    const submitted = messageId === null ? question : "";
    if (messageId === null && chatInput.value.trim() === question) chatInput.value = "";
    try {
      const target = await loadThread();
      if (!active() || !target || controller.signal.aborted) return;
      if (messageId === null) {
        addMessage("user", question);
      }
      waiting = showTyping();
      say("");
      const path = `${base}/${target.id}/messages` + (messageId === null ? "" : `/${messageId}/regenerate`);
      const reply = await api(path, {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: messageId === null ? JSON.stringify({
          question, evaluation_id: currentAnalysis?.api && !currentAnalysis.private ? Number(currentAnalysis.id) : null,
        }) : undefined,
        signal: controller.signal,
      }, 180000);
      if (!active()) return;
      if (messageId === null) {
        target.turns = [...target.turns, reply].slice(-50);
        render();
      } else replaceTurn(reply);
    } catch (error) {
      if (!active()) return;
      render();
      say(controller.signal.aborted ? "Cavab dayandırıldı." : error.message);
      if (submitted && error.status !== 403 && !chatInput.value) chatInput.value = submitted;
    } finally {
      if (active()) {
        waiting?.remove();
        if (controller.signal.aborted) say("Cavab dayandırıldı.");
        currentRequest = null;
        chatSend.disabled = false;
        stop.hidden = true;
        byId("mentor-library-open").disabled = false;
      }
    }
  }

  async function rate(turn, value) {
    const target = thread;
    if (!target || currentRequest) return;
    try {
      const saved = await sendJson(`${base}/${target.id}/messages/${turn.id}/rating`, {
        value: turn.rating === value ? "clear" : value,
      }, "PUT");
      if (thread === target) {
        replaceTurn(saved);
        say("Qiymət saxlanıldı.");
      }
    } catch (error) {
      if (thread === target) say(error.message);
    }
  }

  function openReport(messageId) {
    if (!thread || currentRequest || report.open) return;
    reportTarget = {thread, messageId};
    reportForm.reset();
    reportStatus.textContent = "";
    report.showModal();
  }

  reportForm.onsubmit = async event => {
    event.preventDefault();
    const target = reportTarget;
    const submit = reportForm.querySelector('button[type="submit"]');
    if (!target || submit.disabled) return;
    submit.disabled = true;
    try {
      const saved = await sendJson(`${base}/${target.thread.id}/messages/${target.messageId}/report`, {
        reason: reportForm.elements.reason.value.trim(),
      });
      if (target === reportTarget && thread === target.thread) {
        report.close();
        replaceTurn(saved);
        say("Bildiriş göndərilib.");
      }
    } catch (error) {
      if (target === reportTarget && report.open) reportStatus.textContent = error.message;
    } finally {
      submit.disabled = false;
    }
  };
  report.addEventListener("close", () => {
    if (!report.open) reportTarget = null;
  });

  async function catalog(query = "") {
    const view = ++catalogRead;
    const epoch = accountEpoch;
    const active = () => view === catalogRead && epoch === accountEpoch && library.open;
    const list = byId("mentor-conversations");
    list.replaceChildren();
    libraryStatus.textContent = "Yüklənir…";
    try {
      const rows = await api(`${base}?q=${encodeURIComponent(query)}`);
      if (!active()) return;
      list.replaceChildren(...rows.map(item => {
        const entry = document.createElement("li");
        const open = button(item.title, () => libraryAction(async () => {
          await loadThread(item.id);
          if (active()) library.close();
        }));
        if (item.id === selected) open.setAttribute("aria-current", "true");
        entry.append(open);
        return entry;
      }));
      libraryStatus.textContent = rows.length ? "" : "Söhbət tapılmadı.";
    } catch (error) {
      if (active()) libraryStatus.textContent = error.message;
    }
  }

  async function syncLibrary() {
    const target = thread;
    if (!target) return;
    renameForm.elements.title.value = target.title;
    const selection = contextForm.elements.analysis;
    selection.replaceChildren(new Option("Avtomatik CV", "auto"), new Option("CV konteksti olmasın", "none"));
    try {
      const saved = await loadApiHistory();
      if (thread !== target || !library.open) return;
      selection.append(...saved.map(item => new Option(item.title || item.file, item.id)));
      selection.value = target.mode === "saved" ? String(target.evaluation_id) : target.mode;
      if (!selection.value) selection.value = "none";
    } catch (error) {
      if (thread === target && library.open) libraryStatus.textContent = error.message;
    }
  }

  async function libraryAction(action) {
    if (libraryOperation || !library.open || !chatUsesAI() || currentRequest) return;
    const epoch = accountEpoch;
    libraryOperation = action;
    try {
      await action();
    } catch (error) {
      if (epoch === accountEpoch && library.open) libraryStatus.textContent = error.message;
    } finally {
      if (libraryOperation === action) libraryOperation = null;
    }
  }

  byId("mentor-library-open").onclick = () => {
    if (library.open || !chatUsesAI()) return;
    searchForm.reset();
    byId("mentor-preferences").open = false;
    library.showModal();
    libraryAction(async () => {
      if (!await loadThread() || !library.open) return;
      await Promise.all([catalog(), syncLibrary()]);
    });
  };
  searchForm.onsubmit = event => {
    event.preventDefault();
    catalog(searchForm.elements.query.value.trim());
  };
  byId("mentor-new").onclick = () => libraryAction(async () => {
    const epoch = accountEpoch;
    const created = await sendJson(base, {title: t("Yeni söhbət")});
    if (epoch !== accountEpoch || !library.open) return;
    await loadThread(created.id);
    if (epoch === accountEpoch && library.open) library.close();
  });
  renameForm.onsubmit = event => {
    event.preventDefault();
    libraryAction(async () => {
      const target = thread;
      const row = await sendJson(`${base}/${target.id}`, {title: renameForm.elements.title.value.trim()}, "PATCH");
      if (thread !== target || !library.open) return;
      Object.assign(target, row);
      title.textContent = target.title;
      await catalog(searchForm.elements.query.value.trim());
    });
  };
  contextForm.onsubmit = event => {
    event.preventDefault();
    libraryAction(async () => {
      const target = thread;
      const choice = contextForm.elements.analysis.value;
      const mode = choice === "auto" || choice === "none" ? choice : "saved";
      const row = await sendJson(`${base}/${target.id}/context`, {
        mode, evaluation_id: mode === "saved" ? Number(choice) : null,
      }, "PUT");
      if (thread !== target || !library.open) return;
      Object.assign(target, row);
      libraryStatus.textContent = "Kontekst saxlanıldı.";
    });
  };
  byId("mentor-clear-context").onclick = () => libraryAction(async () => {
    const target = thread;
    if (!confirmUi("Əvvəlki mesajlar saxlanacaq, amma növbəti cavablarda istifadə olunmayacaq. Davam edilsin?")) return;
    const row = await api(`${base}/${target.id}/context`, {method: "DELETE"});
    if (thread !== target || !library.open) return;
    Object.assign(target, row);
    libraryStatus.textContent = "Söhbət konteksti təmizləndi.";
  });
  byId("mentor-delete").onclick = () => libraryAction(async () => {
    const target = thread;
    if (!confirmUi("Bu söhbət və mesajları birdəfəlik silinsin?")) return;
    await api(`${base}/${target.id}`, {method: "DELETE"});
    if (thread !== target || !library.open) return;
    thread = null;
    await loadThread(0);
    await Promise.all([catalog(), syncLibrary()]);
  });
  byId("mentor-export").onclick = () => libraryAction(async () => {
    const target = thread;
    const data = await api(`${base}/${target.id}/export`);
    if (thread !== target || !library.open) return;
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], {type: "application/json"}));
    link.download = `karyera-mentor-${target.id}.json`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  });

  byId("mentor-library-close").onclick = () => library.close();
  byId("mentor-report-close").onclick = () => report.close();
  stop.onclick = () => currentRequest?.abort();
  window.kmMentor = {
    send: generate,
    open() {
      toolbar.hidden = !chatUsesAI();
      if (chatUsesAI()) loadThread().catch(error => { if (chatUsesAI()) say(error.message); });
    },
    reset() {
      currentRequest?.abort();
      currentRequest = threadRead = thread = null;
      selected = 0;
      catalogRead++;
      libraryOperation = reportTarget = null;
      title.textContent = libraryStatus.textContent = reportStatus.textContent = "";
      byId("mentor-conversations").replaceChildren();
      searchForm.reset();
      renameForm.reset();
      reportForm.reset();
      contextForm.elements.analysis.replaceChildren();
      toolbar.hidden = stop.hidden = true;
      byId("mentor-library-open").disabled = false;
      library.close();
      report.close();
      say("");
    },
  };
})();
