"use strict";
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM });
  try {
    const preview = process.env.GUIXU_PREVIEW === "1";
    const mode = preview ? "preview" : "invited";
    const expected = preview ? "LOCAL_PREVIEW" : "INVITED_SERVER";
    const label = preview ? /本机预览/ : /测试服务器/;
    const origin = preview ? "http://127.0.0.1:8788" : process.env.GUIXU_TEST_ORIGIN;
    const live = preview || process.env.GUIXU_TEST_LIVE === "1";
    const out = path.join(process.env.GUIXU_OUTPUT || ".guixu/acceptance", mode);
    await fs.mkdir(out, { recursive: true });
    const page = await browser.newPage({
      viewport: { width: 390, height: 844 },
      isMobile: true,
      hasTouch: true,
      reducedMotion: "reduce",
    });
    page.setDefaultTimeout(8000);
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("request", (r) => {
      if (!r.url().startsWith(origin + "/") || r.url().includes("?")) errors.push(r.url());
      if (
        ["/api/demo", "/api/sample", "/api/outcome", "/api/evidence", "/api/clear"].includes(
          new URL(r.url()).pathname,
        )
      )
        assert.ok(!("x-public-address" in r.headers()));
    });
    const samples = [];
    page.on("response", (r) => {
      if (r.url().endsWith("/api/outcome")) samples.push(r.status());
    });
    await page.goto(origin);
    assert.equal(await page.getAttribute("html", "data-host"), mode);
    assert.match(await page.innerText("#pilotNotice"), label);
    assert.match(await page.innerText("#pilotNotice"), /开发网/);
    if (live) {
      assert.ok(await page.isVisible("#publicAddress"), "default screen needs a wallet address field");
      assert.equal(await page.inputValue("#publicAddress"), "");
      assert.equal(await page.inputValue("#sample"), "");
      assert.ok(await page.isHidden("#sample"));
      assert.ok(await page.isHidden("#statement"));
      assert.ok(await page.isHidden("#discover"));
      assert.ok(!(await page.isChecked("#discover")));
      await page.click("#assetMode");
      assert.ok(await page.isChecked("#discover"));
      assert.ok(!(await page.isChecked("#rpcConsent")));
      assert.match(await page.innerText("#privacy"), preview ? /本机/ : /Cloudflare/);
      assert.match(await page.innerText("#privacy"), /dRPC/);
      await page.fill("#publicAddress", "0x" + "11".repeat(20));
      await page.click("#readBtn");
      assert.match(await page.innerText("#readStatus"), /确认/);
      await page.check("#rpcConsent");
      await page.selectOption("#provider", "publicnode");
      assert.ok(!(await page.isChecked("#rpcConsent")));
      assert.match(await page.innerText("#privacy"), /PublicNode/);
      await page.check("#rpcConsent");
      await page.uncheck("#discover");
      assert.ok(!(await page.isChecked("#rpcConsent")));
      await page.check("#rpcConsent");
      await page.fill("#publicAddress", "0x" + "22".repeat(20));
      assert.ok(!(await page.isChecked("#rpcConsent")));
      await page.check("#rpcConsent");
      await page.screenshot({ path: path.join(out, "live-consent.png"), fullPage: true });
      let posts = 0;
      await page.route("**/api/sandbox", (r) => {
        posts++;
        assert.equal(r.request().headers()["x-guixu-consent"], "rpc");
        return r.fulfill({ status: 503, json: { error: "模拟节点繁忙，请重试。" } });
      });
      await page.click("#readBtn");
      await page.getByText("模拟节点繁忙，请重试。").waitFor();
      assert.ok(!(await page.isChecked("#rpcConsent")));
      assert.ok(await page.isHidden("#statement"));
      await page.click("#readBtn");
      assert.match(await page.innerText("#readStatus"), /确认/);
      assert.equal(posts, 1);
      assert.deepEqual(errors, []);
      console.log("PASS optional live consent, provider switch and failed submission without RPC");
      if (process.env.GUIXU_MEASURE_RPC === "1") {
        await page.unroute("**/api/sandbox");
        const address = "0x95222290dd7278aa3ddd389cc1e1d165cc4bafe5";
        await page.selectOption("#provider", "drpc");
        await page.fill("#publicAddress", address);
        await page.check("#discover");
        await page.check("#rpcConsent");
        const submissions = [];
        page.on("request", (r) => {
          if (r.method() === "POST") submissions.push(new URL(r.url()).pathname);
        });
        const submitted = page.waitForResponse("**/api/sandbox");
        await page.click("#readBtn");
        assert.equal((await submitted).status(), 202);
        await page.waitForFunction(() =>
          document.getElementById("readStatus").textContent.includes("已用"),
        );
        await page.waitForFunction(() => !document.getElementById("readBtn").disabled, null, {
          timeout: 490000,
        });
        assert.ok(await page.isVisible("#conditional"), await page.innerText("#readStatus"));
        assert.ok(!(await page.isChecked("#rpcConsent")));
        await page.check("#assume");
        await page.click("#simulate");
        await page.waitForFunction(() => !document.getElementById("assume").disabled, null, {
          timeout: 190000,
        });
        assert.ok(await page.isVisible("#statement"), await page.innerText("#simulation"));
        const downloaded = page.waitForEvent("download");
        await page.click("#evidence");
        const report = JSON.parse(await fs.readFile(await (await downloaded).path(), "utf8"));
        assert.deepEqual(submissions, ["/api/sandbox", "/api/conditional"]);
        assert.equal(report.address, address);
        assert.equal(report.provider, "dRPC");
        assert.equal(report.executionHost, expected);
        assert.equal(report.inventory.status, "SCOPED");
        assert.equal(report.source, "MAINNET");
        assert.equal(report.executionChain, 31337);
        assert.equal(report.migration.status, "SUCCESS");
        assert.equal(report.checks.length, 8);
        assert.equal(report.assetResults.length, report.inventory.verified.length);
        assert.ok(samples.includes(202));
        assert.equal(samples.filter((x) => x === 200).length, 2);
        await page.click("#clearBtn");
        await page.click("#clearNow");
        await page.waitForSelector("#clearSuccess");
        assert.ok(!(await page.content()).includes(address));
        assert.deepEqual(errors, []);
        console.log(
          "PASS invited dRPC",
          report.block,
          report.assetResults.map((x) => x.status),
          samples.length,
          "polls",
        );
      }
      if (!preview || process.env.GUIXU_MEASURE_RPC === "1") return;
      await page.unroute("**/api/sandbox");
      await page.click("#backToMigration");
      assert.equal(await page.inputValue("#publicAddress"), "");
    } else {
      assert.ok(await page.isHidden("#publicAddress"));
      assert.ok(await page.isHidden("#sample"));
      assert.match(await page.innerText("#lookup"), /暂停钱包检测/);
    }
    const demo = page.waitForResponse("**/api/demo");
    await page.click("#demoRehearsal");
    assert.equal((await demo).status(), 202);
    await page.reload();
    await page.waitForSelector("#statement", { timeout: 95000 });
    const report = JSON.parse(await page.locator("#statementBody pre").textContent());
    assert.equal(report.source, "PUBLIC_ARCHIVE");
    assert.equal(report.status, "SUCCESS");
    assert.equal(report.original.native_probe.received_wei, "0");
    assert.equal(report.funded.native_probe.received_wei, "10000000000000000");
    assert.equal(await page.locator("#statementBody table:visible").count(), 5);
    await page.click(".gx-technical > summary");
    const proofDownload = page.waitForEvent("download");
    await page.click("#fullEvidence");
    const proof = JSON.parse(await fs.readFile(await (await proofDownload).path(), "utf8"));
    assert.deepEqual(proof.report, report);
    assert.equal(proof.snapshot.header.hash, report.hash);
    assert.ok(!JSON.stringify(proof).includes("browser-fixture"));
    console.log("PASS account demo, refresh, report and separate proof", mode);
    samples.length = 0;
    await page.click("#demoMode");
    assert.ok(await page.isHidden("#statement"));
    assert.equal(await page.inputValue("#sample"), "erc721");
    for (const width of [320, 390, 768, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width);
      await page.screenshot({ path: path.join(out, "pilot-" + width + ".png"), fullPage: true });
    }
    await page.setViewportSize({ width: 390, height: 844 });
    await page.route("**/api/sample", (r) => r.fulfill({ status: 403, json: {} }), { times: 1 });
    await page.click("#readBtn");
    await page.waitForFunction(() => !document.getElementById("readBtn").disabled);
    assert.match(await page.innerText("#readStatus"), /来源/);
    assert.ok(await page.isHidden("#statement"));
    await page.route(
      "**/api/sample",
      (r) => r.fulfill({ status: 429, json: { error: "本次测试繁忙。" } }),
      { times: 1 },
    );
    await page.click("#readBtn");
    await page.getByText("本次测试繁忙。").waitFor();
    assert.ok(await page.isHidden("#statement"));
    let restarted = 0;
    page.on("request", (req) => {
      if (req.url().endsWith("/api/sample")) restarted++;
    });
    await page.route("**/api/outcome", (route) => route.abort("connectionreset"), { times: 1 });
    const resumed = page.waitForResponse("**/api/outcome", { timeout: 7000 });
    await page.click("#readBtn");
    await resumed;
    await page.waitForSelector("#conditional", { timeout: 60000 });
    assert.equal(restarted, 1);
    assert.ok(await page.isDisabled("#simulate"));
    await page.check("#assume");
    await page.click("#simulate");
    await page.waitForSelector("#statement", { timeout: 180000 });
    assert.match(await page.innerText("#statementBody"), label);
    await page.screenshot({ path: path.join(out, "result-390.png"), fullPage: true });
    assert.match(await page.innerText("#statementBody"), /条件切换已模拟/);
    assert.ok(samples.includes(202) && samples.includes(200));
    for (const [btn, name] of [
      ["reportHtml", "report.html"],
      ["evidence", "report.json"],
    ]) {
      const event = page.waitForEvent("download");
      await page.click("#" + btn);
      await (await event).saveAs(path.join(out, name));
    }
    const data = JSON.parse(await fs.readFile(path.join(out, "report.json"), "utf8"));
    assert.equal(data.executionHost, expected);
    assert.ok(!("snapshot" in data));
    assert.ok(!JSON.stringify(data).includes("browser-fixture"));
    const offline = await browser.newPage({ offline: true });
    await offline.goto(pathToFileURL(path.join(out, "report.html")).href);
    assert.deepEqual(JSON.parse(await offline.locator("#statementBody pre").textContent()), data);
    await offline.close();
    await page.click("#clearBtn");
    await page.click("#cancelClear");
    assert.ok(await page.isVisible("#statement"));
    await page.click("#testMode");
    await page.click("#start");
    await page.locator("#account").filter({ hasText: "0x" }).waitFor({ timeout: 30000 });
    await page.click("#clearBtn");
    await page.click("#clearNow");
    await page.getByText("本页仍有任务运行，请在任务结束后清除。").waitFor();
    await page.click("#cancelClear");
    await page.reload();
    await page.waitForSelector("#results", { timeout: 180000 });
    const jobAddress = await page.innerText("#account");
    const download = page.waitForEvent("download");
    await page.click("#jsonBtn");
    const job = JSON.parse(await fs.readFile(await (await download).path(), "utf8"));
    assert.equal(job.executionHost, expected);
    assert.equal(job.steps.length, 14);
    assert.equal(job.address, jobAddress);
    const html = page.waitForEvent("download");
    await page.click("#saveBtn");
    assert.match(await fs.readFile(await (await html).path(), "utf8"), label);
    const before = await page.evaluate(() => sessionStorage.getItem("guixu"));
    await page.click("#clearBtn");
    await page.click("#clearNow");
    await page.waitForSelector("#clearSuccess");
    assert.notEqual(await page.evaluate(() => sessionStorage.getItem("guixu")), before);
    assert.ok(await page.isHidden("#statement"));
    assert.ok(!(await page.content()).includes(data.address));
    assert.ok(!(await page.content()).includes(jobAddress));
    await page.click("#testMode");
    await page.click("#historyBtn");
    await page.getByText("还没有预演记录。").waitFor();
    assert.deepEqual(errors, []);
    console.log(
      "PASS invited async proof, retry, migration, downloads, four widths, test job, refresh, busy and successful tab cleanup",
    );
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
