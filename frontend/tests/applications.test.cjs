const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../../dizayn/js/applications.js"), "utf8");
const record = {
  id: 7, company: "İnkişaf", position: "Analitik", applied_date: "2025-01-12",
  status: "applied", next_step: "Görüş", next_step_date: "2025-02-01", notes: "",
};

function element(tag = "") {
  return {
    tag, children: [], listeners: {}, value: "", textContent: "", checked: false,
    append(...nodes) { this.children.push(...nodes); },
    replaceChildren(...nodes) { this.children = nodes; },
    addEventListener(name, listener) { this.listeners[name] = listener; },
    setAttribute() {}, focus() {},
    showModal() { this.open = true; },
  };
}

async function setup(items, translations = {}, evaluations = [], confirmUi = () => true) {
  const nodes = new Map();
  const node = (id) => {
    if (!nodes.has(id)) nodes.set(id, element());
    return nodes.get(id);
  };
  const form = node("#application-form");
  const fields = ["company", "position", "status", "applied_date", "next_step", "next_step_date", "notes",
    "interview_feedback", "evaluation_id"];
  form.elements = Object.fromEntries(fields.map(field => [field, element()]));
  form.elements.status.options = [{value: "applied", text: "Göndərildi"}, {value: "offer", text: "Təklif"}];
  form.elements.evaluation_id = node("#application-evaluation");
  form.reset = () => fields.forEach(field => { form.elements[field].value = ""; });
  form.querySelector = () => node("#submit");
  node("#applications-sort").value = "newest";
  const requests = [];
  const downloads = [];
  vm.runInNewContext(source, {
    document: {
      querySelector: node, createElement: tag => {
        const el = element(tag);
        el.click = () => downloads.push({filename: el.download, data: el.href});
        el.remove = () => {};
        return el;
      },
      body: {appendChild() {}},
    },
    window: {kmT: value => translations[value] ?? value},
    URL: {createObjectURL: blob => blob.parts.join(""), revokeObjectURL() {}},
    Blob: class { constructor(parts) { this.parts = parts; } },
    setTimeout() {}, clearTimeout() {}, confirmUi,
    apiUser: {id: 1},
    Option: class { constructor(text, value) { this.text = text; this.value = value; } },
    FormData: class {
      constructor() { return fields.map(field => [field, form.elements[field].value]); }
    },
    api: async path => path.includes("/api/history") ? evaluations : typeof items === "function" ? items() : items,
    formatDate: date => date,
    sendJson: async (url, data, method) => {
      requests.push({url, data, method});
      return {...record, ...data};
    },
  });
  node("#applications-open").listeners.click();
  await new Promise(resolve => setImmediate(resolve));
  return {node, form, requests, downloads, list: node("#applications-list")};
}

test("tracker keeps the draft when switching or closing is declined", async () => {
  let prompts = 0;
  const {form, list, node} = await setup([record, {...record, id: 8}], {}, [], () => { prompts++; return false; });
  const edit = i => list.children[i].children.at(-1).children.find(el => el.textContent === "Redaktə et").listeners.click();
  edit(0);
  form.elements.notes.value = "Draft";
  edit(1);
  assert.equal(form.elements.notes.value, "Draft");
  let prevented = false;
  node("#applications-modal").listeners.cancel({preventDefault() { prevented = true; }});
  assert.ok(prevented);
  assert.equal(prompts, 2);
});

test("tracker blocks blind writes after list failure and checks duplicates after retry", async () => {
  let failed = true;
  const {node, form, requests} = await setup(() => {
    if (failed) throw Error("Unavailable");
    return [record];
  });
  function submit() {
    form.elements.company.value = record.company;
    form.elements.position.value = record.position;
    form.listeners.submit({preventDefault() {}});
  }
  submit();
  assert.equal(requests.length, 0);
  failed = false;
  node("#applications-retry").listeners.click();
  await new Promise(resolve => setImmediate(resolve));
  submit();
  assert.equal(node("#application-duplicate").hidden, false);
  assert.equal(requests.length, 0);
});

test("tracker searches Azerbaijani names, combines status filters and sorts by application date", async () => {
  const other = {...record, id: 8, company: "Atlas", position: "Developer", applied_date: "2025-12-22", status: "offer"};
  const {node, list} = await setup([record, other]);
  const titles = () => list.children.map(row => row.children[0]?.textContent ?? row.textContent);
  assert.deepEqual(titles(), ["Developer", "Analitik"]);
  node("#applications-sort").value = "oldest";
  node("#applications-sort").listeners.change();
  assert.deepEqual(titles(), ["Analitik", "Developer"]);
  node("#applications-search").value = "inkişaf";
  node("#applications-search").listeners.input();
  assert.deepEqual(titles(), ["Analitik"]);
  node("#applications-filter").value = "offer";
  node("#applications-filter").listeners.change();
  assert.deepEqual(titles(), ["Uyğun müraciət tapılmadı."]);
});

test("tracker edits a saved record and clears an optional date without creating a second record", async () => {
  const {node, form, requests, list} = await setup([record]);
  const edit = () => list.children[0].children[3].children.find(control => control.textContent === "Redaktə et");
  edit().listeners.click();
  assert.equal(form.elements.next_step_date.value, record.next_step_date);
  form.elements.company.value = "Discard";
  node("#application-cancel").listeners.click();
  edit().listeners.click();
  assert.equal(form.elements.company.value, record.company);
  form.elements.company.value = "Yeni şirkət";
  form.elements.next_step_date.value = "";
  form.listeners.submit({preventDefault() {}});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(requests.length, 1);
  assert.equal(requests[0].url, "/api/applications/7");
  assert.equal(requests[0].method, "PATCH");
  assert.equal(requests[0].data.next_step_date, null);
  assert.equal(list.children.length, 1);
  assert.match(list.children[0].children[1].textContent, /Yeni şirkət/);
});

