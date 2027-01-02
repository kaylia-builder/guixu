"use strict";
// Explicit live check. Uses a public exchange address outside the bundled archives.
// Never accept an operator's personal address from the command line or environment.
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

(async () => {
  const origin = "http://127.0.0.1:8788";
  const address = "0xF977814e90dA44bFA03b6295A0616a897441aceC";
  const output = path.join(process.env.GUIXU_OUTPUT || ".guixu/acceptance", "wallet");
  await fs.mkdir(output, { recursive: true });
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM });
  const page = await browser.newPage({
    viewport: { width: 1280, height: 900 },
    reducedMotion: "reduce",
  });
  const errors = [],
    posts = [];
  let submitted = 0;
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("request", (r) => {
    const url = new URL(r.url());
    if (url.origin !== origin || url.search || url.pathname.includes("0x")) errors.push(url.pathname);
    if (r.method() === "POST") posts.push(url.pathname);
    if (url.pathname === "/api/sandbox") {
      submitted++;
      assert.equal(r.headers()["x-public-address"].toLowerCase(), address.toLowerCase());
      assert.equal(r.headers()["x-guixu-consent"], "rpc");
      assert.equal(r.headers()["x-guixu-assets"], "extended");
      assert.equal(r.headers()["x-guixu-provider"], "drpc");
      assert.ok(!r.headers()["x-guixu-sample"]);
    }
  });
  async function screenshot(name) {
    await page.screenshot({ path: path.join(output, name + ".png"), fullPage: true });
  }
  async function report(stage) {
    assert.ok(await page.isVisible("#statementBody"));
    for (const [button, ext] of [
      ["evidence", "json"],
      ["reportHtml", "html"],
    ]) {
      const pending = page.waitForEvent("download");
      await page.click("#" + button);
      await (await pending).saveAs(path.join(output, stage + "." + ext));
    }
    const doc = JSON.parse(await fs.readFile(path.join(output, stage + ".json"), "utf8"));
    assert.equal(doc.address, address.toLowerCase());
    assert.equal(doc.provider, "dRPC");
    assert.equal(doc.source, "MAINNET");
    assert.equal(doc.executionHost, "LOCAL_PREVIEW");
    assert.ok(!doc.sample && !doc.snapshot);
    assert.equal(doc.checks.length, 8);
    assert.equal(doc.inventory.status, "SCOPED");
    assert.equal(doc.inventory.scan.lastBlock, doc.block);
    assert.ok(doc.inventory.verified.length <= 6);
    assert.equal(await page.locator(".gx-summary code").first().textContent(), doc.address);
    const offline = await browser.newPage({ offline: true, viewport: { width: 390, height: 844 } });
    await offline.goto(pathToFileURL(path.join(output, stage + ".html")).href);
    assert.deepEqual(JSON.parse(await offline.locator("#statementBody pre").textContent()), doc);
    assert.equal(await offline.evaluate(() => document.documentElement.scrollWidth), 390);
    await offline.close();
    await screenshot(stage);
    return doc;
  }
  try {
    await page.goto(origin);
    await page.click("#assetMode");
    for (const width of [320, 390, 768, 1280]) {
      await page.setViewportSize({ width, height: width === 320 ? 720 : width === 390 ? 844 : 900 });
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width);
      assert.ok(await page.isVisible("#publicAddress"));
      assert.ok(await page.isHidden("#sample"));
      assert.equal(await page.inputValue("#publicAddress"), "");
      assert.ok(
        await page
          .locator("#publicAddress")
          .evaluate((el) => el.getBoundingClientRect().bottom < innerHeight),
      );
      await screenshot("home-" + width);
    }
    await page.fill("#publicAddress", "0x" + "11".repeat(32));
    await page.click("#readBtn");
    assert.match(await page.innerText("#readStatus"), /未向节点发送/);
    await page.fill("#publicAddress", address);
    await page.click("#readBtn");
    assert.match(await page.innerText("#readStatus"), /确认/);
    assert.deepEqual(posts, []);
    await page.check("#rpcConsent");
    const start = Date.now();
    const sent = page.waitForResponse("**/api/sandbox");
    await page.click("#readBtn");
    assert.equal((await sent).status(), 202);
    console.log("Submitted to preview", new Date().toISOString());
    await page.waitForFunction(
      () =>
        document.getElementById("readStatus").textContent.includes("已核实") ||
        !document.getElementById("readBtn").disabled,
      null,
      { timeout: 100000 },
    );
    const early = await page.innerText("#readStatus");
    assert.match(early, /已核实.*普通账户候选.*#\d+.*ETH/, early);
    assert.ok(await page.isHidden("#statement"));
    console.log("First account details", (Date.now() - start) / 1000);
    await screenshot("progress");
    await page.waitForFunction(() => !document.getElementById("readBtn").disabled, null, {
      timeout: 490000,
    });
    console.log("Read", (Date.now() - start) / 1000, await page.innerText("#readStatus"));
    assert.ok(await page.isVisible("#conditional"), await page.innerText("#readStatus"));
    assert.ok(await page.isDisabled("#simulate"));
    assert.ok(!(await page.isChecked("#rpcConsent")));
    const snapshot = await report("snapshot");
    assert.ok(early.includes("#" + snapshot.block));
    assert.ok(early.includes(snapshot.eth + " ETH"));
    await page.check("#assume");
    await page.click("#simulate");
    await page.waitForFunction(() => !document.getElementById("assume").disabled, null, {
      timeout: 190000,
    });
    console.log("Rehearsal", (Date.now() - start) / 1000, await page.innerText("#simulation"));
    const result = await report("rehearsal");
    for (const key of ["address", "block", "hash", "provider", "mainnetRoot", "localRoot"])
      assert.equal(snapshot[key], result[key]);
    assert.equal(result.initial.balance_wei, snapshot.balanceWei);
    assert.equal(result.initial.nonce, snapshot.nonce);
    assert.equal(result.executionChain, 31337);
    assert.equal(result.migration.status, "SUCCESS");
    assert.equal(result.rollback.status, "FRAME_GAS_LIMIT_REACHED");
    assert.deepEqual(result.rollback.before.storage, result.rollback.after.storage);
    assert.equal(result.rollback.before.code, result.rollback.after.code);
    assert.equal(result.small_probe.receiver_delta_wei, "10000000000000");
    assert.equal(result.native_probe.receiver_delta_wei, "10000000000000000");
    assert.equal(result.assetResults.length, snapshot.inventory.verified.length);
    assert.equal(submitted, 1);
    assert.deepEqual(posts, ["/api/sandbox", "/api/conditional"]);
    await page.fill("#publicAddress", "0x" + "22".repeat(20));
    assert.ok(await page.isHidden("#statement"));
    assert.ok(await page.isHidden("#conditional"));
    assert.ok(await page.isHidden("#evidence"));
    assert.equal(await page.innerText("#statementBody"), "");
    assert.ok(!(await page.isChecked("#rpcConsent")));
    await page.click("#clearBtn");
    await page.click("#clearNow");
    await page.waitForSelector("#clearSuccess");
    assert.equal(await page.inputValue("#publicAddress"), "");
    assert.ok(!(await page.content()).includes(address.toLowerCase()));
    assert.deepEqual(errors, []);
    console.log(
      "PASS wallet",
      result.block,
      result.hash,
      result.assetResults.map((a) => [a.item.symbol, a.status]),
      posts,
    );
  } catch (e) {
    console.error(
      "Page status",
      await page.innerText("#readStatus"),
      await page.innerText("#simulation"),
    );
    await screenshot("failed");
    throw e;
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
