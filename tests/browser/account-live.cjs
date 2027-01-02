"use strict";
// Explicit mainnet smoke test. Only the repo's public exchange, DAI and a random address.
const assert = require("node:assert/strict");
const { randomBytes } = require("node:crypto");
const { chromium } = require("playwright");
const path = require("node:path");
const fs = require("node:fs/promises");
const { pathToFileURL } = require("node:url");
const origin = "http://127.0.0.1:" + Number(process.env.GUIXU_PORT || 8788);
const out = path.join(process.env.GUIXU_OUTPUT || ".guixu/acceptance", "account-live");
const exchange = "0xf977814e90da44bfa03b6295a0616a897441acec";
const dai = "0x6b175474e89094c44da98b954eedeac495271d0f";

(async () => {
  await fs.mkdir(out, { recursive: true });
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM });
  const page = await browser.newPage({ viewport: { width: 390, height: 844 }, reducedMotion: "reduce" });
  let active;
  const requests = [],
    errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("request", (req) => {
    const url = new URL(req.url());
    if (url.origin !== origin || url.search || url.pathname.includes("0x")) errors.push(req.url());
    if (req.method() === "POST") {
      requests.push(url.pathname);
      if (url.pathname === "/api/rehearsal") {
        assert.equal(req.headers()["x-public-address"], active);
        assert.equal(req.headers()["x-guixu-provider"], "drpc");
        assert.equal(req.headers()["x-guixu-consent"], "rpc");
        assert.equal(req.headers()["x-assume-authorization"], "yes");
        assert.ok(!req.headers()["x-guixu-assets"]);
      }
    }
  });
  async function read(address, name) {
    active = address;
    await page.fill("#publicAddress", address);
    assert.ok((await page.isHidden("#statement")) && !(await page.isChecked("#rpcConsent")));
    const sent = requests.length;
    await page.click("#readBtn");
    assert.equal(requests.length, sent);
    await page.check("#rpcConsent");
    const start = Date.now();
    const response = page.waitForResponse("**/api/rehearsal");
    await page.click("#readBtn");
    assert.equal((await response).status(), 202);
    await page.waitForFunction(() => !document.querySelector("#readBtn").disabled, null, {
      timeout: 210000,
    });
    assert.ok(await page.isVisible("#statement"), await page.innerText("#readStatus"));
    assert.equal(requests.length, sent + 1);
    const article = page.locator("#statementBody");
    const report = JSON.parse(await article.locator("pre").textContent());
    assert.ok(!JSON.stringify(report).includes(address));
    assert.equal(report.address, address.slice(0, 6) + "…" + address.slice(-4));
    assert.equal(report.provider, "dRPC");
    assert.equal(report.source, "MAINNET");
    assert.equal(report.sections.length, 6);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390);
    await page.screenshot({ path: path.join(out, name + ".png"), fullPage: true });
    console.log(name, report.status, report.block, report.conclusion, (Date.now() - start) / 1000, "s");
    return report;
  }
  try {
    await page.goto(origin);
    assert.equal(await page.getAttribute("html", "data-host"), "preview");
    const report = await read(exchange, "exchange");
    assert.equal(report.status, "SUCCESS");
    assert.equal(report.original.migration.status, "SUCCESS");
    assert.equal(report.original.rollback.restored, true);
    assert.equal(report.original.small_probe.received_wei, "10000000000000");
    assert.equal(report.original.native_probe.received_wei, "10000000000000000");
    assert.equal(report.proof.accounts, 1);
    assert.equal(report.proof.slots, 0);
    assert.deepEqual(report.funded, {});
    const file = page.waitForEvent("download");
    await page.click("#reportHtml");
    const dest = path.join(out, "report.html");
    await (await file).saveAs(dest);
    const offline = await browser.newPage({ offline: true });
    await offline.goto(pathToFileURL(dest).href);
    assert.deepEqual(JSON.parse(await offline.locator("#statementBody pre").textContent()), report);
    await offline.close();
    const contract = await read(dai, "contract");
    assert.equal(contract.status, "UNKNOWN");
    assert.equal(contract.kind, "合约账户");
    assert.deepEqual(contract.original, {});
    const absent = await read("0x" + randomBytes(20).toString("hex"), "absent");
    assert.equal(absent.status, "UNKNOWN");
    assert.match(absent.conclusion, /未找到/);
    await page.click("#clearBtn");
    await page.click("#clearNow");
    await page.waitForSelector("#clearSuccess");
    assert.deepEqual(requests, ["/api/rehearsal", "/api/rehearsal", "/api/rehearsal", "/api/clear"]);
    assert.deepEqual(errors, []);
    console.log("PASS mainnet through local preview");
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
