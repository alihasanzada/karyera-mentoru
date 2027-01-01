// Isolated static layout smoke test; never contacts real credentials or providers.
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const base = new URL(process.env.KM_BASE_URL || "http://127.0.0.1:8765");
assert.ok(["127.0.0.1", "localhost"].includes(base.hostname));
(async () => {
  const browser = await chromium.launch({executablePath: process.env.CHROMIUM_PATH});
  try {
    for (const viewport of [{width:320,height:568},{width:390,height:844},{width:1366,height:768}]) {
      const page = await browser.newPage({viewport, reducedMotion:"reduce"});
      await page.route("**/*", route => {
        const url = new URL(route.request().url());
        return url.origin === base.origin || url.protocol === "data:" ? route.continue() : route.abort();
      });
      await page.goto(new URL("/dizayn/", base).href);
      await page.waitForFunction(() => !!document.querySelector('link[href*="workspace-ui.css"]').sheet);
      const ids = await page.locator("dialog.workspace-modal").evaluateAll(items => items.map(item => item.id));
      assert.equal(ids.length, 18);
      for (const theme of ["light","dark"]) {
        await page.evaluate(theme => { document.documentElement.dataset.theme = theme; }, theme);
        for (const id of ids) {
          const bounds = await page.evaluate(id => {
            const dialog = document.getElementById(id);
            dialog.showModal();
            dialog.querySelectorAll("details:not([hidden])").forEach(item => { item.open = true; });
            const r = dialog.getBoundingClientRect();
            const header = dialog.querySelector(".modal-head");
            const close = header.querySelector(".modal-close").getBoundingClientRect();
            const hidden = Array.from(dialog.querySelectorAll("[hidden]")).filter(node => getComputedStyle(node).display !== "none");
            const result = {left:r.left,right:r.right,width:innerWidth,height:r.height,viewport:innerHeight,
              scrollWidth:dialog.scrollWidth,clientWidth:dialog.clientWidth,closeWidth:close.width,
              hiddenCount:hidden.length, title:header.innerText, border:getComputedStyle(dialog).borderTopLeftRadius};
            dialog.close();
            return result;
          }, id);
          assert.ok(bounds.left >= -1 && bounds.right <= bounds.width + 1, id + " " + JSON.stringify(bounds));
          assert.ok(bounds.height <= bounds.viewport, id + " exceeds viewport");
          assert.ok(bounds.scrollWidth <= bounds.clientWidth + 1, id + " horizontal overflow: " + JSON.stringify(bounds));
          assert.ok(bounds.closeWidth >= 44, id + " close button too small");
          assert.equal(bounds.hiddenCount, 0, id + " hidden control unexpectedly visible");
          assert.doesNotMatch(bounds.title, /temporary/i);
          assert.ok(parseInt(bounds.border) >= 14, id + " workspace style missing");
        }
        console.log("PASS", viewport.width + "x" + viewport.height, theme, ids.length + " dialogs");
      }
      await page.close();
    }
  } finally { await browser.close(); }
})().catch(error => { console.error(error); process.exitCode = 1; });
