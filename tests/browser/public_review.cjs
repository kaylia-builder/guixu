const { chromium } = require("playwright");
const { pathToFileURL } = require("node:url");
const assert = require("node:assert/strict");
const fs = require("node:fs");
(async () => {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM });
  try {
    for (const width of [390, 1200]) {
      const p = await browser.newPage({ viewport: { width, height: 850 }, offline: true });
      const root = (process.env.GUIXU_OUTPUT || ".guixu/acceptance") + "/";
      await p.goto(pathToFileURL(root + "public-review.html").href);
      assert.equal(await p.locator("section").count(), 2);
      assert.equal(await p.locator("tr").count(), 10);
      for (const [index, name] of ["public-nft", "public-allowance"].entries()) {
        const section = p.locator("section").nth(index);
        assert.match(await section.innerText(), /拒绝，状态未变/);
        await section.locator("summary").click();
        assert.deepEqual(
          JSON.parse(await section.locator("pre").textContent()),
          JSON.parse(fs.readFileSync(root + name + ".json", "utf8")),
        );
      }
      assert.equal(await p.evaluate(() => document.documentElement.scrollWidth), width);
      console.log("PASS", width);
      await p.close();
    }
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
