// Run against a checkout of gh-pages. Serve only its tracked web assets in memory.
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const { chromium } = require("playwright");

const base = "https://kaylia-builder.github.io/guixu/";
const root = process.argv[2] || "../guixu-pages";
const output = process.env.GUIXU_OUTPUT || ".guixu/public-release/tests";
const cases = ["core", "usdc", "weth-limited", "weth-unlimited", "erc721", "erc1155", "bayc"];

async function run(browser, width) {
  const page = await browser.newPage({
    viewport: { width, height: 844 },
    permissions: ["clipboard-read", "clipboard-write"],
  });
  const errors = [];
  page.setDefaultTimeout(6000);
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("console", (msg) => {
    if (msg.type() === "error" && !msg.text().includes("503")) errors.push(msg.text());
  });
  await page.route("**/*", async route => {
    const request = route.request();
    const url = request.url();
    if (request.method() !== "GET" || !url.startsWith(base) || url.includes("/api/")) {
      errors.push("Unexpected network request");
      return route.abort();
    }
    const file = url.slice(base.length);
    if (!/^(beta|assets)\/[a-z0-9./-]*$/.test(file) || file.includes("..")) {
      errors.push("Unexpected file " + file);
      return route.abort();
    }
    return route.fulfill({ path: path.join(root, file, file.endsWith("/") ? "index.html" : "") });
  });
  const checkFit = async () => {
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width);
  };
  const read = async () => JSON.parse(await page.textContent("#record pre"));
  const loaded = () => page.waitForSelector("#output:visible");
  const download = async (id, name) => {
    const wait = page.waitForEvent("download");
    await page.click("#" + id);
    const file = path.join(output, name + "-" + width + "." + id);
    await (await wait).saveAs(file);
    return fs.readFile(file, "utf8");
  };
  await page.goto(base + "beta/");
  await loaded();
  const account = await read();
  assert.equal(account.status, "SUCCESS");
  assert.equal(account.source, "PUBLIC_ARCHIVE");
  assert.equal(account.block, 26679832);
  assert.ok(!/0x[\da-f]{40}(?![\da-f])|accountProof|balance_?wei/i.test(JSON.stringify(account)));
  await checkFit();
  await page.screenshot({ path: path.join(output, "first-" + width + ".png") });
  assert.deepEqual(JSON.parse(await download("json", "account")), account);
  const accountHTML = await download("html", "account");
  assert.doesNotMatch(accountHTML, /<script|<link/i);
  for (const id of cases) {
    await page.selectOption("#sample", id);
    await loaded();
    const before = await read();
    assert.equal(before.sample, id);
    assert.ok(!before.migration);
    await checkFit();
    await page.click("#result");
    const after = await read();
    assert.equal(after.sample, id);
    assert.equal(after.hash, before.hash);
    assert.equal(after.migration.status, "SUCCESS");
    await checkFit();
    await page.click("#read");
    assert.deepEqual(await read(), before);
  }
  await page.click("#result");
  await page.click("#share");
  const link = await page.evaluate(() => navigator.clipboard.readText());
  assert.equal(link, base + "beta/#bayc/result");
  await page.reload();
  await loaded();
  const restored = await read();
  assert.equal(restored.sample, "bayc");
  assert.equal(restored.migration.status, "SUCCESS");
  await page.click("#copyFeedback");
  assert.ok((await page.evaluate(() => navigator.clipboard.readText())).includes(link));
  const html = await download("html", "asset");
  const offline = await browser.newPage({ offline: true, viewport: { width, height: 844 } });
  for (const [source, expected] of [[accountHTML, account], [html, restored]]) {
    await offline.setContent(source);
    assert.deepEqual(JSON.parse(await offline.textContent("#record pre")), expected);
    assert.equal(await offline.evaluate(() => document.documentElement.scrollWidth), width);
  }
  await offline.close();
  await page.route("**/data/core.json", r => r.fulfill({ status: 503 }), { times: 1 });
  await page.selectOption("#sample", "core");
  await page.waitForSelector("#retry");
  assert.ok(await page.isHidden("#output"));
  await page.click("#retry");
  await loaded();
  assert.equal((await read()).sample, "core");
  assert.deepEqual(errors, []);
  await page.close();
  console.log("PASS", width, "8 public examples, views, exports, share, restore, retry");
}

(async () => {
  await fs.mkdir(output, { recursive: true });
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM });
  try {
    for (const width of [390, 1200, 320]) await run(browser, width);
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
