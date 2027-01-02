"use strict";
// Mainnet identity checks for a contract with non-empty storage and a fresh random address.
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const { randomBytes } = require("node:crypto");
const fs = require("node:fs/promises");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM });
  const out = path.join(process.env.GUIXU_OUTPUT || ".guixu/acceptance", "types");
  await fs.mkdir(out, { recursive: true });
  const page = await browser.newPage({ viewport: { width: 390, height: 844 }, reducedMotion: "reduce" });
  const posts = [];
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("request", (r) => {
    if (r.method() === "POST") posts.push(new URL(r.url()).pathname);
  });
  async function lookup(address) {
    await page.fill("#publicAddress", address);
    assert.ok(await page.isHidden("#statement"));
    assert.equal(await page.innerText("#statementBody"), "");
    assert.ok(!(await page.isChecked("#rpcConsent")));
    await page.check("#rpcConsent");
    await page.click("#readBtn");
    await page.waitForFunction(() => !document.getElementById("readBtn").disabled, null, {
      timeout: 95000,
    });
    assert.ok(await page.isHidden("#conditional"));
    console.log("Read", await page.innerText("#readStatus"));
  }
  try {
    await page.goto("http://127.0.0.1:8788/");
    await page.click("#assetMode");
    const contract = "0x6b175474e89094c44da98b954eedeac495271d0f";
    await lookup(contract);
    assert.ok(await page.isVisible("#statement"), "missing verified contract identity");
    assert.match(await page.innerText("#statementBody"), /合约账户/);
    assert.match(await page.innerText("#statementBody"), /暂不支持迁移/);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390);
    const doc = JSON.parse(await page.locator("#statementBody pre").textContent());
    assert.equal(doc.address, contract);
    assert.equal(doc.source, "MAINNET");
    assert.equal(doc.review.overview.mode, "ACCOUNT_ONLY");
    assert.equal(doc.review.overview.activeGrants, null);
    assert.ok(!doc.sandbox && !doc.snapshot && !doc.migration);
    const event = page.waitForEvent("download");
    await page.click("#reportHtml");
    const html = path.join(out, "contract.html");
    await (await event).saveAs(html);
    const offline = await browser.newPage({ offline: true, viewport: { width: 320, height: 720 } });
    await offline.goto(pathToFileURL(html).href);
    assert.equal(await offline.evaluate(() => document.documentElement.scrollWidth), 320);
    assert.deepEqual(JSON.parse(await offline.locator("#statementBody pre").textContent()), doc);
    await offline.close();
    await page.screenshot({ path: path.join(out, "contract.png"), fullPage: true });
    await lookup("0x" + randomBytes(20).toString("hex"));
    assert.match(await page.innerText("#readStatus"), /未找到此账户/);
    assert.ok(await page.isHidden("#statement"));
    assert.ok(await page.isHidden("#reportHtml"));
    assert.ok(!(await page.content()).includes(contract));
    assert.deepEqual(posts, ["/api/sandbox", "/api/sandbox"]);
    await page.click("#clearBtn");
    await page.click("#clearNow");
    await page.waitForSelector("#clearSuccess");
    assert.deepEqual(errors, []);
    console.log("PASS", doc.block, "verified contract identity and absent account");
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
