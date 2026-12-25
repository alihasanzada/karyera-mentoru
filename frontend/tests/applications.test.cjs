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
    tag, children: [], listeners: {}, value: "", textContent: "",
    append(...nodes) { this.children.push(...nodes); },
    replaceChildren(...nodes) { this.children = nodes; },
    addEventListener(name, listener) { this.listeners[name] = listener; },
    setAttribute() {}, focus() {},
    showModal() { this.open = true; },
  };
}

async function setup(items) {
  const nodes = new Map();
  const node = (id) => {
    if (!nodes.has(id)) nodes.set(id, element());
    return nodes.get(id);
  };
  const form = node("#application-form");
  const fields = ["company", "position", "status", "applied_date", "next_step", "next_step_date", "notes"];
  form.elements = Object.fromEntries(fields.map(field => [field, element()]));
  form.elements.status.options = [{value: "applied", text: "Göndərildi"}, {value: "offer", text: "Təklif"}];
  form.reset = () => fields.forEach(field => { form.elements[field].value = ""; });
  form.querySelector = () => node("#submit");
  node("#applications-sort").value = "newest";
  const requests = [];
  vm.runInNewContext(source, {
    document: { querySelector: node, createElement: element }, apiUser: {id: 1},
    Option: class { constructor(text, value) { this.text = text; this.value = value; } },
    FormData: class {
      constructor() { return fields.map(field => [field, form.elements[field].value]); }
    },
    api: async () => items,
    sendJson: async (url, data, method) => {
      requests.push({url, data, method});
      return {...record, ...data};
    },
  });
  node("#applications-open").listeners.click();
  await new Promise(resolve => setImmediate(resolve));
  return {node, form, requests, list: node("#applications-list")};
}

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
