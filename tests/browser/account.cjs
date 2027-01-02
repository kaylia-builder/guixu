"use strict";
// One submission per address, even through a reload. No live RPC in this suite.
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

(async () => {
  const origin = process.env.GUIXU_TEST_ORIGIN;
  const out = path.join(process.env.GUIXU_OUTPUT || ".guixu/acceptance", "account");
  await fs.mkdir(out, { recursive: true });
  const b = await chromium.launch({ executablePath: process.env.CHROMIUM });
  const page = await b.newPage({ viewport: { width: 1280, height: 900 }, reducedMotion: "reduce" });
  const addr = "0xdb52809d12f9200f767dcc77520e04190bfa68b5";
  const errors = [],
    posts = [],
    rawReads = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("request", (req) => {
    const url = new URL(req.url());
    if (url.origin !== origin || url.search || url.pathname.includes("0x")) errors.push(req.url());
    if (req.method() === "POST") posts.push(url.pathname);
    const h = req.headers();
    if (url.pathname === "/api/rehearsal") {
      assert.equal(h["x-public-address"], addr);
      assert.equal(h["x-guixu-consent"], "rpc");
      assert.equal(h["x-assume-authorization"], "yes");
      assert.equal(h["x-guixu-provider"], "drpc");
      assert.ok(!h["x-guixu-sample"] && !h["x-guixu-assets"]);
    } else if (h["x-public-address"]) errors.push("leaked address");
    if (url.pathname === "/api/evidence") rawReads.push(url.pathname);
  });
  async function capture(label, width) {
    await page.setViewportSize({ width, height: width < 500 ? 844 : 900 });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width, label);
    await page.screenshot({ path: path.join(out, label + "-" + width + ".png"), fullPage: true });
  }
  async function download(id, name) {
    const done = page.waitForEvent("download");
    await page.click("#" + id);
    const file = await done;
    assert.ok(!file.suggestedFilename().includes(addr));
    const dest = path.join(out, name);
    await file.saveAs(dest);
    return fs.readFile(dest, "utf8");
  }
  async function stored() {
    return page.evaluate(() => JSON.stringify(sessionStorage) + JSON.stringify(localStorage));
  }
  function checkPortable(files, report) {
    const original = 3949514659538565n;
    const funded = BigInt(report.original.migration.gas_budget_wei) +
      BigInt(report.original.native_probe.gas_budget_wei) + 10000000000000000n;
    for (const file of files) {
      for (const value of [addr, original, funded, funded - original])
        assert.ok(!file.includes(String(value)), "private value in portable report");
      assert.doesNotMatch(file, /accountProof|balance_wei|added_wei|USDC|<script|x-guixu|fullEvidence/i);
    }
  }
  try {
    await page.goto(origin);
    assert.ok(await page.isHidden("#discover"), "default is account-only");
    assert.ok(await page.isVisible("#rpcConsent"));
    assert.ok(!(await page.isChecked("#rpcConsent")));
    await capture("home", 1280);
    await capture("home", 390);
    await page.fill("#publicAddress", addr);
    await page.click("#readBtn");
    assert.match(await page.innerText("#readStatus"), /确认/);
    assert.deepEqual(posts, []);
    await page.check("#rpcConsent");
    const started = page.waitForResponse("**/api/rehearsal", { timeout: 6000 });
    await page.click("#readBtn");
    assert.equal((await started).status(), 202);
    assert.ok(!(await stored()).includes(addr));
    const resumed = page.waitForRequest("**/api/outcome", { timeout: 8000 });
    await page.reload();
    await resumed;
    await page.waitForSelector("#statement", { timeout: 60000 });
    assert.deepEqual(posts, ["/api/rehearsal"]);
    assert.equal(await page.inputValue("#publicAddress"), addr);
    assert.ok(!(await page.isChecked("#rpcConsent")));
    assert.ok((await page.isHidden("#conditional")) && (await page.isHidden("#factDetails")));
    assert.ok(!(await stored()).includes(addr));
    const content = page.locator("#statementBody");
    assert.equal(await content.locator("table").count(), 6);
    assert.equal(await content.locator("table:visible").count(), 5);
    const text = await content.innerText();
    assert.match(text, /🟢 条件迁移成功/);
    const summary = await content.locator(".gx-lead").innerText();
    assert.match(summary, /原余额.*0\.00001 ETH 已到账/);
    assert.match(summary, /0\.01 ETH 因本金不足，仅在补充测试资金的独立副本上到账/);
    assert.match(summary, /真实钱包授权和应用兼容性尚未验证/);
    assert.match(text, /已委托状态.*手续费.*交易序号/);
    assert.match(text, /余额不足/);
    assert.match(text, /0.00024035 ETH/);
    assert.match(text, /尚未验证/);
    assert.doesNotMatch(text, /EIP-7851|USDC|0xdb52809d|快照余额\s*\d/);
    await page.emulateMedia({ media: "print" });
    assert.ok(
      await page.isHidden("#addressForm"),
      "the printed report must not include the wallet field",
    );
    assert.ok((await page.isHidden(".report-tools")) && (await page.isHidden("footer")));
    assert.equal(await content.locator("table:visible").count(), 5);
    await page.emulateMedia({ media: "screen" });
    assert.ok(await page.isVisible("#addressForm"));
    for (const w of [320, 390, 768, 1280]) await capture("report", w);
    await content.locator(".gx-technical > summary").click();
    assert.match(await content.innerText(), /EIP-7851/);
    assert.match(await content.innerText(), /回滚证据/);
    assert.match(await content.innerText(), /交易帧执行记录/);
    await capture("evidence", 390);
    const compact = await download("evidence", "report.json");
    const html = await download("reportHtml", "report.html");
    assert.deepEqual(rawReads, []);
    const data = JSON.parse(compact);
    checkPortable([html, compact], data);
    assert.equal(data.status, "SUCCESS");
    assert.equal(data.original.native_probe.received_wei, "0");
    assert.equal(data.funded.native_probe.received_wei, "10000000000000000");
    const offline = await b.newPage({ offline: true, viewport: { width: 320, height: 700 } });
    await offline.goto(pathToFileURL(path.join(out, "report.html")).href);
    assert.equal(await offline.evaluate(() => document.documentElement.scrollWidth), 320);
    assert.deepEqual(JSON.parse(await offline.locator("#statementBody pre").textContent()), data);
    assert.equal(await offline.locator("#statementBody").innerText(), text);
    assert.equal(await offline.locator("table:visible").count(), 5);
    await offline.locator(".gx-technical > summary").click();
    assert.equal(await offline.evaluate(() => document.documentElement.scrollWidth), 320);
    await offline.close();
    const raw = JSON.parse(await download("fullEvidence", "full.json"));
    assert.equal(raw.snapshot.address, addr);
    assert.equal(raw.snapshot.header.hash, data.hash);
    assert.deepEqual(raw.report, data);
    assert.equal(rawReads.length, 1);
    const matched = await page.evaluate(
      ({ addr, data }) => {
        const matches = (r) =>
          migrationMatches({ address: addr, report: r }, false, addr, false, "dRPC");
        const reserved = structuredClone(data);
        reserved.original.native_probe.status = reserved.original.native_probe.funding =
          "INSUFFICIENT_AFTER_GAS_RESERVATION";
        const invalid = [];
        for (const change of [
          (r) => {
            r.funded = {};
          },
          (r) => {
            r.funded.native_probe.received_wei = "0";
          },
          (r) => {
            r.original.native_probe.status = "FRAME_FAILED";
          },
          (r) => {
            r.original.native_probe.funding = "SUFFICIENT";
          },
          (r) => {
            r.funded.rollback.restored = false;
          },
          (r) => {
            r.incomplete = "funded";
          },
          (r) => {
            r.original.small_probe.status = "REJECTED";
          },
          (r) => {
            r.title = "🔴 迁移模拟失败";
          },
          (r) => {
            r.sections[2].rows = [];
          },
          (r) => {
            r.sections[0].rows[0][1] = "0x9999…9999";
          },
        ]) {
          for (const example of [data, reserved]) {
            const changed = structuredClone(example);
            change(changed);
            if (matches(changed)) invalid.push(change.toString());
          }
        }
        return { principal: matches(data), reserved: matches(reserved), invalid };
      },
      { addr, data },
    );
    assert.deepEqual(
      matched,
      { principal: true, reserved: true, invalid: [] },
      "inconsistent results must not appear green",
    );
    await page.route("**/api/evidence", (route) =>
      route.fulfill({ status: 404, json: { error: "证据已过期" } }),
    );
    await page.click("#fullEvidence");
    await page.getByText("证据已过期").waitFor();
    assert.match(await content.innerText(), /含完整公开地址、ETH 余额/);
    await page.unroute("**/api/evidence");
    await page.reload();
    await page.waitForSelector("#statement");
    assert.deepEqual(posts, ["/api/rehearsal"]);
    let release;
    const delayReply = new Promise((resolve) => {
      release = resolve;
    });
    await page.route("**/api/outcome", async (route) => {
      const response = await route.fetch();
      await delayReply;
      await route.fulfill({ response });
    });
    const pending = page.waitForRequest("**/api/outcome");
    await page.reload();
    await pending;
    const late = page.waitForResponse("**/api/outcome");
    await page.selectOption("#provider", "publicnode");
    await page.fill("#publicAddress", "0x" + "34".repeat(20));
    release();
    await (await late).finished();
    await page.unroute("**/api/outcome");
    assert.equal(await page.inputValue("#publicAddress"), "0x" + "34".repeat(20));
    assert.ok((await page.isHidden("#statement")) && (await page.isHidden("#fullEvidence")));
    assert.equal(await content.textContent(), "");
    await page.reload();
    assert.ok(await page.isHidden("#statement"));
    assert.equal(await page.inputValue("#publicAddress"), "");
    await page.fill("#publicAddress", "0x" + "67".repeat(20));
    await page.click("#demoRehearsal");
    await page.waitForSelector("#statement", { timeout: 60000 });
    assert.equal(await page.inputValue("#publicAddress"), "");
    assert.match(await content.innerText(), /公开样本/);
    assert.equal(JSON.parse(await content.locator("pre").textContent()).source, "PUBLIC_ARCHIVE");
    assert.deepEqual(posts, ["/api/rehearsal", "/api/demo"]);
    const sampleFile = await download("reportHtml", "demo.html");
    const sampleJson = await download("evidence", "demo.json");
    const sample = JSON.parse(sampleJson);
    checkPortable([sampleFile, sampleJson], sample);
    assert.equal(sample.source, "PUBLIC_ARCHIVE");
    assert.equal(sample.hash, data.hash);
    assert.deepEqual(sample.sections, data.sections);
    const viewer = await b.newPage({ offline: true, viewport: { width: 1280, height: 900 } });
    await viewer.goto(pathToFileURL(path.join(out, "demo.html")).href);
    assert.deepEqual(JSON.parse(await viewer.locator("#statementBody pre").textContent()), sample);
    assert.equal(await viewer.locator("#statementBody").innerText(), await content.innerText());
    await viewer.screenshot({ path: path.join(out, "demo.png"), fullPage: true });
    await viewer.close();
    // No stale result, silent submission or RPC when an old ticket expires.
    await page.route("**/api/outcome", (route) =>
      route.fulfill({ status: 404, json: { error: "预演已过期，请重新预演。" } }),
    );
    await page.reload();
    await page.getByText("预演已过期，请重新预演。").waitFor();
    assert.ok(await page.isHidden("#statement"));
    assert.ok(!(await stored()).includes("guixu.rehearsal"));
    assert.deepEqual(posts, ["/api/rehearsal", "/api/demo"]);
    await page.unroute("**/api/outcome");
    await page.click("#clearBtn");
    await page.click("#clearNow");
    await page.waitForSelector("#clearSuccess");
    assert.ok(await page.isHidden("#statement"));
    await page.reload();
    assert.ok(await page.isHidden("#statement"));
    await page.route("**/migration.js", (route) => route.abort());
    await page.reload();
    assert.ok(await page.isHidden("#addressForm"), "a stale service must not accept rehearsal input");
    assert.match(await page.innerText("#lookup"), /刷新|重新打开/);
    await page.click("#demoMode");
    assert.ok(await page.isVisible("#sample"), "older features stay usable");
    await page.click("#backToWallet");
    assert.ok(await page.isHidden("#addressForm"));
    assert.deepEqual(errors, []);
    console.log(
      "PASS one submission, refresh, original and funded, privacy, print, downloads, demo, expiration, clear",
      posts,
    );
  } catch (e) {
    console.error("Screen", await page.innerText("#readStatus"), errors);
    await page.screenshot({ path: path.join(out, "failure.png"), fullPage: true });
    throw e;
  } finally {
    await b.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
