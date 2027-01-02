"use strict";
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

(async () => {
  const b = await chromium.launch({ executablePath: process.env.CHROMIUM });
  try {
    const base = "http://127.0.0.1:" + (process.env.GUIXU_PORT || 8765);
    const out = process.env.GUIXU_OUTPUT || ".guixu/acceptance/samples";
    await fs.mkdir(out, { recursive: true });
    const page = await b.newPage({ viewport: { width: 390, height: 844 } });
    const bad = [];
    page.on("pageerror", (e) => bad.push(e.message));
    page.on("request", (r) => {
      if (!r.url().startsWith(base + "/") || /api\/(sandbox|account)$/.test(r.url())) bad.push(r.url());
      if (
        r.url().endsWith("/api/sample") &&
        ("x-public-address" in r.headers() || "x-guixu-provider" in r.headers())
      )
        bad.push("unexpected live headers");
    });
    await page.goto(base);
    assert.ok((await page.isVisible("#publicMode")) && (await page.isHidden("#start")));
    assert.ok(await page.isHidden("#sample"));
    assert.ok(await page.isHidden("#discover"));
    assert.ok(!(await page.isChecked("#discover")));
    const options = await page.locator("#sample option").evaluateAll((rows) => rows.map((r) => r.value));
    assert.deepEqual(options.sort(), [
      "",
      "bayc",
      "core",
      "erc1155",
      "erc721",
      "usdc",
      "weth-limited",
      "weth-unlimited",
    ]);
    await page.fill("#publicAddress", "0x" + "11".repeat(20));
    await page.click("#demoMode");
    assert.ok(await page.isVisible("#sample"));
    async function download(id, file) {
      const event = page.waitForEvent("download");
      await page.click(id);
      await (await event).saveAs(file);
    }
    for (const key of (
      process.env.SAMPLES || "core,erc1155,erc721,usdc,weth-limited,bayc,weth-unlimited"
    ).split(",")) {
      await page.selectOption("#sample", key);
      assert.ok(await page.isHidden("#statement"));
      assert.ok(await page.isHidden("#provider"));
      assert.ok(await page.isDisabled("#publicAddress"));
      assert.ok(await page.isHidden("#discover"));
      assert.match(await page.innerText("#lookup"), /离线/);
      await page.click("#readBtn");
      await page.waitForFunction(() => !document.querySelector("#readBtn").disabled);
      assert.ok(await page.isVisible("#conditional"), await page.innerText("#readStatus"));
      assert.match(await page.innerText("#boundAccount"), /离线/);
      assert.ok(await page.isDisabled("#simulate"));
      await page.check("#assume");
      await page.click("#simulate");
      await page.waitForFunction(() => !document.querySelector("#assume").disabled, null, {
        timeout: 180000,
      });
      assert.ok(await page.isVisible("#statement"), await page.innerText("#simulation"));
      const file = path.join(out, key);
      await download("#evidence", file + ".json");
      await download("#reportHtml", file + ".html");
      const data = JSON.parse(await fs.readFile(file + ".json", "utf8"));
      assert.equal(data.sample, key);
      assert.equal(data.source, "PUBLIC_ARCHIVE");
      assert.equal(data.review.version, 2);
      assert.ok(!("snapshot" in data));
      assert.equal(
        await page.locator("#statementBody .gx-position").count(),
        data.review.positions.length,
      );
      assert.equal(data.migration.status, "SUCCESS");
      assert.equal(data.executionChain, 31337);
      assert.ok(!JSON.stringify(data).includes("secretKey"));
      if (key === "core") assert.equal(data.assets.WETH.direct.status, "SETTLED");
      else {
        const [asset] = data.assetResults;
        assert.equal(asset.status, "VERIFIED");
        assert.equal(asset.operations.denied.status, "EXPECTED_DENIAL");
        assert.deepEqual(asset.operations.rollback.after, asset.before);
      }
      const offline = await b.newPage({ viewport: { width: 320, height: 740 }, offline: true });
      await offline.goto(pathToFileURL(file + ".html").href);
      assert.deepEqual(JSON.parse(await offline.textContent("#statementBody pre")), data);
      assert.match(await offline.innerText("#statementBody"), /离线/);
      assert.match(await offline.innerText("#statementBody"), /真实控制权/);
      assert.equal(await offline.locator("script,link,img,iframe").count(), 0);
      assert.match(
        await offline.locator('meta[http-equiv="Content-Security-Policy"]').getAttribute("content"),
        /default-src 'none'/,
      );
      for (const doc of [page, offline]) {
        for (const [index, item] of data.review.positions.entries()) {
          const section = doc.locator(".gx-position").nth(index);
          assert.ok((await section.innerText()).includes(item.balance));
          await section.locator(":scope > summary").click();
          assert.ok((await section.innerText()).includes(item.contract));
          if (key !== "core") {
            assert.match(await section.innerText(), /按预期拒绝/);
            assert.ok((await section.innerText()).includes(item.operator));
          }
          assert.ok((await section.innerText()).includes(item.balance));
          await section.locator(":scope > summary").click();
        }
        const fees = doc.locator('[data-group="费用与准备"]');
        await fees.locator(":scope > summary").click();
        assert.match(await fees.innerText(), /参考估算/);
        assert.ok((await fees.innerText()).includes(data.migration.fee_wei));
        await fees.locator(":scope > summary").click();
      }
      assert.equal(await offline.evaluate(() => document.documentElement.scrollWidth), 320);
      await offline.emulateMedia({ media: "print" });
      assert.ok(await offline.locator(".gx-raw").isHidden());
      assert.ok(await offline.locator('[data-group="费用与准备"] .gx-row').first().isVisible());
      assert.ok(await offline.locator(".gx-position .gx-row").first().isVisible());
      await offline.close();
      assert.equal(await page.evaluate(() => document.body.scrollWidth), 390);
      await page.screenshot({ path: file + ".png", fullPage: true });
      console.log("PASS", key, data.block, data.assetResults.length);
    }
    await page.selectOption("#sample", "");
    assert.ok(await page.isVisible("#provider"));
    assert.ok(await page.isEnabled("#publicAddress"));
    assert.equal(await page.inputValue("#publicAddress"), "");
    assert.ok(await page.isHidden("#statement"));
    assert.ok(await page.isHidden("#conditional"));
    assert.deepEqual(bad, []);
  } finally {
    await b.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
