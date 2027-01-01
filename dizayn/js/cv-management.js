(() => {
  const byId = id => document.getElementById(id);
  const dialog = byId("cv-preview");
  const status = byId("cv-preview-status");
  const warning = byId("cv-preview-warning");
  const extracted = byId("cv-preview-text");
  const report = byId("cv-report-pdf");
  const t = value => window.kmT ? window.kmT(value) : value;
  let view = 0;

  function warningText(result) {
    const messages = [];
    if (result.duplicate) messages.push(t("Bu ixtisas üçün eyni CV mətni tarixçədə var."));
    if (result.truncated) messages.push(t("Gemini-yə yalnız ilk 15 000 simvol göndəriləcək."));
    return messages.join("\n");
  }

  window.kmConfirmCvReview = result => window.confirm(
    `${warningText(result)}\n\n${t("Analizə davam edilsin?")}`,
  );

  byId("cv-preview-open").onclick = async () => {
    if (!apiMode || dialog.open) return;
    if (!apiUser) {
      openAuth("tab-login");
      return;
    }
    const source = selectedCvSource();
    if ((!source.file && !source.text) || !majorSelect.value) {
      showToast("CV mənbəyini və ixtisası seç.", "error");
      return;
    }
    const opened = ++view;
    const epoch = accountEpoch;
    const active = () => dialog.open && view === opened && accountEpoch === epoch;
    const body = cvRequestBody(source, majorSelect.value, byId("cv-private").checked);
    status.textContent = "CV mətni hazırlanır…";
    warning.hidden = extracted.hidden = true;
    warning.textContent = extracted.textContent = "";
    dialog.showModal();
    try {
      const data = await api("/api/evaluate/preview", {method: "POST", body});
      if (!active()) return;
      status.textContent = data.filename;
      warning.textContent = warningText(data);
      warning.hidden = !warning.textContent;
      extracted.textContent = data.preview;
      extracted.hidden = false;
    } catch (error) {
      if (active()) status.textContent = error.message;
    }
  };
  byId("cv-preview-close").onclick = () => dialog.close();
  dialog.addEventListener("close", () => {
    if (dialog.open) return;
    view++;
    extracted.textContent = warning.textContent = status.textContent = "";
  });

  function renderReport(doc, entry, roadmap) {
    function add(tag, text, parent = doc.body) {
      const node = doc.createElement(tag);
      node.textContent = text;
      parent.append(node);
      return node;
    }
    function list(label, values, parent = doc.body) {
      if (!values.length) return;
      add("h3", t(label), parent);
      const list = add("ul", "", parent);
      for (const value of values) add("li", value, list);
    }
    add("p", `${entry.file} · ${formatDate(entry.date)} · ${entry.majorName || entry.major}`);
    add("h2", `${t("Ümumi bal")} · ${entry.total}/100`);
    if (entry.summary) add("p", entry.summary);
    for (const category of entry.categories) {
      add("h3", `${t(category.label)} · ${category.score}/100`);
      if (category.reasoning) add("p", category.reasoning);
      list("Güclü tərəflər", category.positives || []);
      list("Təkmilləşdirilməli məqamlar", category.issues || []);
      list("Tövsiyələr", category.fixes || []);
      list("Meyarlar", (category.criteria || []).map(item =>
        `${item.label} · ${t(({has: "Var", partial: "Qismən", missing: "Çatışmır"})[item.status] || item.status)}` +
        (item.evidence ? ` — ${item.evidence}` : "")));
    }
    list("Aşkarlanan bacarıqlar", entry.detectedSkills);
    list("Çatışmayan bacarıqlar", entry.missing);
    list("Tövsiyələr", entry.recommendations.map(item => `${item.title} — ${item.details}`));
    if (!roadmap?.generated) return;
    add("h2", t("İnkişaf planı"));
    if (roadmap.summary) add("p", roadmap.summary);
    const phases = roadmap.workspace
      ? [["Tapşırıqlar", roadmap.workspace.tasks]]
      : roadmap.roadmap.map(phase => [phase.label, phase.tasks]);
    for (const [label, tasks] of phases) {
      list(label, tasks.map(task => {
        const period = task.day ? `${t("Gün")} ${task.day}` : `${t("Həftə")} ${task.week}`;
        const state = task.skipped ? ` · ${t("Keçilib")}` : task.completed ? ` · ${t("Tamamlanıb")}` : "";
        return `${period} · ${task.title}${state}${task.details ? ` — ${task.details}` : ""}`;
      }));
    }
  }

  report.onclick = async () => {
    const analysis = currentAnalysis;
    if (!analysis?.api || report.disabled) return;
    const epoch = accountEpoch;
    const active = () => epoch === accountEpoch && currentAnalysis === analysis;
    report.disabled = true;
    try {
      if (!analysis.private && !apiRoadmaps.has(analysis.id)) await loadApiRoadmap(analysis.id);
      if (!active()) return;
      const roadmap = analysis.private ? null : apiRoadmaps.get(analysis.id);
      window.kmPrintDocument(t("Tam CV hesabatı"), doc => renderReport(doc, analysis, roadmap));
    } catch (error) {
      if (active()) showToast(error.message || "Hesabat hazırlanmadı.", "error");
    } finally {
      report.disabled = false;
    }
  };
})();
