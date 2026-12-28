/* Keep the account's existing application tracker inside the beta cabinet. */
(() => {
  const dialog = document.querySelector("#applications-modal");
  const form = document.querySelector("#application-form");
  const add = document.querySelector("#application-add");
  const submit = form.querySelector("button[type=submit]");
  const list = document.querySelector("#applications-list");
  const status = document.querySelector("#applications-status");
  const filter = document.querySelector("#applications-filter");
  const search = document.querySelector("#applications-search");
  const sort = document.querySelector("#applications-sort");
  const cancel = document.querySelector("#application-cancel");
  const title = document.querySelector("#application-form-title");
  const statuses = [...form.elements.status.options].map((option) => [option.value, option.text]);
  filter.replaceChildren(new Option("Hamısı", ""),
    ...statuses.map(([value, label]) => new Option(label, value)));

  let items = [];
  let view = 0;
  let editing = null;
  let busy = false;

  function setEditor(item) {
    editing = item;
    form.reset();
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

  function text(tag, value) {
    const element = document.createElement(tag);
    element.textContent = value;
    return element;
  }

  function paint() {
    list.replaceChildren();
    const query = normalize(search.value.trim());
    const factor = sort.value === "oldest" ? 1 : -1;
    const ordered = [...items].sort((a, b) =>
      factor * (a.applied_date.localeCompare(b.applied_date) || a.id - b.id));
    for (const item of ordered) {
      if (filter.value && item.status !== filter.value) continue;
      if (query && ![item.company, item.position].some(value => normalize(value).includes(query))) continue;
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
      controls.append(select, edit, remove);
      row.append(controls);
      list.append(row);
    }
    if (!list.children.length) list.append(text("li", query || filter.value ? "Uyğun müraciət tapılmadı." : "Hələ müraciət yoxdur."));
  }

  async function send(control, request, success) {
    if (busy) return;
    const current = view;
    const owner = apiUser?.id;
    const active = () => dialog.open && view === current && apiUser?.id === owner;
    busy = control.disabled = submit.disabled = list.inert = cancel.disabled = true;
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
      if (active()) busy = control.disabled = submit.disabled = list.inert = cancel.disabled = false;
    }
  }

  document.querySelector("#applications-open").addEventListener("click", () => {
    if (!apiUser || dialog.open) return;
    ++view;
    busy = false;
    setEditor(null);
    add.open = false;
    dialog.showModal();
    send(submit, () => api("/api/applications"), (saved) => {
      items = saved;
      add.open = items.length === 0;
      paint();
    });
  });
  document.querySelector("#applications-close").addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => {
    if (dialog.open) return;
    ++view;
    busy = submit.disabled = list.inert = cancel.disabled = false;
    items = [];
    setEditor(null);
    filter.value = "";
    search.value = "";
    sort.value = "newest";
    status.textContent = "";
    list.replaceChildren();
  });
  filter.addEventListener("change", paint);
  sort.addEventListener("change", paint);
  search.addEventListener("input", paint);
  cancel.addEventListener("click", () => {
    setEditor(null);
    add.open = false;
    title.focus();
  });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (submit.disabled) return;
    const data = Object.fromEntries(new FormData(form));
    const id = editing?.id;
    if (!data.applied_date) delete data.applied_date;
    data.next_step_date ||= null;
    const endpoint = id ? "/api/applications/" + id : "/api/applications";
    send(submit, () => sendJson(endpoint, data, id ? "PATCH" : "POST"), (saved) => {
      items = id ? items.map((row) => row.id === id ? saved : row) : [saved, ...items];
      if (!id) {
        filter.value = "";
        search.value = "";
      }
      setEditor(null);
      add.open = false;
      paint();
      status.textContent = id ? "Müraciət yeniləndi." : "Müraciət əlavə olundu.";
    });
  });
})();
