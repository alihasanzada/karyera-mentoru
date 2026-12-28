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
  const statuses = [...form.elements.status.options].map((option) => [option.value, option.text]);
  filter.replaceChildren(new Option("Hamısı", ""),
    ...statuses.map(([value, label]) => new Option(label, value)));

  let items = [];
  let view = 0;
  let editing = null;
  let busy = false;
  let warnedKey = "";

  function resetDuplicateWarning() {
    warnedKey = "";
    duplicateWarning.hidden = true;
    duplicateMessage.textContent = "";
  }

  function setEditor(item) {
    editing = item;
    form.reset();
    resetDuplicateWarning();
    form.elements.applied_date.required = Boolean(item);
    if (item) {
      for (const field of ["company", "position", "status", "applied_date", "next_step", "next_step_date", "notes"]) {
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

  function paint() {
    list.replaceChildren();
    const visible = visibleItems();
    exportButton.disabled = busy || !visible.length;
    for (const item of visible) {
      const row = document.createElement("li");
      row.className = "card";
      row.append(text("strong", item.position), text("p", [item.company, item.applied_date].join(" · ")));
      if (item.next_step) row.append(text("p", ["Növbəti addım: " + item.next_step, item.next_step_date].filter(Boolean).join(" · ")));
      if (item.notes) row.append(text("p", item.notes));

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
        if (editing?.id === updated.id) form.elements.status.value = updated.status;
        paint();
        status.textContent = "Status yeniləndi.";
      }));

      const remove = text("button", "Sil");
      remove.className = "btn btn-ghost";
      remove.type = "button";
      remove.setAttribute("aria-label", item.position + " müraciətini sil");
      remove.addEventListener("click", () => {
        if (!confirmUi(item.position + " müraciəti silinsin?")) return;
        send(remove, () => api("/api/applications/" + item.id, { method: "DELETE" }), () => {
          items = items.filter((row) => row.id !== item.id);
          if (editing?.id === item.id) {
            setEditor(null);
            add.open = false;
          }
          paint();
          status.textContent = "Müraciət silindi.";
        });
      });
      const edit = text("button", "Redaktə et");
      edit.className = "btn btn-ghost";
      edit.type = "button";
      edit.addEventListener("click", () => setEditor(item));
      const archive = text("button", item.archived ? "Bərpa et (temporary)" : "Arxivlə (temporary)");
      archive.className = "btn btn-ghost";
      archive.type = "button";
      archive.addEventListener("click", () => send(archive, () => sendJson(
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
      }));
      if (!item.archived) controls.append(select, edit);
      else controls.append(text("p", new Map(statuses).get(item.status) || item.status));
      controls.append(archive, remove);
      row.append(controls);
      list.append(row);
    }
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
    const headers = ["Şirkət", "Vəzifə", "Status", "Müraciət tarixi", "Növbəti addım", "Növbəti addımın tarixi", "Qeyd"];
    const labels = new Map(statuses);
    const rows = [headers.map(translate), ...selected.map(item => [
      item.company, item.position, translate(labels.get(item.status) || item.status),
      item.applied_date, item.next_step, item.next_step_date, item.notes,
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
    busy = control.disabled = submit.disabled = list.inert = cancel.disabled = saveDuplicate.disabled = true;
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
        busy = control.disabled = submit.disabled = list.inert = cancel.disabled = saveDuplicate.disabled = false;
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
    send(submit, () => api("/api/applications?include_archived=true"), (saved) => {
      items = saved;
      add.open = items.length === 0;
      paint();
    });
  });
  document.querySelector("#applications-close").addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => {
    if (dialog.open) return;
    ++view;
    busy = submit.disabled = list.inert = cancel.disabled = saveDuplicate.disabled = false;
    items = [];
    exportButton.disabled = true;
    setEditor(null);
    filter.value = "";
    archiveView.checked = false;
    search.value = "";
    sort.value = "newest";
    status.textContent = "";
    list.replaceChildren();
  });
  filter.addEventListener("change", paint);
  archiveView.addEventListener("change", paint);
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
    if (!apiUser || !dialog.open || busy || submit.disabled) return;
    const data = Object.fromEntries(new FormData(form));
    const id = editing?.id;
    const key = applicationKey(data);
    const matches = editing && applicationKey(editing) === key ? [] :
      items.filter(item => item.id !== id && applicationKey(item) === key);
    if (matches.length && (event.submitter !== saveDuplicate || key !== warnedKey)) {
      warnedKey = key;
      duplicateMessage.textContent = matches.every(item => item.archived)
        ? "Bu şirkət və vəzifə üzrə müraciət arxivdə var. (temporary)"
        : "Bu şirkət və vəzifə üzrə müraciət artıq siyahıda var. (temporary)";
      duplicateWarning.hidden = false;
      saveDuplicate.focus();
      return;
    }
    if (!data.applied_date) delete data.applied_date;
    data.next_step_date ||= null;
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
