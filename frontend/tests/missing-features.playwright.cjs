// Run only against a disposable local DB with password login and mock providers.
const assert = require("node:assert/strict");
const { chromium } = require("playwright");
const { randomUUID } = require("node:crypto");
const base = new URL(process.env.KM_BASE_URL);
assert.ok(["127.0.0.1", "localhost"].includes(base.hostname));

async function run(browser) {
  const page = await browser.newPage({baseURL: base.origin, viewport: {width: 1366, height: 768}});
  page.setDefaultTimeout(5000);
  const errors = [];
  await page.addInitScript(() => {
    window.policyViolations = [];
    document.addEventListener("securitypolicyviolation", event => {
      window.policyViolations.push(event.effectiveDirective);
    });
  });
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/*", r => new URL(r.request().url()).origin === base.origin ? r.continue() : r.abort());
  const credentials = {email: randomUUID() + "@example.com", password: randomUUID()};
  async function request(url, data, method = "POST") {
    const response = await page.request.fetch(url, {data, method});
    assert.ok(response.ok(), url + " " + response.status());
  }
  await request("/api/auth/signup", {...credentials, first_name: "Test", last_name: "Demo",
    specialty_id: "cybersecurity", consent: true});
  await request("/api/auth/login", credentials);
  await request("/api/account/preferences", {language: "az", theme: "light", large_text: false,
    reduce_motion: true, onboarding_seen: false}, "PUT");
  for (const position of ["Analyst", "Designer"]) {
    await request("/api/applications", {company: "Example", position});
  }
  await page.goto("/dizayn/#kabinet");
  await page.waitForSelector("html[data-reduce-motion]");
  const kicker = page.locator("#kicker-text");
  const label = await kicker.textContent();
  const open = () => page.click("#applications-open");
  await page.route("**/api/applications?include_archived=true", route => route.fulfill({
    status: 503, json: {detail: "Unavailable"},
  }), {times: 1});
  await open();
  await page.waitForSelector("#applications-retry");
  assert.ok(await page.isDisabled("#application-form .btn-primary"));
  await page.click("#applications-retry");
  const rows = page.locator("#applications-list li");
  await rows.nth(1).waitFor();
  await rows.first().getByText("Redaktə et").click();
  await page.fill("#application-form [name=notes]", "draft");
  page.once("dialog", prompt => prompt.dismiss());
  await rows.nth(1).getByText("Redaktə et").click();
  assert.equal(await page.inputValue("#application-form [name=notes]"), "draft");
  await page.click("#application-cancel");
  page.once("dialog", prompt => prompt.accept());
  await rows.first().getByText("Sil", {exact: true}).click();
  await page.waitForSelector("#application-undo");
  await page.click("#applications-close");
  await open();
  await page.click("#application-undo");
  await rows.nth(1).waitFor();
  await page.click("#applications-close");
  console.log("PASS tracker retry, draft, undo after reopening");

  await page.goto("/dizayn/#cv-yoxla");
  await page.waitForSelector("#usability-onboarding");
  await page.selectOption("#cv-source", "text");
  await page.fill("#cv-paste", "Sample candidate skills: Python Linux networking. ".repeat(10));
  await page.selectOption("#cv-major", "cybersecurity");
  for (const width of [320, 360]) {
    await page.setViewportSize({width, height: 568});
    await page.click(width === 320 ? "[data-lang=ru]" : "[data-lang=en]");
    await page.click("#cv-consent");
    await page.click("#cv-preview-open");
    await page.waitForSelector("#cv-preview-text");
    assert.match(await page.textContent("#cv-preview-text"), /Python/);
    await page.click("#cv-preview-close");
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
  }
  await page.click("[data-lang=az]");
  assert.ok(label);
  for (let sample = 0; sample < 9; sample++) {
    await page.waitForTimeout(500);
    assert.equal(await kicker.textContent(), label);
  }
  console.log("PASS mobile CV preview, consent, reduced motion");
  await page.emulateMedia({media: "print"});
  await page.evaluate(() => {
    document.querySelector("#result").hidden = false;
    document.querySelector("#result-strengths").textContent = "Synthetic print check";
    window.print = () => {};
    document.querySelector("#result-print").click();
  });
  assert.ok(await page.isVisible("#result-strengths"));
  assert.ok((await page.pdf()).length > 1000);
  await page.evaluate(() => window.dispatchEvent(new Event("afterprint")));
  assert.ok(!await page.locator("#result details").evaluate(el => el.open));
  await page.emulateMedia({media: "screen"});
  const printFrame = await page.evaluate(() => {
    let output;
    window.kmPrintDocument("Synthetic private report", doc => {
      const window = doc.defaultView;
      const heading = doc.querySelector("h1");
      output = {title: heading.textContent, color: window.getComputedStyle(doc.body).color};
      window.print = () => window.dispatchEvent(new Event("afterprint"));
    });
    return output;
  });
  assert.deepEqual(printFrame, {title: "Synthetic private report", color: "rgb(17, 17, 17)"});
  await page.setViewportSize({width: 1366, height: 768});
  await page.evaluate(() => {
    currentAnalysis = {api: true, id: "123", planDays: 7};
    apiRoadmaps.set("123", {generated: true, roadmap: [], completed_task_ids: [], workspace: {
      revision: 0, resources: [], tasks: [{id: "foundation-0", title: "Practice", details: "", day: 1,
        minutes: 30, note: "Existing"}],
    }});
    document.querySelector("#roadmap-workspace-open").click();
  });
  const task = "#roadmap-task-form [name=task]";
  const note = "#roadmap-task-form [name=note]";
  await page.selectOption(task, "foundation-0");
  await page.fill(note, "Private draft");
  page.once("dialog", prompt => prompt.dismiss());
  await page.selectOption(task, "");
  assert.equal(await page.inputValue(note), "Private draft");
  assert.equal(await page.inputValue(task), "foundation-0");
  assert.equal(page.listenerCount("dialog"), 0);
  page.once("dialog", prompt => prompt.accept());
  await page.click("#roadmap-workspace [data-roadmap-close]");
  await page.waitForFunction(() => document.querySelector("#roadmap-task-form [name=note]").value === "");
  await page.goto("/dizayn/#kabinet");
  await request("/api/mentor/conversations", {title: "Private test title"});
  await page.click("#chat-fab");
  await page.click("#mentor-library-open");
  await page.getByText("Private test title", {exact: true}).waitFor();
  await page.click("#mentor-library-close");
  await page.click("#chat-close");
  await page.evaluate(() => {
    document.querySelector("#result-summary").textContent = "Synthetic private CV summary";
    document.querySelector("#result-explanations").textContent = "Synthetic private feedback";
  });
  await page.click("#cabinet-logout");
  await page.waitForSelector("#kabinet", {state: "hidden"});
  assert.equal(await page.textContent("#mentor-conversations"), "");
  assert.equal(await page.textContent("#result-summary"), "");
  assert.equal(await page.textContent("#result-explanations"), "");
  assert.equal(await page.locator("#km-card-img").getAttribute("src"), null);
  assert.equal(await page.inputValue("#mentor-rename input"), "");
  assert.deepEqual(errors, []);
  assert.deepEqual(await page.evaluate(() => window.policyViolations), []);
  console.log("PASS print restoration, roadmap draft protection and mentor logout cleanup");
}

(async () => {
  const browser = await chromium.launch({executablePath: process.env.CHROMIUM_PATH});
  try { await run(browser); } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
