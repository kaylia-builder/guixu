// Run with Playwright available to Node and the local server listening.
const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const url = "http://127.0.0.1:" + (process.env.GUIXU_PORT || 8765) + "/";
const dir = (process.env.GUIXU_OUTPUT || ".guixu/acceptance") + "/" + Date.now();

async function checkWidth(page, name, width) {
  await page.setViewportSize({ width, height: width < 500 ? 844 : 960 });
  const actual = await page.evaluate(() => document.documentElement.scrollWidth);
  assert.ok(actual <= width, "horizontal overflow at " + width);
  await page.screenshot({ path: path.join(dir, name + width + ".png"), fullPage: true });
}

async function report(page, kind, name) {
  const ready = page.waitForEvent("download");
  await page.getByRole("button", { name: kind }).click();
  const file = await ready;
  const destination = path.join(dir, name + "-" + file.suggestedFilename());
  await file.saveAs(destination);
  return fs.readFile(destination, "utf8");
}

async function finish(page, name) {
  await page.getByRole("heading", { name: "迁移预演通过" }).waitFor({ timeout: 150000 });
  const raw = await report(page, "下载 JSON", name);
  const data = JSON.parse(raw);
  const html = await report(page, "下载报告", name);
  const fullText = await page.locator("body").innerText();
  assert.equal(data.status, "PASS");
  assert.equal(data.steps.length, 14);
  assert.ok(html.includes(data.address) && fullText.includes(data.address));
  const transfer = data.steps.find((s) => s.name === "pq_transfer");
  assert.ok(html.includes(transfer.transaction_hash));
  assert.ok(fullText.includes("0.01") && fullText.includes("wei"));
  assert.equal(BigInt(transfer.after.receiver_wei), 20000000000000000n);
  return data.address;
}

(async () => {
  await fs.mkdir(dir, { recursive: true, mode: 0o700 });
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM });
  try {
    const desktop = await browser.newPage({ viewport: { width: 1440, height: 960 } });
    const mobile = await browser.newPage({
      viewport: { width: 390, height: 844 },
      isMobile: true,
      hasTouch: true,
    });
    const errors = [];
    for (const p of [desktop, mobile]) {
      p.on("pageerror", (e) => errors.push(String(e)));
      p.on("request", (r) => {
        if (!r.url().startsWith(url) && !r.url().startsWith("blob:")) errors.push(r.url());
      });
      await p.goto(url);
      await p.click("#testMode");
      assert.ok(await p.isHidden("#lookup"));
      await p.getByRole("button", { name: "使用测试账户预演" }).waitFor({ timeout: 4000 });
      await p.getByRole("button", { name: "使用帮助" }).click();
      await p.getByRole("button", { name: "关闭" }).click();
    }
    for (const w of [1024, 1440]) await checkWidth(desktop, "start", w);
    for (const w of [320, 390]) await checkWidth(mobile, "start", w);
    // Force only the first HTTP submission to fail. All following runs use EELS.
    await desktop.route(
      "**/api/jobs",
      (r) => r.fulfill({ status: 429, json: { error: "本机繁忙，请重试。" } }),
      { times: 1 },
    );
    await desktop.getByRole("button", { name: "使用测试账户预演" }).click();
    await desktop.getByText("本机繁忙，请重试。").waitFor();
    await Promise.all([
      desktop.getByRole("button", { name: "重试", exact: true }).click(),
      mobile.getByRole("button", { name: "使用测试账户预演" }).click(),
    ]);
    await desktop.locator("#account").filter({ hasText: "0x" }).waitFor();
    await checkWidth(desktop, "running", 1440);
    await desktop.reload();
    const [a, b] = await Promise.all([finish(desktop, "desktop"), finish(mobile, "mobile")]);
    assert.notEqual(a, b);
    const accounts = new Set([a, b]);
    await checkWidth(desktop, "passed", 1440);
    await checkWidth(mobile, "passed", 390);
    for (const p of [desktop, mobile]) {
      await p.click("#publicMode");
      assert.ok(await p.isVisible("#lookup"));
      assert.ok((await p.isHidden("#results")) && (await p.isHidden("#saveBtn")));
      assert.ok(!(await p.innerText("body")).includes("迁移预演通过"));
      await p.click("#testMode");
      assert.ok(await p.isVisible("#saveBtn"));
    }
    for (const [p, old, label] of [
      [mobile, b, "mobile-again"],
      [desktop, a, "desktop-again"],
    ]) {
      await p.getByRole("button", { name: "重新预演" }).click();
      const fresh = await finish(p, label);
      assert.ok(!accounts.has(fresh));
      accounts.add(fresh);
      await p.getByRole("button", { name: "预演记录" }).click();
      const list = p.locator("#historyList button");
      await list.first().waitFor({ timeout: 5000 });
      assert.equal(await list.count(), 2);
      await list.last().click();
      await p.getByText(old, { exact: true }).waitFor();
    }
    const offline = await browser.newPage();
    const htmlName = (await fs.readdir(dir)).find(
      (name) => name.startsWith("desktop-GUIXU-") && name.endsWith("html"),
    );
    await offline.goto(require("node:url").pathToFileURL(path.resolve(dir, htmlName)).href);
    const downloaded = offline.waitForEvent("download", { timeout: 5000 });
    await offline.getByRole("link", { name: "下载原始 JSON" }).click();
    const json = JSON.parse(await fs.readFile(await (await downloaded).path(), "utf8"));
    assert.equal(json.status, "PASS");
    assert.equal(json.address, a);
    console.log("Saved reports and screenshots in " + dir);
    assert.deepEqual(errors, []);
    console.log(
      "PASS desktop, mobile, recovery, refresh, downloads, history, separate accounts and reruns",
    );
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
