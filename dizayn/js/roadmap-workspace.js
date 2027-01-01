(() => {
  const byId = id => document.getElementById(id);
  const manager = byId("roadmap-workspace");
  const library = byId("roadmap-library");
  const taskForm = byId("roadmap-task-form");
  const scheduleForm = byId("roadmap-schedule-form");
  const redistribute = byId("roadmap-redistribute-form");
  const skip = byId("roadmap-skip");
  const pause = byId("roadmap-pause");
  const bookmarksOnly = byId("roadmap-bookmarks-only");
  const status = byId("roadmap-workspace-status");
  const catalogStatus = byId("roadmap-library-status");
  let selectedTask = "";
  let taskDirty = false;
  let scheduleDirty = false;
  const discardMessage = "Planda yadda saxlanılmamış dəyişikliklər var. Dəyişikliklər silinsin?";
  taskForm.addEventListener("input", event => {
    if (event.target !== taskForm.elements.task) taskDirty = true;
  });
  scheduleForm.addEventListener("input", () => { scheduleDirty = true; });
  let pending = false;
  let view = 0;
  const autoAttempts = new Map();
  const translate = text => window.kmT ? window.kmT(text) : text;
  const roadmap = () => currentAnalysis?.api ? apiRoadmaps.get(currentAnalysis.id) : null;

  function todayInPlan(schedule) {
    const now = new Date();
    const today = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
    return (today - Date.parse(schedule.start_date + "T00:00:00Z")) / 86400000 + 1;
  }

  window.kmAutoReschedule = (analysis, workspace) => {
    if (!workspace?.schedule?.auto_redistribute || workspace.paused || roadmapWrites.has(analysis.id) ||
        manager.open || currentAnalysis !== analysis) return;
    const day = todayInPlan(workspace.schedule);
    if (day < 2 || day > 21 || !workspace.tasks.some(task => task.day < day && !task.completed && !task.skipped)) return;
    const key = `${accountEpoch}:${workspace.revision}:${day}`;
    if (autoAttempts.get(analysis.id) === key) return;
    autoAttempts.set(analysis.id, key);
    writeApiPlan(analysis, () => sendJson(`/api/roadmap/${analysis.id}/workspace`, {
      kind: "redistribute", from_day: day, revision: workspace.revision,
    }, "PUT"), "Vaxtı keçmiş tapşırıqlar yenidən bölüşdürüldü.");
  };

  function element(tag, text = "", className = "") {
    const node = document.createElement(tag);
    node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function button(text, action) {
    const control = element("button", text, "btn btn-ghost");
    control.type = "button";
    control.onclick = action;
    return control;
  }

  function fillEditor(workspace, selected) {
    selectedTask = selected;
    taskDirty = false;
    const fields = taskForm.elements;
    const task = workspace.tasks.find(item => item.id === selected);
    const values = task || {title: "", details: "", note: "", day: 1, minutes: 30};
    for (const key of ["title", "details", "note", "day", "minutes"]) fields[key].value = values[key];
    updateSkipButton(task);
  }

  function updateSkipButton(task) {
    skip.hidden = !task;
    skip.disabled = Boolean(task?.completed);
    skip.textContent = task?.skipped ? "Tapşırığı bərpa et" : "Tapşırığı keç";
  }

  function plainDate(startDate, day) {
    const value = new Date(`${startDate}T00:00:00Z`);
    value.setUTCDate(value.getUTCDate() + day - 1);
    return new Intl.DateTimeFormat(document.documentElement.lang || "az", {
      timeZone: "UTC", dateStyle: "medium",
    }).format(value);
  }

  function calendarRows(workspace, doc = document, translated = false) {
    const text = translated ? translate : value => value;
    const rows = [];
    for (let day = 1; day <= 21; day++) {
      const tasks = workspace.tasks.filter(task => task.day === day);
      if (!tasks.length) continue;
      const row = doc.createElement("li");
      row.className = "card";
      const heading = doc.createElement("strong");
      heading.append(doc.createTextNode(workspace.schedule
        ? plainDate(workspace.schedule.start_date, day) : `${text("Gün")} ${day}`));
      const list = doc.createElement("ul");
      for (const task of tasks) {
        const item = doc.createElement("li");
        item.textContent = `${task.title} · ${task.minutes} ${text("dəq.")}`;
        if (task.skipped || task.completed) {
          const badge = doc.createElement("span");
          badge.textContent = task.skipped ? text("Keçilib") : text("Tamamlanıb");
          item.append(" · ", badge);
        }
        if (translated && task.details) {
          const details = doc.createElement("p");
          details.textContent = task.details;
          item.append(details);
        }
        list.append(item);
      }
      row.append(heading, list);
      rows.push(row);
    }
    return rows;
  }

  function renderResources(workspace) {
    const list = byId("roadmap-resources");
    const visible = workspace.resources.filter(resource => !bookmarksOnly.checked || resource.bookmarked);
    list.replaceChildren();
    if (!visible.length) list.append(element("li", "Resurs tapılmadı."));
    for (const resource of visible) {
      const row = element("li", "", "card");
      const link = element("a", "Resursu axtar");
      link.href = "https://www.google.com/search?q=" + encodeURIComponent(`${resource.provider} ${resource.query}`);
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      const bookmark = button(resource.bookmarked ? "Əlfəcini sil" : "Əlfəcinə əlavə et",
        () => update({kind: "bookmark", id: resource.id, bookmarked: !resource.bookmarked}));
      const tools = element("div", "", "roadmap-tools");
      tools.append(bookmark);
      if (resource.reported) tools.append(element("span", "Bildiriş göndərilib."));
      else {
        const reason = document.createElement("select");
        reason.className = "input";
        reason.setAttribute("aria-label", "Bildirişin səbəbi");
        reason.append(new Option("Link işləmir", "broken"), new Option("Resurs köhnəlib", "outdated"));
        tools.append(reason, button("Resursu bildir", () => update({kind: "report", id: resource.id, reason: reason.value})));
      }
      row.append(element("strong", resource.title), element("p", resource.provider), link, tools);
      list.append(row);
    }
  }

  function render(workspace, selected = "") {
    pause.textContent = workspace.paused ? "Planı davam etdir" : "Planı dayandır";
    taskForm.elements.task.replaceChildren(new Option("Yeni şəxsi tapşırıq", ""),
      ...workspace.tasks.map(task => new Option(`${task.day} · ${task.title}`, task.id)));
    taskForm.elements.task.value = selected;
    if (!taskDirty) fillEditor(workspace, selected);
    else updateSkipButton(workspace.tasks.find(task => task.id === selected));
    if (!scheduleDirty) {
      scheduleForm.elements.start_date.value = workspace.schedule?.start_date || "";
      scheduleForm.elements.daily_minutes.value = workspace.schedule?.daily_minutes || 30;
      scheduleForm.elements.auto_redistribute.checked = Boolean(workspace.schedule?.auto_redistribute);
    }
    redistribute.querySelector("button").disabled = !workspace.schedule || workspace.paused;
    const calendar = byId("roadmap-calendar");
    calendar.replaceChildren(...calendarRows(workspace));
    renderResources(workspace);
  }

  async function update(action) {
    const analysis = currentAnalysis;
    const workspace = roadmap()?.workspace;
    if (!analysis || !workspace || !manager.open || pending || roadmapWrites.has(analysis.id)) return;
    const epoch = accountEpoch;
    const opened = view;
    const active = () => manager.open && view === opened && accountEpoch === epoch && currentAnalysis === analysis;
    const selected = taskForm.elements.task.value;
    pending = true;
    taskForm.inert = scheduleForm.inert = true;
    status.textContent = "Plan yenilənir…";
    try {
      let issue;
      const result = await writeApiPlan(analysis, async () => {
        try {
          return await sendJson(`/api/roadmap/${analysis.id}/workspace`, {...action, revision: workspace.revision}, "PUT");
        } catch (error) {
          issue = error;
          throw error;
        }
      });
      if (!active()) return;
      if (result) {
        if (action.kind === "edit" || action.kind === "add") taskDirty = false;
        if (action.kind === "schedule") scheduleDirty = false;
        render(result.workspace, selected);
        status.textContent = "Dəyişikliklər saxlanıldı.";
      } else {
        status.textContent = issue?.message || "Plan yenilənmədi.";
        if (issue?.status === 409) {
          await loadApiRoadmap(analysis.id).catch(() => {});
          if (active() && roadmap()?.workspace) render(roadmap().workspace, selected);
        }
      }
    } finally {
      pending = false;
      taskForm.inert = scheduleForm.inert = false;
    }
  }

  byId("roadmap-workspace-open").onclick = () => {
    const workspace = roadmap()?.workspace;
    if (!workspace || manager.open) return;
    view++;
    status.textContent = "";
    taskDirty = scheduleDirty = false;
    bookmarksOnly.checked = false;
    render(workspace);
    redistribute.elements.from_day.value = 1;
    manager.showModal();
  };

  taskForm.elements.task.onchange = () => {
    const workspace = roadmap()?.workspace;
    if (taskDirty && !confirmUi(discardMessage)) {
      taskForm.elements.task.value = selectedTask;
      return;
    }
    if (workspace) fillEditor(workspace, taskForm.elements.task.value);
  };
  taskForm.onsubmit = event => {
    event.preventDefault();
    const data = taskForm.elements;
    const task = {title: data.title.value.trim(), details: data.details.value.trim(), note: data.note.value.trim(),
      day: Number(data.day.value), minutes: Number(data.minutes.value)};
    const id = data.task.value;
    update(id ? {kind: "edit", id, task} : {kind: "add", task});
  };
  skip.onclick = () => {
    const task = roadmap()?.workspace?.tasks.find(item => item.id === taskForm.elements.task.value);
    if (task) update({kind: "skip", id: task.id, skipped: !task.skipped});
  };
  pause.onclick = () => {
    const workspace = roadmap()?.workspace;
    if (workspace) update({kind: "pause", paused: !workspace.paused});
  };
  scheduleForm.onsubmit = event => {
    event.preventDefault();
    const fields = scheduleForm.elements;
    update({kind: "schedule", schedule: {start_date: fields.start_date.value, daily_minutes: Number(fields.daily_minutes.value),
      auto_redistribute: fields.auto_redistribute.checked}});
  };
  redistribute.onsubmit = event => {
    event.preventDefault();
    update({kind: "redistribute", from_day: Number(redistribute.elements.from_day.value)});
  };
  bookmarksOnly.onchange = () => {
    const workspace = roadmap()?.workspace;
    if (workspace) renderResources(workspace);
  };

  byId("roadmap-pdf").onclick = () => {
    const plan = roadmap();
    if (!plan?.workspace || pending) return;
    window.kmPrintDocument(translate("İnkişaf planı"), doc => {
      const field = doc.createElement("p");
      field.textContent = plan.field_name;
      const calendar = doc.createElement("ol");
      calendar.append(...calendarRows(plan.workspace, doc, true));
      doc.body.append(field, calendar);
    });
  };

  byId("roadmap-library-open").onclick = async () => {
    if (!getCurrentUser() || library.open) return;
    const epoch = accountEpoch;
    const opened = ++view;
    const active = () => library.open && view === opened && accountEpoch === epoch;
    const current = byId("roadmap-current-list");
    const completed = byId("roadmap-completed-list");
    current.replaceChildren();
    completed.replaceChildren();
    catalogStatus.textContent = "Yüklənir…";
    library.showModal();
    try {
      const rows = await api("/api/roadmap/catalog");
      if (!active()) return;
      for (const row of rows) {
        const item = element("li", "", "card");
        item.append(element("strong", row.title), button("Planı aç", async () => {
          const history = await loadApiHistory().catch(() => []);
          if (!active()) return;
          const entry = history.find(entry => entry.id === String(row.evaluation_id));
          if (!entry) {
            catalogStatus.textContent = "Saxlanmış plan tapılmadı.";
            return;
          }
          library.close();
          await openAnalysisFromCabinet(entry);
          if (accountEpoch === epoch && currentAnalysis?.id === entry.id) {
            const tab = byId("tab-plan");
            tab.closest("details").open = true;
            tab.click();
            tab.focus();
          }
        }));
        if (row.paused) item.append(element("p", "Plan dayandırılıb."));
        (row.completed ? completed : current).append(item);
      }
      if (!current.children.length) current.append(element("li", "Plan tapılmadı."));
      if (!completed.children.length) completed.append(element("li", "Plan tapılmadı."));
      catalogStatus.textContent = "";
    } catch (error) {
      if (active()) catalogStatus.textContent = error.message;
    }
  };

  const canClose = () => !(taskDirty || scheduleDirty) || confirmUi(discardMessage);
  manager.querySelector("[data-roadmap-close]").onclick = () => {
    if (canClose()) manager.close();
  };
  manager.addEventListener("cancel", event => {
    if (!canClose()) event.preventDefault();
  });
  manager.addEventListener("close", () => {
    if (manager.open) return;
    taskForm.reset();
    taskForm.elements.task.replaceChildren();
    scheduleForm.reset();
    byId("roadmap-calendar").replaceChildren();
    byId("roadmap-resources").replaceChildren();
  });
  library.querySelector("[data-roadmap-close]").onclick = () => library.close();
})();