test("tracker exports filtered rows in displayed order and guards formula-like text", async () => {
  const selected = {...record, company: 'İnkişaf, "ASC"', notes: ' =1+1\nİkinci sətir'};
  const older = {...record, id: 9, applied_date: "2024-01-01", notes: "Safe text"};
  const hidden = {...record, id: 8, company: "Atlas", status: "offer"};
  const {node, downloads, requests} = await setup([selected, hidden, older], {Şirkət: "Company", Göndərildi: "Applied"});
  node("#applications-filter").value = "applied";
  node("#applications-filter").listeners.change();
  node("#applications-sort").value = "oldest";
  node("#applications-sort").listeners.change();
  node("#applications-export").listeners.click();
  assert.equal(downloads.length, 1);
  const {filename, data} = downloads[0];
  assert.equal(filename, "karyera-mentoru-applications.csv");
  assert.ok(data.startsWith('\uFEFF"Company",'));
  assert.ok(!data.includes("Atlas"));
  assert.ok(data.indexOf("2024-01-01") < data.indexOf("2025-01-12"));
  assert.ok(data.includes('"İnkişaf, ""ASC"""'));
  assert.ok(data.includes('"Applied"'));
  assert.ok(data.includes('"\' =1+1\nİkinci sətir"'));
  assert.equal(requests.length, 0);
  node("#applications-search").value = "absent";
  node("#applications-search").listeners.input();
  assert.equal(node("#applications-export").disabled, true);
  node("#applications-export").listeners.click();
  assert.equal(downloads.length, 1);
});

test("tracker moves applications between active and archive views", async () => {
  const {node, list, requests} = await setup([record]);
  const action = (name) => list.children[0].children.at(-1).children.find(button => button.textContent === name);
  action("Arxivlə (TEMPORARY)").listeners.click();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(requests[0].url, "/api/applications/7");
  assert.equal(requests[0].method, "PATCH");
  assert.equal(requests[0].data.archived, true);
  assert.match(list.children[0].textContent, /Hələ müraciət yoxdur/);
  node("#applications-archive-view").checked = true;
  node("#applications-archive-view").listeners.change();
  action("Bərpa et (TEMPORARY)").listeners.click();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(requests[1].data.archived, false);
  assert.match(list.children[0].textContent, /Arxivdə müraciət yoxdur/);
  node("#applications-archive-view").checked = false;
  node("#applications-archive-view").listeners.change();
  assert.equal(list.children[0].children[0].textContent, record.position);
});

test("tracker warns for an archived match and requires a fresh explicit override after edits", async () => {
  const archived = {...record, company: "İnkişaf ASC", archived: true};
  const {node, form, requests} = await setup([archived]);
  const submit = (submitter) => form.listeners.submit({preventDefault() {}, submitter});
  const company = form.elements.company;
  company.value = "  İNKİŞAF   ASC  ";
  form.elements.position.value = "ANALİTİK";
  submit(node("#submit"));
  assert.equal(requests.length, 0);
  assert.match(node("#application-duplicate-message").textContent, /arxivdə/);
  assert.equal(node("#application-duplicate").hidden, false);
  company.value = "İnkişaf ASC";
  company.listeners.input();
  assert.equal(node("#application-duplicate").hidden, true);
  submit(node("#application-save-duplicate"));
  assert.equal(requests.length, 0);
  submit(node("#application-save-duplicate"));
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(requests.length, 1);
  assert.equal(requests[0].method, "POST");
});

test("tracker lets someone edit a pre-existing duplicate without re-confirming unchanged names", async () => {
  const {node, form, requests, list} = await setup([record, {...record, id: 8}]);
  list.children[0].children.at(-1).children.find(button => button.textContent === "Redaktə et").listeners.click();
  form.elements.notes.value = "Updated notes";
  form.listeners.submit({preventDefault() {}, submitter: node("#submit")});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(requests.length, 1);
  assert.equal(requests[0].url, "/api/applications/8");
  assert.equal(node("#application-duplicate").hidden, true);
});

test("tracker groups visible applications by status and updates the counts when filtered", async () => {
  const {node} = await setup([record, {...record, id: 8, company: "Atlas", status: "offer"}]);
  const board = node("#applications-board"), stats = node("#applications-summary");
  const counts = () => stats.children.map(entry => entry.children[1].textContent);
  assert.deepEqual(counts(), [2, 1, 1]);
  node("#applications-board-view").checked = true;
  node("#applications-board-view").listeners.change();
  assert.equal(node("#applications-list").hidden, true);
  assert.equal(board.children.length, 2);
  node("#applications-filter").value = "offer";
  node("#applications-filter").listeners.change();
  assert.deepEqual(counts(), [1, 0, 1]);
  assert.equal(board.children.length, 1);
  assert.equal(board.children[0].children[0].textContent, "Təklif");
});

test("tracker sends a numeric link and interview feedback when editing an application", async () => {
  const evaluation = {id: 21, filename: "Demo.pdf", title: "Backend", created_at: "2025-01-01"};
  const {node, form, list, requests} = await setup([record], {}, [evaluation]);
  list.children[0].children.at(-1).children.find(button => button.textContent === "Redaktə et").listeners.click();
  form.elements.evaluation_id.value = "21";
  form.elements.interview_feedback.value = "Bring a portfolio";
  form.listeners.submit({preventDefault() {}, submitter: node("#submit")});
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(requests[0].data.evaluation_id, 21);
  assert.equal(requests[0].data.interview_feedback, "Bring a portfolio");
});
