"use strict";

// Only the balance-free report goes into portable files. Full evidence needs a separate request.
function migrationMatches(data, demo, expected, resume, provider) {
  const r = data.report;
  const titles = {
    SUCCESS: "🟢 条件迁移成功",
    LIMITED: "🟡 迁移成功，部分功能受限",
    FAILED: "🔴 迁移模拟失败",
    UNKNOWN: "⚪ 当前无法判断或暂不支持",
  };
  const rows = [6, 5, 8, 4, 6, 5];
  if (
    !r ||
    r.schema !== "guixu.migration.v1" ||
    r.sourceChain !== 1 ||
    r.executionChain !== 31337 ||
    !/^0x[a-f0-9]{40}$/.test(data.address) ||
    r.address !== data.address.slice(0, 6) + "…" + data.address.slice(-4) ||
    r.source !== (demo ? "PUBLIC_ARCHIVE" : "MAINNET") ||
    (!demo && (r.provider !== provider || (!resume && data.address !== expected))) ||
    r.assumedAuthorization !== true ||
    !Array.isArray(r.sections) ||
    r.sections.length !== rows.length ||
    !r.sections.every(
      (s, i) =>
        s?.rows?.length === rows[i] &&
        Array.isArray(s.notes) &&
        Array.isArray(s.headers) &&
        Array.isArray(s.rows) &&
        s.rows.every((row) => Array.isArray(row) && row.length === s.headers.length),
    ) ||
    r.sections[0].rows[0][1] !== r.address ||
    r.sections[1].rows[0][1] !== r.address ||
    !Object.hasOwn(titles, r.status) ||
    r.title !== titles[r.status] ||
    !r.original ||
    !r.funded
  )
    return false;
  if (r.status === "UNKNOWN") return true;
  if (
    !Number.isSafeInteger(r.block) ||
    !/^0x[a-f0-9]{64}$/i.test(r.hash) ||
    r.eligible !== true ||
    r.proof?.accounts !== 1 ||
    r.proof.slots !== 0 ||
    !r.proof.localRoot ||
    !r.original?.migration
  )
    return false;
  const { migration, rollback, small_probe: small, native_probe: large } = r.original;
  if (r.status === "FAILED")
    return ["REJECTED", "FRAME_FAILED", "FRAME_GAS_LIMIT_REACHED"].includes(migration.status);
  if (migration.status !== "SUCCESS" || rollback?.restored !== true || !small || !large) return false;
  if (r.status === "LIMITED") return small.status !== "SUCCESS" || large.status !== "SUCCESS";
  const settled = (step, value) =>
    step?.status === "SUCCESS" && step.amount_wei === value && step.received_wei === value;
  const shortfall =
    ["INSUFFICIENT_TRANSFER_BALANCE", "INSUFFICIENT_AFTER_GAS_RESERVATION"].includes(large.status) &&
    large.funding === large.status &&
    large.amount_wei === "10000000000000000" &&
    large.received_wei === "0";
  return (
    !r.incomplete &&
    settled(small, "10000000000000") &&
    (settled(large, "10000000000000000") ||
      (shortfall &&
        r.funded.migration?.status === "SUCCESS" &&
        r.funded.rollback?.restored === true &&
        settled(r.funded.native_probe, "10000000000000000")))
  );
}

