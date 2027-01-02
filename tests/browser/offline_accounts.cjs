"use strict";
// Run through offline_accounts.py, which replaces the RPC boundary on loopback.
const assert = require("node:assert/strict");
const { chromium } = require("playwright");
const origin = process.env.GUIXU_TEST_ORIGIN;
const cases = JSON.parse(process.env.GUIXU_TEST_CASES);

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM });
  try {
    const page = await browser.newPage({
      viewport: { width: 390, height: 844 },
      reducedMotion: "reduce",
    });
    page.setDefaultTimeout(8000);
    const errors = [];
    page.on("pageerror", (e) => errors.push(e.message));
    await page.route("**/*", (route) => {
      if (new URL(route.request().url()).origin === origin) return route.continue();
      errors.push("Unexpected external request");
      return route.abort();
    });
    await page.goto(origin);
    let identity;
    for (const assets of [false, true]) {
      if (assets) await page.click("#assetMode");
      for (const [name, label] of [
        ["contract", "合约账户"],
        ["account", "委托账户"],
        ["absent", "未找到此账户"],
        ["wallet", assets ? "证明或依赖不完整" : "证明未通过核验"],
        ["node", assets ? "HTTP 503" : "未能返回完整的主网数据"],
      ]) {
        await page.fill("#publicAddress", cases[name]);
        assert.ok(await page.isHidden("#statement"));
        assert.equal(await page.textContent("#statementBody"), "");
        assert.ok(!(await page.isChecked("#rpcConsent")));
        await page.check("#rpcConsent");
        const result = page.waitForResponse(
          (r) => r.url().endsWith("/api/outcome") && r.status() !== 202,
        );
        await page.click("#readBtn");
        const response = await result;
        await page.waitForSelector("#readBtn:enabled");
        assert.ok(await page.isHidden("#conditional"));
        assert.ok(await page.isHidden("#fullEvidence"));
        const restricted = name === "contract" || name === "account";
        if (!assets) {
          const { report } = await response.json();
          assert.equal(report.status, "UNKNOWN");
          assert.deepEqual(report.original, {});
          assert.deepEqual(report.funded, {});
          assert.equal(report.block, restricted ? 26667143 : null);
          assert.ok((await page.innerText(".gx-lead")).includes(label), name);
        } else if (restricted) {
          identity = await response.json();
          assert.equal(identity.kind, label);
          assert.equal(identity.block, 26667143);
          assert.equal(identity.review.overview.mode, "ACCOUNT_ONLY");
          assert.equal(identity.review.overview.activeGrants, null);
          assert.ok(!identity.snapshot && !identity.sandbox);
          assert.ok((await page.innerText("#statementBody")).includes(label));
          assert.match(await page.innerText("#readStatus"), /仅核实账户信息/);
        } else {
          assert.equal(response.status(), name === "absent" ? 404 : 502);
          assert.ok((await page.innerText("#readStatus")).includes(label), name);
          assert.ok(await page.isHidden("#statement"));
        }
      }
    }
    console.log("PASS both entry points: contract, delegate, absent, missing proof and node failure");

    // Only poll again after an interruption. Never resubmit the wallet.
    let submissions = 0;
    await page.route("**/api/sandbox", (route) => {
      submissions++;
      return route.fulfill({ status: 202, json: { stage: "正在核验账户" } });
    });
    // An old result must stay invalid even when the user restores the original inputs.
    for (const change of [
      async () => {
        await page.fill("#publicAddress", cases.contract);
        await page.fill("#publicAddress", cases.account);
      },
      async () => {
        await page.selectOption("#provider", "publicnode");
        await page.selectOption("#provider", "drpc");
      },
      async () => {
        await page.uncheck("#discover");
        await page.check("#discover");
      },
    ]) {
      await page.fill("#publicAddress", cases.account);
      await page.check("#rpcConsent");
      const retry = Promise.withResolvers();
      let attempts = 0;
      const before = submissions;
      await page.route(
        "**/api/outcome",
        (route) => {
          if (++attempts === 1) return route.abort("connectionreset");
          retry.resolve(route);
        },
        { times: 2 },
      );
      await page.click("#readBtn");
      await page.getByText(/连接中断，正在恢复进度/).waitFor();
      const delayed = await retry.promise;
      await change();
      assert.ok(!(await page.isChecked("#rpcConsent")));
      const reply = page.waitForResponse("**/api/outcome");
      await delayed.fulfill({ json: identity });
      await (await reply).finished();
      await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(resolve)));
      assert.ok(await page.isHidden("#accountResult"));
      assert.equal(await page.textContent("#statementBody"), "");
      assert.equal(await page.textContent("#readStatus"), "");
      await page.click("#readBtn");
      assert.match(await page.innerText("#readStatus"), /确认/);
      assert.equal(submissions, before + 1);
      assert.equal(attempts, 2);
    }
    await page.click("#clearBtn");
    await page.click("#clearNow");
    await page.waitForSelector("#clearSuccess");
    assert.deepEqual(errors, []);
    console.log("PASS changed address, provider and scope reject late responses and require consent");
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
