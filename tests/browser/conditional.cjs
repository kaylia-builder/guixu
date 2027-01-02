const { chromium } = require("playwright");
const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
(async () => {
  const b = await chromium.launch({ executablePath: process.env.CHROMIUM });
  try {
    const p = await b.newPage({ viewport: { width: 390, height: 844 } });
    const offline = process.env.OFFLINE_PORT;
    const count = offline ? 3 : 8;
    await p.goto("http://127.0.0.1:" + (offline || process.env.GUIXU_PORT || 8765) + "/");
    const exchange = "0x28c6c06298d514db089934071355e5743bf21d60";
    const dead = "0x" + "0".repeat(36) + "dead";
    const [addr, other] = process.env.DEAD === "1" ? [dead, exchange] : [exchange, dead];
    const input = p.locator("#publicAddress");
    await p.click("#assetMode");
    assert.ok(await p.isChecked("#discover"));
    const extended = !offline && process.env.GUIXU_EXTENDED === "1";
    if (!extended) await p.uncheck("#discover");
    assert.ok(await p.isVisible("#provider"));
    if (process.env.GUIXU_PROVIDER) await p.selectOption("#provider", process.env.GUIXU_PROVIDER);
    const provider = await p.inputValue("#provider");
    const providerName = provider === "drpc" ? "dRPC" : "PublicNode";
    assert.ok((await p.innerText("#lookup")).includes(providerName));
    async function race(route, action, body) {
      let release;
      const hold = new Promise((r) => (release = r));
      await p.route(
        "**/api/" + route,
        async (r) => {
          await hold;
          await r.fulfill({ json: body });
        },
        { times: 1 },
      );
      const sent = p.waitForRequest("**/api/" + route);
      await action();
      await sent;
      await input.fill(other);
      const done = p.waitForResponse("**/api/" + route);
      release();
      await done;
      await p.waitForLoadState("networkidle");
      assert.equal(await p.innerText("#readStatus"), "");
      assert.equal(await p.innerText("#simulation"), "");
      assert.ok(await p.isHidden("#accountResult"));
    }
    await input.fill(addr);
    await race("sandbox", () => p.click("#readBtn"), {
      address: addr,
      sandbox: { status: "VERIFIED_SCOPE", checks: [] },
    });
    await input.fill(addr);
    await p.click("#readBtn");
    await p.waitForFunction(() => !document.querySelector("#readBtn").disabled, null, {
      timeout: 500000,
    });
    console.log(await p.innerText("#readStatus"));
    assert.ok(await p.isVisible("#conditional"));
    assert.ok((await p.innerText("#conditional")).includes(addr.slice(-6)));
    const { readProfile } = JSON.parse(await p.textContent("#statementBody pre"));
    const expected = ["hydrate", ...(extended ? ["discover"] : []), "proofs", "replay"];
    assert.deepEqual(Object.keys(readProfile.stages), ["account", ...expected]);
    assert.ok(expected.includes(readProfile.slowestStage));
    const times = expected.map((name) => readProfile.stages[name].elapsedMs);
    assert.ok(times.every((ms) => Number.isSafeInteger(ms) && ms >= 0));
    assert.equal(readProfile.stages[readProfile.slowestStage].elapsedMs, Math.max(...times));
    assert.ok(await p.isDisabled("#simulate"));
    await p.check("#assume");
    const stages = [];
    p.on("response", async (r) => {
      if (r.url().endsWith("/api/progress") && r.ok()) stages.push((await r.json()).stage);
    });
    await p.click("#simulate");
    await p.waitForFunction(() => !document.querySelector("#assume").disabled, null, {
      timeout: 180000,
    });
    console.log(await p.innerText("#simulation"));
    assert.ok(await p.isVisible("#evidence"));
    assert.ok(
      stages.some((s) => /切换|回滚|ETH|快照/.test(s)),
      JSON.stringify(stages),
    );
    assert.equal(await p.isChecked("#assume"), false);
    const wait = p.waitForEvent("download");
    await p.click("#evidence");
    const f = await wait;
    const data = JSON.parse(await fs.readFile(await f.path(), "utf8"));
    assert.deepEqual(data.readProfile, readProfile);
    assert.equal(data.address, addr);
    assert.equal(data.executionChain, 31337);
    assert.equal(data.provider, providerName);
    if (extended) {
      assert.equal(data.inventory.status, "SCOPED");
      assert.equal(data.inventory.scan.lastBlock, data.block);
      assert.equal(data.inventory.verified.length, data.assetResults.length);
      assert.ok(data.assetResults.some((a) => a.status === "VERIFIED"));
      console.log(data.assetResults.map((a) => [a.item.symbol, a.status]));
    } else assert.equal(data.inventory, null);
    assert.equal(data.migration.status, "SUCCESS");
    assert.equal(data.views, count);
    assert.equal(data.rollback.status, "FRAME_GAS_LIMIT_REACHED");
    assert.deepEqual(data.rollback.frames, ["0x1", "0x1", "0x1", "0x1", "0x0"]);
    assert.deepEqual(data.rollback.before.storage, data.rollback.after.storage);
    assert.equal(data.rollback.before.code, data.rollback.after.code);
    assert.equal(
      BigInt(data.migration.before.balance_wei),
      BigInt(data.initial.balance_wei) + BigInt(data.sandboxFunding.added_wei),
    );
    assert.equal(data.checks.length, count);
    assert.deepEqual(data.migration.before, data.rollback.before);
    const baseline = data.assets.WETH;
    let w = baseline;
    if (baseline.status === "IN_ASSET_RESULTS") {
      const row = data.assetResults[baseline.index];
      assert.equal(row.item.symbol, "WETH");
      assert.equal(row.item.operator, "0x000000000022d473030f116ddee9f6b43ac78ba3");
      assert.equal(
        data.review.positions.filter(
          (p) => p.contract === row.item.contract && p.operator === row.item.operator,
        ).length,
        1,
      );
      w = row.operations;
    }
    assert.equal(w.direct.status, "SETTLED");
    assert.match(await p.innerText("#simulation"), /WETH/);
    if (addr === dead) {
      assert.equal(w.direct.status, "SETTLED");
      assert.equal(BigInt(w.direct.before.sender) - BigInt(w.direct.after.sender), 1n);
      assert.equal(BigInt(w.direct.after.receiver) - BigInt(w.direct.before.receiver), 1n);
      assert.deepEqual(w.rollback.before, w.rollback.after);
      assert.deepEqual(
        w.rollback.receipt.frameReceipts.map((f) => f.status),
        ["0x1", "0x1", "0x1", "0x0"],
      );
    }
    assert.match(data.hash, /^0x[0-9a-f]{64}$/);
    if (offline) {
      assert.equal(data.block, 26678841);
      console.log("OFFLINE_PUBLIC_PROOFS");
    }
    assert.ok(!JSON.stringify(data).includes("secretKey"));
    const out = process.env.GUIXU_OUTPUT || ".guixu/acceptance";
    await fs.mkdir(out, { recursive: true });
    const path =
      out +
      "/" +
      (offline ? "offline-" : "") +
      (addr === dead ? "dead" : "exchange") +
      "-browser-" +
      data.block +
      ".json";
    await f.saveAs(path);
    assert.deepEqual(JSON.parse(await fs.readFile(path, "utf8")), data);
    console.log(data.block, data.hash, data.localRoot);
    assert.equal(data.small_probe.receiver_delta_wei, "10000000000000");
    assert.equal(data.native_probe.receiver_delta_wei, "10000000000000000");
    assert.equal(await p.evaluate(() => document.body.scrollWidth), 390);
    await p.check("#assume");
    await race("conditional", () => p.click("#simulate"), data);
    assert.ok(await p.isHidden("#evidence"));
    await p.selectOption("#provider", provider === "drpc" ? "publicnode" : "drpc");
    assert.equal(await p.innerText("#simulation"), "");
    assert.ok(await p.isHidden("#statement"));
    console.log("PASS");
  } finally {
    await b.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
