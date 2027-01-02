// Read-only acceptance. Requires an existing local GUIXU server and Playwright.
// This public fixture address will be sent to the selected node.
const { chromium } = require("playwright");
const assert = require("node:assert/strict");

(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM });
  try {
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
    const address = "0x28c6c06298d514db089934071355e5743bf21d60";
    let submissions = 0;
    page.on("request", (req) => {
      if (req.method() === "POST") {
        assert.equal(new URL(req.url()).pathname, "/api/sandbox");
        submissions++;
      }
    });
    await page.goto("http://127.0.0.1:" + Number(process.env.GUIXU_PORT || 8765) + "/");
    await page.click("#assetMode");
    await page.fill("#publicAddress", "invalid");
    await page.click("#readBtn");
    assert.match(await page.innerText("#readStatus"), /未向节点发送/);
    assert.equal(submissions, 0);
    await page.fill("#publicAddress", address);
    await page.click("#readBtn");
    await page.waitForFunction(() => !document.querySelector("#readBtn").disabled, null, {
      timeout: 310000,
    });
    console.log(await page.innerText("#readStatus"));
    assert.equal(submissions, 1);
    await page.click("#factDetails > summary");
    assert.ok(await page.isVisible("#facts"));
    assert.match(await page.innerText("#facts"), /8 项一致/);
    assert.ok((await page.innerText("#facts")).includes(address));
    assert.equal(await page.evaluate(() => document.body.scrollWidth), 390);
    await page.fill("#publicAddress", "");
    assert.ok(!(await page.isVisible("#facts")));
  } finally {
    await browser.close();
  }
})().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
