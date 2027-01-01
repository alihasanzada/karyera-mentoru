// Optional browser regression check: start a local app, then run:
// KM_BASE_URL=http://127.0.0.1:8000 node frontend/tests/mobile-layout.playwright.cjs
// Requires Playwright + Chromium (CHROMIUM_PATH can override its executable).
const assert = require("node:assert/strict");
const { chromium } = require("playwright");

const base = new URL(process.env.KM_BASE_URL || "http://127.0.0.1:8000");
if (!["localhost", "127.0.0.1", "[::1]"].includes(base.hostname)) {
  throw new Error("Use an isolated local test server.");
}
const widths = [[320, 568], [360, 800], [390, 844], [412, 915],
  [480, 800], [481, 800], [568, 320], [768, 1024], [1366, 768]];

async function fit(page, selector) {
  const result = await page.locator(selector).evaluate((element) => {
    const box = element.getBoundingClientRect();
    const width = document.documentElement.clientWidth;
    const offenders = document.documentElement.scrollWidth > width + 1
      ? Array.from(document.querySelectorAll("body *")).map(el => {
        const rect = el.getBoundingClientRect();
        return {tag:el.tagName,id:el.id,cls:String(el.className).slice(0,100),left:Math.round(rect.left),right:Math.round(rect.right),text:(el.textContent||"").trim().slice(0,70)};
      }).filter(e => e.right > width + 1 && e.left < width).slice(0,18) : [];
    return { left: box.left, right: box.right, width,
      scrollWidth: document.documentElement.scrollWidth, offenders };
  });
  assert.ok(result.scrollWidth <= result.width + 1, JSON.stringify(result));
  assert.ok(result.left >= -1 && result.right <= result.width + 1, JSON.stringify(result));
}

async function run(width, height) {
  const browser = await chromium.launch({
    ...(process.env.CHROMIUM_PATH ? { executablePath: process.env.CHROMIUM_PATH } : {}),
    args: (process.env.CHROMIUM_ARGS || "").split(" ").filter(Boolean)
  });
  try {
    const mobile = width < 1200;
    const context = await browser.newContext({
      viewport: { width, height }, isMobile: mobile, hasTouch: mobile,
      reducedMotion: "reduce", deviceScaleFactor: 1,
    });
    const page = await context.newPage();
    page.setDefaultTimeout(10000);
    const pageErrors = [];
    page.on("pageerror", error => pageErrors.push(error.message));
    await page.route("**/*", (route) => {
      const url = new URL(route.request().url());
      return url.origin === base.origin || url.protocol === "data:"
        ? route.continue() : route.abort();
    });
    if (process.env.KM_MOCK_API === "1") {
      await page.route("**/api/**", route => {
        const path = new URL(route.request().url()).pathname;
        if (path === "/api/match/fields") return route.fulfill({json: [
          {id:"frontend",name:"Frontend",group:"IT"},
          {id:"finance",name:"Maliyyə",group:"Business"},
          {id:"cybersecurity",name:"Kibertəhlükəsizlik",group:"IT"}
        ]});
        return route.fulfill({status:401,json:{detail:"Hesabına daxil ol."}});
      });
    }
    await page.goto(new URL("/dizayn/", base).href);
    await page.waitForFunction(() => document.querySelector("#cv-major").options.length > 2);
    const activate = (selector) => mobile ? page.locator(selector).tap() : page.locator(selector).click();

    // All language switches and theme button must remain visible and operable.
    for (const lang of ["en", "ru", "az"]) {
      await activate(`[data-lang="${lang}"]`);
      await page.waitForFunction((lang) => document.documentElement.lang === lang, lang);
      await fit(page, ".header-tools");
      await fit(page, ".site-header .logo");
    }
    await page.locator('[data-billing="year"]').scrollIntoViewIfNeeded();
    await activate('[data-billing="year"]');
    assert.equal(await page.locator("#premium-amount").textContent(),"190");
    await fit(page, ".billing-switch");
    await activate('[data-billing="month"]');
    assert.equal(await page.locator("#premium-amount").textContent(),"19");
    const previousTheme = await page.locator("html").getAttribute("data-theme");
    await activate(".theme-toggle");
    assert.notEqual(await page.locator("html").getAttribute("data-theme"), previousTheme);
    await activate(".theme-toggle");

    if (mobile) {
      await activate(".menu-toggle");
      assert.equal(await page.locator(".menu-toggle").getAttribute("aria-expanded"), "true");
      await page.locator("#main-nav").waitFor({ state: "visible" });
    }
    await activate("#login-btn");
    await page.locator("#auth-modal").waitFor({ state: "visible" });
    await fit(page, "#auth-modal");
    await activate("#auth-close");

    // Use an actual tap, not a forced event, to detect hit-testing regressions.
    await fit(page, "#chat-fab");
    await activate("#chat-fab");
    await page.locator("#chat-panel").waitFor({ state: "visible" });
    await fit(page, "#chat-panel");
    await page.locator("#chat-input").fill("axmaq");
    await activate(".chat-send");
    const lastBotMessage = page.locator("#chat-log .msg-bot").last();
    await page.waitForFunction(() => Array.from(document.querySelectorAll("#chat-log .msg-bot")).some(el => el.innerText.includes("təhqir və söyüş olmadan")));
    assert.match(await lastBotMessage.innerText(), /təhqir və söyüş olmadan/);
    assert.equal(await page.locator(".chat-send").isEnabled(), true);
    assert.equal(await page.locator("#chat-panel").isVisible(), true);
    await page.locator("#chat-input").fill("Salam");
    await activate(".chat-send");
    assert.doesNotMatch(await lastBotMessage.innerText(), /təhqir və söyüş olmadan/);
    assert.equal(await page.locator("#chat-panel").isVisible(), true);
    await activate("#chat-full");
    await fit(page, "#chat-panel");
    await activate("#chat-close");
    await page.locator("#chat-panel").waitFor({ state: "hidden" });
    assert.deepEqual(pageErrors, [], "Unexpected browser JavaScript errors");
    console.log(`PASS ${width}×${height}: layout, AZ/EN/RU, theme, login, chat`);
    await context.close();
  } finally {
    await browser.close();
  }
}

(async () => {
  for (const [width, height] of widths) await run(width, height);
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
