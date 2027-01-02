const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const { pathToFileURL } = require("node:url");

(async () => {
  const b = await chromium.launch({ executablePath: process.env.CHROMIUM });
  try {
    const origin = "http://127.0.0.1:" + process.env.OFFLINE_PORT;
    const addr = process.env.ADDRESS;
    assert.equal(addr, "0x28c6c06298d514db089934071355e5743bf21d60");
    for (const width of [390, 1200]) {
      const page = await b.newPage({ viewport: { width, height: 844 } });
      await page.goto(origin);
      await page.click("#assetMode");
      await page.uncheck("#discover");
      const input = page.locator("#publicAddress");
      const report = page.locator("#statementBody");
      async function clean() {
        assert.ok(await page.isHidden("#statement"));
        assert.ok(await page.isHidden("#evidence"));
        assert.equal(await report.textContent(), "");
        assert.equal(await page.evaluate(() => document.querySelector("#reportHtml").onclick), null);
      }
      async function read() {
        await input.fill(addr);
        await page.click("#readBtn");
        await page.waitForSelector("#statement");
      }
      async function run() {
        await page.check("#assume");
        await page.click("#simulate");
        await page.waitForFunction(() => !document.querySelector("#assume").disabled);
      }
      async function download(id, path) {
        const wait = page.waitForEvent("download");
        await page.click(id);
        await (await wait).saveAs(path);
      }
      async function compare(stage) {
        const file = (process.env.GUIXU_OUTPUT || ".guixu/acceptance") + "/" + stage + "-" + width;
        await download("#evidence", file + ".json");
        await download("#reportHtml", file + ".html");
        const data = JSON.parse(await fs.readFile(file + ".json", "utf8"));
        assert.equal(data.address, addr);
        assert.ok(!("snapshot" in data) && !("root" in data));
        assert.notEqual(data.localRoot, data.mainnetRoot);
        assert.equal(data.review.fees.deployment.chargedWei, null);
        assert.equal(data.review.fees.delegation.chargedWei, null);
        const { stages, slowestStage } = data.readProfile;
        const labels = {
          account: "账户读取与核验",
          hydrate: "补齐合约和存储",
          proofs: "核验账户和存储证明",
          replay: "导入与只读重放",
        };
        assert.deepEqual(Object.keys(stages), Object.keys(labels));
        const timings = data.review.groups["快照与证明"].filter((r) => r.label === "只读耗时");
        assert.equal(timings.length, Object.keys(labels).length);
        for (const [index, [key, label]] of Object.entries(labels).entries()) {
          const row = timings[index];
          assert.equal(row.status, "实测");
          assert.ok(row.text.startsWith(label));
          assert.equal(row.text.includes("账户核实后最久"), key === slowestStage);
          assert.ok(row.text.includes(`${stages[key].elapsedMs} 毫秒`));
          assert.ok(row.text.includes(`节点请求 ${stages[key].rpcCalls} 次`));
        }
        assert.equal(
          data.review.groups["账户与资产"].find((r) => r.label === "其他资产和授权").status,
          "未知",
        );
        const offline = await b.newPage({ viewport: { width, height: 844 }, offline: true });
        await offline.goto(pathToFileURL(file + ".html").href);
        for (const p of [page, offline]) {
          const body = p.locator("#statementBody");
          assert.deepEqual(JSON.parse(await body.locator("pre").textContent()), data);
          assert.equal(await body.textContent(), await report.textContent());
          assert.equal(await p.evaluate(() => document.documentElement.scrollWidth), width);
          const proof = body.locator('[data-group="快照与证明"]');
          await proof.locator("summary").click();
          for (const row of timings) {
            assert.ok(await proof.getByText(row.text, { exact: true }).isVisible());
          }
          assert.ok(await body.getByText(data.mainnetRoot, { exact: false }).first().isVisible());
          assert.match(await body.innerText(), /真实控制权/);
        }
        await offline.close();
        return data;
      }
      await read();
      const source = await compare("readonly");
      assert.equal(source.review.fees.migration.chargedWei, null);
      await run();
      const actual = await compare("conditional");
      assert.deepEqual(actual.readProfile, source.readProfile);
      assert.equal(actual.mainnetRoot, source.mainnetRoot);
      assert.equal(actual.localRoot, source.localRoot);
      assert.equal(actual.review.fees.migration.chargedWei, actual.migration.fee_wei);
      assert.equal(actual.assets.WETH.snapshot.sender, "0");
      assert.equal(actual.assets.WETH.direct.status, "SETTLED");
      assert.equal(actual.assets.WETH.direct.before.sender, "1");
      assert.equal(actual.assets.WETH.rollback.status, "ROLLED_BACK");
      assert.equal(actual.review.groups.WETH.find((x) => x.label === "转移").status, "条件模拟");
      assert.equal(actual.review.positions[0].balance, "0 最小单位");
      assert.equal(actual.review.overview.failures, 0);
      assert.equal(await report.locator(".gx-position summary .gx-state").innerText(), "沙盒到账");
      assert.equal(await report.locator(".gx-attention").count(), 0);
      await page.route(
        "**/api/conditional",
        (r) => r.fulfill({ status: 422, json: { error: "测试失败" } }),
        { times: 1 },
      );
      await run();
      await clean();
      let release;
      const hold = new Promise((resolve) => (release = resolve));
      await page.route(
        "**/api/conditional",
        async (r) => {
          await hold;
          await r.fulfill({ json: actual });
        },
        { times: 1 },
      );
      const sent = page.waitForRequest("**/api/conditional");
      await page.check("#assume");
      await page.click("#simulate");
      await sent;
      await input.fill("0x123");
      const reply = page.waitForResponse("**/api/conditional");
      release();
      await reply;
      await page.waitForLoadState("networkidle");
      await clean();
      await read();
      await input.fill("");
      await clean();
      await page.route("**/api/sandbox", (r) => r.fulfill({ status: 502, json: { error: "错证" } }), {
        times: 1,
      });
      await input.fill(addr);
      await page.click("#readBtn");
      await page.getByText("错证").waitFor();
      await clean();
      console.log("PASS", width, actual.hash, actual.localRoot);
      await page.close();
    }
  } finally {
    await b.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
