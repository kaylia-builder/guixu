"use strict";
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");

(async () => {
  const b = await chromium.launch({ executablePath: process.env.CHROMIUM });
  try {
    const origin = "http://127.0.0.1:" + (process.env.GUIXU_PORT || 8765);
    const out = process.env.GUIXU_OUTPUT || ".guixu/acceptance/ui";
    await fs.mkdir(out, { recursive: true });
    const page = await b.newPage({ reducedMotion: "reduce" });
    const errors = [];
    page.on("pageerror", (err) => errors.push(err.message));
    page.on("request", (r) => {
      if (!r.url().startsWith(origin + "/") || r.url().endsWith("/api/sandbox")) errors.push(r.url());
    });
    await page.goto(origin);
    assert.ok(await page.isHidden("#pilotNotice"));
    assert.ok(await page.isVisible("#rpcConsent"));
    assert.ok(!(await page.isChecked("#rpcConsent")));
    assert.ok(await page.isHidden("#discover"));
    assert.match(await page.innerText("#privacy"), /dRPC/);
    await page.selectOption("#provider", "publicnode");
    assert.match(await page.innerText("#privacy"), /PublicNode/);
    await page.selectOption("#provider", "drpc");
    assert.ok(await page.isVisible("#publicMode"));
    assert.ok((await page.isHidden("#start")) && (await page.isHidden("#historyBtn")));
    await page.keyboard.press("Tab");
    assert.equal(await page.evaluate(() => document.activeElement.tagName), "A");
    await page.keyboard.press("Enter");
    assert.equal(await page.evaluate(() => document.activeElement.id), "main");
    assert.ok(await page.isVisible("#publicAddress"));
    assert.equal(await page.inputValue("#publicAddress"), "");
    assert.ok(await page.isHidden("#sample"));
    await page.locator('label[for="publicAddress"]').click();
    assert.equal(await page.evaluate(() => document.activeElement.id), "publicAddress");
    await page.goto(origin + "/");
    const sizes = [
      [1440, 900],
      [1024, 768],
      [820, 1180],
      [768, 1024],
      [390, 844],
      [320, 720],
    ];
    async function snapshot(label) {
      for (const [width, height] of sizes) {
        await page.setViewportSize({ width, height });
        assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width, label);
        if (label === "public") {
          const covered = await page.evaluate(() => {
            const art = document.getElementById("orbit").getBoundingClientRect();
            const text = document.createRange();
            const hits = [];
            for (const el of document.querySelectorAll(
              ".env,#publicIntro h1,#publicIntro p,#publicIntro .hint",
            )) {
              text.selectNodeContents(el);
              if (
                [...text.getClientRects()].some(
                  (r) => r.right > art.left && r.top < art.bottom && r.bottom > art.top,
                )
              )
                hits.push(el.innerText);
            }
            return hits;
          });
          assert.deepEqual(covered, [], String(width) + "px text overlaps illustration");
        }
        await page.screenshot({ path: path.join(out, label + "-" + width + ".png"), fullPage: true });
      }
    }
    await snapshot("public");
    await page.click("#testMode");
    assert.ok((await page.isVisible("#start")) && (await page.isVisible("#historyBtn")));
    assert.ok(await page.isHidden("#lookup"));
    await page.reload();
    assert.ok((await page.isVisible("#start")) && (await page.isHidden("#lookup")));
    await page.click("#publicMode");
    const input = page.locator("#publicAddress");
    await input.fill("0x" + "11".repeat(32));
    await page.click("#readBtn");
    assert.match(await page.innerText("#readStatus"), /未向节点发送/);
    assert.equal(await input.getAttribute("aria-invalid"), "true");
    assert.equal(await input.inputValue(), "");
    await input.fill("word ".repeat(12));
    await page.click("#readBtn");
    assert.equal(await input.inputValue(), "");
    await input.fill("0x" + "11".repeat(20));
    await page.click("#demoMode");
    assert.equal(await input.inputValue(), "");
    await page.selectOption("#sample", "usdc");
    assert.equal(await page.innerText("#readStatus"), "");
    assert.equal(await input.inputValue(), "");
    await page.click("#readBtn");
    await page.waitForSelector("#conditional");
    assert.ok(await page.isDisabled("#simulate"));
    await snapshot("ready");
    await page.check("#assume");
    await page.click("#simulate");
    await page.waitForFunction(() => !document.querySelector("#assume").disabled, null, {
      timeout: 90000,
    });
    assert.match(await page.innerText("#statementBody"), /48177.066302 USDC/);
    assert.match(await page.innerText(".gx-metrics"), /沙盒注入/);
    const probe = page.locator(".gx-branch").filter({ hasText: "试转 0.01 ETH" });
    assert.equal(await probe.locator(".gx-state").innerText(), "试转到账");
    assert.doesNotMatch(await page.innerText("#statementBody"), /含失败项|还差.*wei/);
    const grant = page.locator(".gx-attention .gx-row").filter({ hasText: "USDC 有效授权" });
    assert.equal(await grant.locator(".gx-state").innerText(), "已验证");
    await snapshot("result");
    await page.locator(".gx-position > summary").click();
    await page.locator('[data-group="费用与准备"] > summary').click();
    await snapshot("expanded");
    await page.click("#testMode");
    assert.ok(await page.isHidden("#statement"));
    await page.click("#publicMode");
    assert.ok(await page.isHidden("#statement"));
    assert.equal(await input.inputValue(), "");
    assert.ok(await page.isVisible("#publicAddress"));
    await page.click("#demoMode");
    await page.selectOption("#sample", "erc1155");
    assert.ok(await page.isHidden("#statement"));
    assert.ok(await page.isHidden("#evidence"));
    await page.click("#clearBtn");
    await page.click("#clearNow");
    await page.waitForSelector("#clearSuccess");
    assert.equal(await page.inputValue("#publicAddress"), "");
    assert.equal(await page.inputValue("#sample"), "");
    assert.ok(await page.isHidden("#statement"));
    assert.deepEqual(errors, []);
    console.log(
      "PASS modes, form, funded transfer, archive, viewports",
      sizes.map((s) => s[0]),
    );
  } finally {
    await b.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
