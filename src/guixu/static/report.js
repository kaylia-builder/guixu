"use strict";

// Use the exact same nodes on screen and in the standalone, script-free HTML.
function renderStatement(article, record, json) {
  function add(parent, tag, text, cls) {
    const el = document.createElement(tag);
    if (text !== undefined) el.textContent = text;
    if (cls) el.className = cls;
    parent.append(el);
    return el;
  }
  function badge(parent, value) {
    add(parent, "span", value, "gx-state").dataset.state = value;
  }
  function rows(parent, items) {
    for (const { label, status, text, evidence } of items) {
      const row = add(parent, "div", undefined, "gx-row");
      add(row, "b", label);
      badge(row, status);
      const copy = add(row, "div", undefined, "gx-copy");
      add(copy, "p", text);
      if (evidence) add(copy, "code", evidence);
    }
  }
  const { overview, groups, title, positions, fees } = record.review;
  const conditional = overview.mode === "CONDITIONAL";
  const accountOnly = overview.mode === "ACCOUNT_ONLY";
  const head = add(article, "div", undefined, "gx-summary");
  if (record.executionHost === "INVITED_SERVER")
    add(head, "small", "邀请测试 · 在测试服务器的沙盒执行，尚未完成开发网实际迁移对照。");
  if (record.executionHost === "LOCAL_PREVIEW")
    add(head, "small", "邀请版 · 本机预览，尚未完成开发网实际迁移对照。");
  add(head, "small", "GUIXU  /  " + overview.source + "  ·  #" + record.block);
  add(head, "h2", title);
  add(head, "code", record.address);
  const metrics = add(head, "dl", undefined, "gx-metrics");
  function metric(label, value) {
    const metric = add(metrics, "div");
    add(metric, "dt", label);
    add(metric, "dd", value);
  }
  metric("快照余额", overview.balanceEth + " ETH");
  if (accountOnly) {
    metric("Nonce", record.nonce);
    metric("账户代码", record.bytes + " 字节");
  } else {
    metric(
      "有效授权",
      overview.activeGrants ? "已核验 " + overview.activeGrants + " 组" : "已查范围内未确认",
    );
    const fee = fees.migration;
    if (conditional && overview.injectedEth && overview.injectedEth !== "0")
      metric("沙盒注入", "+" + overview.injectedEth + " ETH");
    else if (fee?.chargedWei != null) metric("模拟切换费", fee.chargedWei + " wei");
    else metric("切换费用", conditional ? "未结算" : "未预演");
  }
  add(
    head,
    "p",
    conditional
      ? "仅在沙盒假设旧密钥授权。未验证真实控制权，链上状态未改变。"
      : "仅完成所列读取。未验证真实控制权，未执行权限切换。",
  );

  function group(name, position) {
    if (!groups[name]) return;
    const details = add(article, "details", undefined, position ? "gx-position" : "gx-group");
    details.dataset.group = name;
    const summary = add(details, "summary");
    const main = add(summary, "div");
    add(main, "b", name);
    if (position) {
      add(main, "small", position.balance + " · " + position.permission);
      const incomplete = Object.values(position.actions).find((x) =>
        ["失败", "仍有授权", "未知"].includes(x),
      );
      const settled = record.sandboxFunding?.tokens?.[position.contract] ? "沙盒到账" : "试转到账";
      const status =
        incomplete ||
        (position.transfer === "条件模拟"
          ? settled
          : position.actions.revoke === "条件模拟"
            ? "仅撤销"
            : conditional
              ? position.transfer
              : "只读");
      badge(summary, status);
    } else {
      const count = groups[name].length;
      add(summary, "small", count + " 项");
    }
    rows(details, groups[name]);
  }
  if (groups["风险与建议"]?.length) {
    const risks = add(article, "section", undefined, "gx-attention");
    add(risks, "h3", "风险与建议");
    rows(risks, groups["风险与建议"]);
  }

  if (conditional) {
    add(article, "h3", "迁移与 ETH");
    const branchList = add(article, "div", undefined, "gx-branches");
    for (const row of groups["迁移与 ETH"] || []) {
      const details = add(branchList, "details", undefined, "gx-branch");
      const label = add(details, "summary");
      add(label, "b", row.label);
      const status =
        row.status === "条件模拟"
          ? row.label.includes("回滚")
            ? "回滚生效"
            : row.label.includes("自检")
              ? "已模拟"
              : "试转到账"
          : row.status;
      badge(label, status);
      add(details, "p", row.text);
      if (row.evidence) add(details, "code", row.evidence);
    }
  }
  if (positions.length) {
    add(article, "h3", "资产与授权");
    add(article, "p", "按资产和授权对象分组。每组从独立副本开始，未列出的余额与权限未知。", "gx-note");
    for (const p of positions) group(p.group, p);
  }
  add(article, "h3", accountOnly ? "账户与核验范围" : "费用和核验范围");
  for (const name of ["费用与准备", "发现范围", "账户与资产", "前提与限制", "快照与证明"]) group(name);
  const raw = add(article, "details", undefined, "gx-raw");
  add(raw, "summary", accountOnly ? "展开账户核验记录" : "展开原始证据与费用明细");
  add(raw, "pre", json);
}
