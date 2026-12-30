/* Keep the account's existing application tracker inside the beta cabinet. */
(() => {
  const dialog = document.querySelector("#applications-modal");
  const form = document.querySelector("#application-form");
  const add = document.querySelector("#application-add");
  const submit = form.querySelector(".btn-primary[type=submit]");
  const list = document.querySelector("#applications-list");
  const status = document.querySelector("#applications-status");
  const filter = document.querySelector("#applications-filter");
  const search = document.querySelector("#applications-search");
  const sort = document.querySelector("#applications-sort");
  const cancel = document.querySelector("#application-cancel");
  const title = document.querySelector("#application-form-title");
  const exportButton = document.querySelector("#applications-export");
  const archiveView = document.querySelector("#applications-archive-view");
  const duplicateWarning = document.querySelector("#application-duplicate");
  const duplicateMessage = document.querySelector("#application-duplicate-message");
  const saveDuplicate = document.querySelector("#application-save-duplicate");
  const boardView = document.querySelector("#applications-board-view");
  const board = document.querySelector("#applications-board");
  const summary = document.querySelector("#applications-summary");
  const evaluationSelect = document.querySelector("#application-evaluation");
  const evaluationError = document.querySelector("#application-evaluation-error");
  const undo = document.querySelector("#application-undo");
  const statuses = [...form.elements.status.options].map((option) => [option.value, option.text]);
  const statusLabels = new Map(statuses);
  filter.replaceChildren(new Option("Hamısı", ""),
    ...statuses.map(([value, label]) => new Option(label, value)));

  const retry = document.querySelector("#applications-retry");
  let loaded = false;
  let initialFields = {};
  let items = [];
  let evaluations = new Map();
  let view = 0;
  let editing = null;
  let busy = false;
  let warnedKey = "";
  let deletedId = null;
  let undoTimer;

  function clearUndo() {
    clearTimeout(undoTimer);
    deletedId = null;
    undo.hidden = true;
  }

  window.kmResetApplicationUndo = clearUndo;

  undo.addEventListener("click", () => {
    if (!deletedId || !apiUser || !loaded || busy) return;
    send(undo, () => sendJson("/api/applications/" + deletedId + "/undo-delete", {}), restored => {
      clearUndo();
      items = [restored, ...items];
      paint();
      status.textContent = "Müraciət bərpa edildi.";
    });
  });

  function resetDuplicateWarning() {
    warnedKey = "";
    duplicateWarning.hidden = true;
    duplicateMessage.textContent = "";
  }

  function canDiscard() {
    return !loaded || Object.entries(initialFields).every(([key, value]) => form.elements[key].value === value)
      || confirmUi("Müraciətdə yadda saxlanılmamış dəyişikliklər var. Dəyişikliklər silinsin?");
  }

  function setEditor(item) {
    editing = item;
    form.reset();
    resetDuplicateWarning();
    form.elements.applied_date.required = Boolean(item);
    if (item) {
      for (const field of ["company", "position", "status", "applied_date", "next_step", "next_step_date", "notes", "interview_feedback"]) {
        form.elements[field].value = item[field] ?? "";
      }
    }
    title.textContent = item ? "Müraciəti redaktə et" : "Yeni müraciət əlavə et";
    submit.textContent = item ? "Yadda saxla" : "Əlavə et";
    cancel.hidden = !item;
    if (item) {
      add.open = true;
      form.elements.company.focus();
    }
    evaluationSelect.value = item?.evaluation_id ? String(item.evaluation_id) : "";
    initialFields = Object.fromEntries(new FormData(form));
  }

  function normalize(value) {
    return value.normalize("NFC").toLocaleLowerCase("az");
  }

  function applicationKey({company, position}) {
    const keyPart = value => normalize(value.trim().replace(/\s+/gu, " ")).replaceAll("ı", "i");
    return JSON.stringify([keyPart(company), keyPart(position)]);
  }

  function text(tag, value) {
    const element = document.createElement(tag);
    element.textContent = value;
    return element;
  }

  function visibleItems() {
    const query = normalize(search.value.trim());
    const factor = sort.value === "oldest" ? 1 : -1;
    return items.filter(item => Boolean(item.archived) === archiveView.checked
      && (!filter.value || item.status === filter.value)
      && (!query || [item.company, item.position].some(value => normalize(value).includes(query))))
      .sort((a, b) => factor * (a.applied_date.localeCompare(b.applied_date) || a.id - b.id));
  }

  function renderRow(item) {
      const row = document.createElement("li");
      row.className = "card";
      row.append(text("strong", item.position), text("p", [item.company, item.applied_date].join(" · ")));
      if (item.next_step) row.append(text("p", ["Növbəti addım: " + item.next_step, item.next_step_date].filter(Boolean).join(" · ")));
      if (item.notes) row.append(text("p", item.notes));
      if (item.interview_feedback) {
        const feedback = document.createElement("details");
        feedback.append(text("summary", "Müsahibə rəyi (TEMPORARY)"), text("p", item.interview_feedback));
        row.append(feedback);
      }
      const linked = evaluations.get(item.evaluation_id);
      if (linked) {
        const cv = text("button", "Əlaqəli CV analizini aç (TEMPORARY)");
        cv.type = "button";
        cv.className = "btn btn-ghost";
        cv.addEventListener("click", () => {
          if (!canDiscard()) return;
          dialog.close();
          openAnalysisFromCabinet({api: true, partial: true, id: String(linked.id)});
        });
        row.append(cv);
      }

      const controls = document.createElement("div");
      controls.className = "field-row";
      const select = document.createElement("select");
      select.className = "input";
      select.setAttribute("aria-label", item.position + " üçün status");
      select.replaceChildren(...statuses.map(([value, label]) =>
        new Option(label, value, false, value === item.status)));
      select.addEventListener("change", () => send(select, async () => {
        try {
          return await sendJson("/api/applications/" + item.id, { status: select.value }, "PATCH");
        } catch (error) {
          select.value = item.status;
          throw error;
        }
      }, (updated) => {
        items = items.map((row) => row.id === updated.id ? updated : row);
        if (editing?.id === updated.id) {
          if (form.elements.status.value === initialFields.status) form.elements.status.value = updated.status;
          initialFields.status = updated.status;
        }
        paint();
        status.textContent = "Status yeniləndi.";
      }));

      const remove = text("button", "Sil");
      remove.className = "btn btn-ghost";
      remove.type = "button";
      remove.setAttribute("aria-label", item.position + " müraciətini sil");
      remove.addEventListener("click", () => {
        if (!confirmUi(item.position + " müraciəti silinsin?")) return;
        send(remove, () => sendJson("/api/applications/" + item.id + "/trash", {}), ({undo_seconds}) => {
          items = items.filter((row) => row.id !== item.id);
          if (editing?.id === item.id) {
            setEditor(null);
            add.open = false;
          }
          paint();
          status.textContent = "Müraciət silindi.";
          clearUndo();
          deletedId = item.id;
          undo.hidden = false;
          undoTimer = setTimeout(clearUndo, undo_seconds * 1000);
        });
      });
      const edit = text("button", "Redaktə et");
      edit.className = "btn btn-ghost";
      edit.type = "button";
      edit.addEventListener("click", () => {
        if (canDiscard()) setEditor(item);
      });
      const archive = text("button", item.archived ? "Bərpa et (TEMPORARY)" : "Arxivlə (TEMPORARY)");
      archive.className = "btn btn-ghost";
      archive.type = "button";
      archive.addEventListener("click", () => {
        if (editing?.id === item.id && !canDiscard()) return;
        return send(archive, () => sendJson(
          "/api/applications/" + item.id, {archived: !item.archived}, "PATCH",
        ), (updated) => {
          items = items.map(row => row.id === updated.id ? updated : row);
          if (editing?.id === updated.id) {
            setEditor(null);
            add.open = false;
          }
          paint();
          archiveView.focus();
          status.textContent = updated.archived ? "Müraciət arxivləndi." : "Müraciət bərpa edildi.";
        });
      });
      if (!item.archived) controls.append(select, edit);
      else controls.append(text("p", statusLabels.get(item.status) || item.status));
      controls.append(archive, remove);
      row.append(controls);
      return row;
  }

  function paint() {
    list.replaceChildren();
    board.replaceChildren();
    const visible = visibleItems();
    const grouped = new Map(statuses.map(([value]) => [value, []]));
    for (const item of visible) grouped.get(item.status)?.push(item);
    summary.replaceChildren(...[
      ["Cəmi", visible.length],
      ...statuses.map(([key, label]) => [label, grouped.get(key).length]),
    ].map(([label, value]) => {
      const entry = document.createElement("div");
      entry.append(text("dt", label), text("dd", value));
      return entry;
    }));
    exportButton.disabled = busy || !visible.length;
    list.hidden = boardView.checked;
    board.hidden = !boardView.checked;
    if (boardView.checked) {
      for (const [key, label] of statuses) {
        if (filter.value && key !== filter.value) continue;
        const lane = document.createElement("section");
        lane.className = "applications-lane";
        const cards = document.createElement("ul");
        const group = grouped.get(key);
        cards.append(...(group.length ? group.map(renderRow) : [text("li", "Uyğun müraciət tapılmadı.")]));
        lane.append(text("h3", label), cards);
        board.append(lane);
      }
      return;
    }
    list.append(...visible.map(renderRow));
    if (!visible.length) {
      const empty = archiveView.checked ? "Arxivdə müraciət yoxdur." : "Hələ müraciət yoxdur.";
      list.append(text("li", search.value.trim() || filter.value ? "Uyğun müraciət tapılmadı." : empty));
    }
  }

  function csvCell(value) {
    let cell = String(value ?? "");
    // Quote every cell and guard text that spreadsheet apps may read as a formula.
    if (/^[\s\u0000-\u001f]*[=+\-@＝＋－＠]|^[\t\r\n]/u.test(cell)) cell = "'" + cell;
    return '"' + cell.replaceAll('"', '""') + '"';
  }

  exportButton.addEventListener("click", () => {
    if (!apiUser || !dialog.open || busy) return;
    const selected = visibleItems();
    if (!selected.length) return;
    const translate = window.kmT || (value => value);
    const headers = ["Şirkət", "Vəzifə", "Status", "Müraciət tarixi", "Növbəti addım", "Növbəti addımın tarixi",
      "Qeyd", "Əlaqəli CV analizi", "Müsahibə rəyi"];
    const rows = [headers.map(translate), ...selected.map(item => [
      item.company, item.position, translate(statusLabels.get(item.status) || item.status),
      item.applied_date, item.next_step, item.next_step_date, item.notes, item.evaluation_id, item.interview_feedback,
    ])];
    const csv = rows.map(row => row.map(csvCell).join(",")).join("\r\n") + "\r\n";
    const url = URL.createObjectURL(new Blob(["\uFEFF", csv], {type: "text/csv;charset=utf-8"}));
    const link = document.createElement("a");
    link.href = url;
    link.download = "karyera-mentoru-applications.csv";
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
    status.textContent = "Müraciətlər CSV faylı kimi endirildi.";
  });

  async function send(control, request, success) {
    if (busy) return;
    const current = view;
    const owner = apiUser?.id;
    const active = () => dialog.open && view === current && apiUser?.id === owner;
    busy = control.disabled = submit.disabled = list.inert = board.inert = cancel.disabled = saveDuplicate.disabled = true;
    form.inert = undo.disabled = true;
    exportButton.disabled = true;
    status.textContent = "Yüklənir…";
    try {
      const data = await request();
      if (active()) {
        status.textContent = "";
        success(data);
      }
    } catch (error) {
      if (active()) status.textContent = error.message;
    } finally {
      if (active()) {
        busy = control.disabled = submit.disabled = list.inert = board.inert = cancel.disabled = saveDuplicate.disabled = false;
        form.inert = submit.disabled = saveDuplicate.disabled = undo.disabled = !loaded;
        retry.hidden = loaded;
        exportButton.disabled = !visibleItems().length;
      }
    }
  }

  document.querySelector("#applications-open").addEventListener("click", () => {
    if (!apiUser || dialog.open) return;
    ++view;
    busy = false;
    setEditor(null);
    add.open = false;
    dialog.showModal();
    loadApplications();
  });
  retry.addEventListener("click", loadApplications);
  function loadApplications() {
    loaded = false;
    retry.hidden = true;
    send(submit, () => Promise.all([
      api("/api/applications?include_archived=true"),
      api("/api/history?kind=evaluation").catch(() => null),
    ]), ([saved, history]) => {
      items = saved;
      evaluations = new Map((history || []).map(entry => [entry.id, entry]));
      evaluationSelect.replaceChildren(new Option("CV analizi seçilməyib", ""), ...[...evaluations.values()].map(
        entry => new Option((entry.title || entry.filename) + " · " + formatDate(entry.created_at), String(entry.id)),
      ));
      evaluationSelect.disabled = !history;
      evaluationError.hidden = Boolean(history);
      setEditor(null);
      loaded = true;
      add.open = items.length === 0;
      paint();
    });
  }
  document.querySelector("#applications-close").addEventListener("click", () => {
    if (canDiscard()) dialog.close();
  });
  dialog.addEventListener("cancel", event => {
    if (!canDiscard()) event.preventDefault();
  });
  dialog.addEventListener("close", () => {
    if (dialog.open) return;
    ++view;
    busy = submit.disabled = list.inert = board.inert = cancel.disabled = saveDuplicate.disabled = false;
    items = [];
    evaluations.clear();
    evaluationSelect.replaceChildren();
    evaluationError.hidden = true;
    exportButton.disabled = true;
    setEditor(null);
    filter.value = "";
    archiveView.checked = false;
    boardView.checked = false;
    search.value = "";
    sort.value = "newest";
    status.textContent = "";
    list.replaceChildren();
    board.replaceChildren();
    summary.replaceChildren();
    loaded = false;
  });
  filter.addEventListener("change", paint);
  archiveView.addEventListener("change", paint);
  boardView.addEventListener("change", paint);
  sort.addEventListener("change", paint);
  search.addEventListener("input", paint);
  for (const field of [form.elements.company, form.elements.position]) {
    field.addEventListener("input", resetDuplicateWarning);
  }
  cancel.addEventListener("click", () => {
    setEditor(null);
    add.open = false;
    title.focus();
  });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (!apiUser || !dialog.open || !loaded || busy || submit.disabled) return;
    const data = Object.fromEntries(new FormData(form));
    const id = editing?.id;
    const key = applicationKey(data);
    const matches = editing && applicationKey(editing) === key ? [] :
      items.filter(item => item.id !== id && applicationKey(item) === key);
    if (matches.length && (event.submitter !== saveDuplicate || key !== warnedKey)) {
      warnedKey = key;
      duplicateMessage.textContent = matches.every(item => item.archived)
        ? "Bu şirkət və vəzifə üzrə müraciət arxivdə var. (TEMPORARY)"
        : "Bu şirkət və vəzifə üzrə müraciət artıq siyahıda var. (TEMPORARY)";
      duplicateWarning.hidden = false;
      saveDuplicate.focus();
      return;
    }
    if (!data.applied_date) delete data.applied_date;
    data.next_step_date ||= null;
    if (evaluationSelect.disabled) delete data.evaluation_id;
    else data.evaluation_id = data.evaluation_id ? Number(data.evaluation_id) : null;
    const endpoint = id ? "/api/applications/" + id : "/api/applications";
    send(event.submitter === saveDuplicate ? saveDuplicate : submit,
      () => sendJson(endpoint, data, id ? "PATCH" : "POST"), (saved) => {
      items = id ? items.map((row) => row.id === id ? saved : row) : [saved, ...items];
      if (!id) {
        filter.value = "";
        search.value = "";
        archiveView.checked = false;
      }
      setEditor(null);
      add.open = false;
      paint();
      status.textContent = id ? "Müraciət yeniləndi." : "Müraciət əlavə olundu.";
    });
  });
})();