function renderMigration(article, report, json, getEvidence) {
  function add(parent, tag, text, cls) {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text != null) el.textContent = text;
    parent.append(el);
    return el;
  }
  function table(parent, section) {
    const table = add(parent, "table");
    table.setAttribute("aria-label", section.title);
    const head = add(add(table, "thead"), "tr");
    for (const title of section.headers) add(head, "th", title).scope = "col";
    const body = add(table, "tbody");
    for (const row of section.rows) {
      const line = add(body, "tr");
      row.forEach((text, index) => {
        const cell = add(line, index ? "td" : "th");
        if (!index) cell.scope = "row";
        if (section.title === "技术依据" && !index && /^EIP-\d+$/.test(text)) {
          const link = add(cell, "a", text);
          link.href = "https://eips.ethereum.org/EIPS/" + text.toLowerCase();
          link.target = "_blank";
          link.rel = "noopener noreferrer";
        } else cell.textContent = text;
        if (/^[✅⚠❌]/u.test(text))
          cell.className = text.startsWith("✅") ? "pass" : text.startsWith("❌") ? "fail" : "warn";
      });
    }
  }
  const example = report.source === "PUBLIC_ARCHIVE";
  article.classList.add("gx-migration");
  const intro = add(article, "div", null, "gx-lead");
  intro.dataset.result = report.status;
  const meta = add(intro, "small", null, "gx-meta");
  for (const label of [
    "归墟 GUIXU",
    example ? "公开样本" : report.proof ? "主网快照" : "主网查询",
    report.address,
    report.eligible ? "普通账户候选" : report.kind,
    "预演于 " + report.time.slice(0, 10),
  ])
    add(meta, "span", label);
  add(intro, "h2", "Ethereum 抗量子迁移预演报告");
  const result = add(intro, "div", null, "gx-verdict");
  add(result, "span", "预演结果");
  add(result, "strong", report.title);
  add(intro, "p", report.conclusion);
  add(intro, "p", report.notice, "gx-notice");
  const grid = add(article, "div", null, "gx-sections");
  for (const [idx, section] of report.sections.entries()) {
    const pro = idx === 5;
    const part = add(
      pro ? article : grid,
      pro ? "details" : "section",
      null,
      pro ? "gx-technical" : "gx-part",
    );
    const heading = add(part, pro ? "summary" : "h3");
    const line = add(heading, "span");
    add(line, "b", "0" + (idx + 1));
    add(line, "span", section.title);
    const content = pro ? add(part, "div", null, "gx-pro") : part;
    table(content, section);
    if (idx === 2 && section.notes.length) add(content, "h4", "验证说明");
    if (idx === 4) add(content, "h4", "建议");
    for (const [n, note] of section.notes.entries()) {
      add(content, "p", note, idx === 4 && n === 1 ? "gx-warning" : "");
    }
    if (!pro) continue;
    add(content, "h4", "区块哈希与状态证明范围");
    add(
      content,
      "p",
      report.provider +
        " · " +
        (example ? "历史归档" : "主网只读查询") +
        " · " +
        report.time.replace("T", " ").replace("+00:00", " UTC"),
    );
    if (report.proof) {
      const proof = report.proof;
      add(
        content,
        "p",
        "已验证 " +
          proof.accounts +
          " 个账户和 " +
          proof.slots +
          " 个存储槽。" +
          (proof.localRoot ? "账户自身无代码，存储为空。" : "未完成账户导入。"),
      );
      for (const [key, value] of [
        ["区块哈希", report.hash],
        ["主网状态根", proof.mainnetRoot],
        ["账户存储根", proof.storageRoot],
        ["副本状态根", proof.localRoot],
      ]) {
        if (value) add(content, "code", key + "　" + value);
      }
    } else add(content, "p", "尚未核实账户证明。");
    add(content, "code", "EELS Bogota　" + report.revision);
    add(content, "h4", "交易帧执行记录与 Gas 明细");
    if (report.base_fee_wei != null)
      add(
        content,
        "p",
        "区块基础费 " + report.base_fee_wei + " wei / Gas，优先费为零。各次试转独立计费，不能直接相加。",
      );
    const names = {
      migration: "密钥切换与自检",
      rollback: "故障回滚对照",
      small_probe: "小额试转 · 0.00001 ETH",
      native_probe: "试转 · 0.01 ETH",
    };
    if (!report.original.migration) add(content, "p", "未取得可核验的执行记录。");
    for (const [label, branch] of [
      ["原余额", report.original],
      ["补充测试资金后", report.funded],
    ]) {
      if (!branch.migration) continue;
      const branchView = add(content, "div", null, "gx-trace");
      add(branchView, "strong", label);
      for (const [key, step] of Object.entries(branch)) {
        const row = add(branchView, "div");
        const detail = step.frames.map(
          (f, i) =>
            "帧 " +
            (i + 1) +
            " " +
            (f.status === "0x1" ? "通过" : f.status === "0x2" ? "跳过" : "失败") +
            " · " +
            f.gasUsed.toLocaleString("en-US") +
            " Gas",
        );
        add(row, "b", names[key]);
        add(row, "span", step.gasUsed.toLocaleString("en-US") + " Gas · " + step.fee_wei + " wei");
        add(row, "small", detail.join("　") || "交易未获接纳，未结算。");
      }
    }
    const rb = report.original.rollback;
    add(content, "h4", "回滚证据");
    add(
      content,
      "p",
      rb?.restored
        ? "故障对照中，末帧耗尽限定的 1 Gas，委托和存储已恢复。交易计数从 " +
            rb.nonceBefore +
            " 变为 " +
            rb.nonceAfter +
            "。"
        : "本次未能确认回滚。",
    );
    if (rb?.transactionHash) add(content, "code", "沙盒交易哈希　" + rb.transactionHash);
    const raw = add(content, "details", null, "gx-raw");
    add(raw, "summary", "原始 JSON（已隐藏完整地址与余额）");
    add(raw, "pre", json);
    if (getEvidence) {
      const controls = add(content, "div", null, "gx-proof-download");
      controls.dataset.online = "true";
      const btn = add(controls, "button", "下载完整证据 JSON");
      btn.id = "fullEvidence";
      btn.type = "button";
      const warning = add(
        controls,
        "small",
        "含完整公开地址、ETH 余额和账户证明，仅在完成后 5 分钟内提供。",
      );
      warning.id = "evidenceNote";
      btn.setAttribute("aria-describedby", warning.id);
      const message = add(controls, "small", "");
      message.setAttribute("role", "status");
      btn.onclick = () => getEvidence(btn, message);
    }
  }
}
