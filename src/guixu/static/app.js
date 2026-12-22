"use strict";

const $ = (id) => document.getElementById(id);
const owner =
  sessionStorage.getItem("guixu") ||
  Array.from(crypto.getRandomValues(new Uint8Array(32)), (n) => n.toString(16).padStart(2, "0")).join(
    "",
  );
sessionStorage.setItem("guixu", owner);

const stages = [
  ["wallet", "创建测试账户", "生成临时密钥，准备 10 测试 ETH 并部署钱包。"],
  ["key", "迁移与回滚", "切换到抗量子密钥，另行模拟迁移失败时的回滚。"],
  ["shield", "核验账户权限", "检查旧密钥和无关密钥能否控制账户。"],
  ["swap", "验证新密钥转账", "转出 0.01 测试 ETH，核对收款金额与手续费。"],
  ["file", "生成预演报告", "汇总资金变化、权限结果和交易凭据。"],
];
const events = [
  ["old_transfer", 0, "旧密钥试转"],
  ["deploy_wallet", 0, "部署测试钱包"],
  ["delegate", 0, "设置钱包委托"],
  ["atomic_rollback", 1, "模拟自检失败与回滚"],
  ["migrate", 1, "切换密钥并自检"],
  ["rollback_old_transfer", 2, "回滚后的旧密钥转账"],
  ["rollback_old_frame", 2, "回滚后的旧密钥帧交易"],
  ["rollback_clear", 2, "回滚后的撤销委托"],
  ["migrated_old_transfer", 2, "迁移后的旧密钥转账"],
  ["migrated_old_frame", 2, "迁移后的旧密钥帧交易"],
  ["migrated_clear", 2, "迁移后的撤销委托"],
  ["other_pq", 2, "无关密钥转账"],
  ["rollback_pq", 2, "回滚后的新密钥转账"],
  ["pq_transfer", 3, "新密钥试转"],
  ["report", 4, "生成报告"],
];
$("flow").innerHTML = stages
  .map(
    ([icon, label, info]) =>
      `<li><span><svg aria-hidden="true"><use href="#${icon}"/></svg></span><strong>${label}</strong><p>${info}</p><small>待开始</small></li>`,
  )
  .join("");

function chooseMode(test) {
  sessionStorage.setItem("guixu.mode", test ? "test" : "public");
  $("publicMode").setAttribute("aria-pressed", String(!test));
  $("testMode").setAttribute("aria-pressed", String(test));
  $("lookup").hidden = $("publicIntro").hidden = test;
  $("testArea").hidden = $("testIntro").hidden = $("historyBtn").hidden = !test;
  document.body.dataset.mode = test ? "test" : "public";
}
$("chooseSource").onclick = () => {
  $("sample").focus({ preventScroll: true });
  $("lookup").scrollIntoView({ block: "start" });
};
$("publicMode").onclick = () => chooseMode(false);
$("testMode").onclick = () => chooseMode(true);
chooseMode(sessionStorage.getItem("guixu.mode") === "test");

let current,
  timer,
  retryAction,
  generation = 0;
let posting = false;

async function api(path = "", method = "GET") {
  let response;
  try {
    response = await fetch("/api/jobs" + path, {
      method,
      cache: "no-store",
      headers: { "X-Guixu-Session": owner },
      signal: AbortSignal.timeout(6000),
    });
  } catch {
    throw new Error("无法连接本地服务，请确认服务已启动，再尝试恢复。");
  }
  if (!response.ok) {
    const error = new Error((await response.json()).error || "无法获取任务，请重试。");
    error.status = response.status;
    throw error;
  }
  return response;
}

function notice(message, action) {
  $("notice").hidden = !message;
  $("notice").firstElementChild.textContent = message || "";
  retryAction = action;
}

function render(job) {
  current = job;
  const running = job?.state === "running";
  const failed = job?.state === "failed";
  const passed = job?.state === "passed";
  const index = events.findIndex(([step]) => step === job?.step);
  const [, stage, operation] = events[index] || ["setup", 0, "启动本地执行器"];
  $("title").textContent = passed
    ? "迁移预演通过"
    : failed
      ? "预演未完成"
      : running
        ? "正在预演迁移"
        : "测试账户预演";
  $("description").textContent = passed
    ? `${job.summary.count} 步核验通过。新密钥已转出 ${job.summary.received} 测试 ETH，旧密钥的转账请求被拒绝。`
    : failed
      ? "中断步骤 · " + operation
      : running
        ? operation + "…"
        : "用临时测试账户切换到抗量子密钥，验证迁移后能否转账、旧密钥是否失效。";
  $("account").hidden = !job?.address;
  $("account").textContent = job?.address || "";
  $("hint").textContent = passed ? "报告保留 30 分钟，请及时下载" : "无需连接钱包，不消耗真实 ETH";
  $("start").hidden = passed || failed;
  $("start").disabled = running || posting;
  $("start").firstElementChild.textContent = running ? "正在执行，请稍候" : "使用测试账户预演";
  $("saveBtn").hidden = !passed;
  $("again").hidden = !passed;
  $("results").hidden = !passed;
  $("run").hidden = passed;
  notice(failed ? job.error : "", start);
  if (passed) {
    const s = job.summary;
    $("amount").textContent = s.received + " ETH";
    $("received").textContent = s.total + " ETH";
    $("fee").textContent = s.fee.toLocaleString("en-US") + " wei";
    $("tx").textContent = s.hash;
    $("recipient").textContent = s.recipient;
    $("balance").textContent = s.balance;
    $("jobId").textContent = job.id;
    $("results").querySelector("details").open = false;
    return;
  }
  $("counter").textContent = !job
    ? "共 14 步核验"
    : index < 0
      ? "准备阶段"
      : index === 14
        ? "核验结束"
        : `第 ${index + 1} / 14 步`;
  $("progress").hidden = !job;
  $("progress").value = Math.max(index, 0);
  Array.from($("flow").children).forEach((row, i) => {
    const state = !job || i > stage ? "" : i < stage ? "done" : failed ? "failed" : "active";
    row.className = state;
    row.lastElementChild.textContent = {
      active: "执行中",
      failed: "已中断",
      done: "已执行",
      "": "待开始",
    }[state];
  });
}

function select(job) {
  const stamp = ++generation;
  clearTimeout(timer);
  render(job);
  if (!job) return;
  if (job.state !== "running") {
    timer = setTimeout(
      () => {
        if (stamp !== generation) return;
        select(null);
        notice("这次预演已过期，可以创建新账户再次预演。", start);
      },
      Math.max(0, job.expires * 1000 - Date.now()),
    );
    return;
  }
  async function poll() {
    try {
      const updated = await (await api("/" + job.id)).json();
      if (stamp !== generation) return;
      if (updated.state !== job.state || updated.step !== job.step) {
        select(updated);
      } else {
        timer = setTimeout(poll, 350);
      }
    } catch (e) {
      if (stamp !== generation) return;
      if (e.status === 404) select(null);
      notice(e.message, restore);
    }
  }
  timer = setTimeout(poll, 250);
}

async function start() {
  if (posting) return;
  posting = true;
  clearTimeout(timer);
  ++generation;
  $("start").disabled = $("again").disabled = $("historyBtn").disabled = true;
  notice("");
  try {
    const job = await (await api("", "POST")).json();
    select(job);
  } catch (e) {
    notice(e.message, e.status ? start : restore);
  } finally {
    posting = false;
    $("start").disabled = current?.state === "running";
    $("again").disabled = $("historyBtn").disabled = false;
  }
}

async function restore() {
  const stamp = ++generation;
  clearTimeout(timer);
  $("start").disabled = true;
  try {
    const jobs = await (await api()).json();
    if (stamp === generation) select(jobs[0]);
  } catch (e) {
    if (stamp === generation) notice(e.message, restore);
  }
}

async function download(name) {
  const job = current;
  try {
    const file = await (await api("/" + job.id + "/" + name)).blob();
    const link = document.createElement("a");
    link.href = URL.createObjectURL(file);
    link.download = "GUIXU-" + job.id.slice(0, 10) + "-" + name;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 30000);
    notice("");
  } catch (e) {
    if (current?.id === job.id) notice(e.message, e.status === 404 ? restore : () => download(name));
  }
}

function dialog(history) {
  $("help").hidden = history;
  $("history").hidden = !history;
  $("dialogTitle").textContent = history ? "预演记录" : "使用帮助";
  $("dialog").showModal();
}

async function historyList() {
  const list = $("historyList");
  list.textContent = "正在读取…";
  dialog(true);
  try {
    const jobs = await (await api()).json();
    list.textContent = jobs.length ? "" : "还没有预演记录。";
    for (const job of jobs) {
      const item = document.createElement("button");
      const addr = job.address || job.id;
      const state = { passed: "通过", running: "执行中", failed: "已中断" }[job.state];
      const time = new Date(job.started * 1000).toLocaleTimeString("zh-CN");
      item.textContent = `${time}　${addr.slice(0, 8)}…${addr.slice(-5)}　${state} ↗`;
      item.onclick = () => {
        $("dialog").close();
        select(job);
      };
      list.append(item);
    }
  } catch (e) {
    list.textContent = e.message;
  }
}

async function health() {
  try {
    const info = await (await fetch("/api/health", { signal: AbortSignal.timeout(3500) })).json();
    if (info.service !== "guixu") throw new Error();
    if (info.engineReady === false) {
      $("network").textContent = "需安装 EELS 执行器";
      $("light").classList.add("offline");
      return;
    }
    $("network").textContent = "本地沙盒在线";
    $("light").classList.remove("offline");
  } catch {
    $("network").textContent = "本地服务离线";
    $("light").classList.add("offline");
  }
}
$("start").onclick = $("again").onclick = start;
$("saveBtn").onclick = () => download("report.html");
$("jsonBtn").onclick = () => download("migration.json");
$("retry").onclick = () => retryAction();
$("helpBtn").onclick = () => dialog(false);
$("historyBtn").onclick = historyList;
$("closeBtn").onclick = () => $("dialog").close();
health();
setInterval(health, 15000);
restore();

let revision = 0,
  frozen = null;
async function checkedRequest(path, headers, element, valid, timeout) {
  const id = crypto.randomUUID().replaceAll("-", "");
  const common = { "X-Guixu-Session": owner, "X-Guixu-Check": id };
  const start = performance.now();
  let pending = true,
    timer;
  element.setAttribute("aria-busy", "true");
  async function update() {
    if (!pending || !valid()) return;
    try {
      const res = await fetch("/api/progress", { headers: common, signal: AbortSignal.timeout(4000) });
      if (res.ok) {
        const { stage } = await res.json();
        if (pending && valid())
          element.textContent =
            stage + " · 已用 " + Math.floor((performance.now() - start) / 1000) + " 秒";
      }
    } catch {
      /* A missed progress update does not change the outcome. */
    }
    if (pending && valid()) timer = setTimeout(update, 1100);
  }
  timer = setTimeout(update, 600);
  try {
    return await fetch(path, {
      method: "POST",
      headers: { ...common, ...headers },
      signal: AbortSignal.timeout(timeout),
    });
  } finally {
    pending = false;
    clearTimeout(timer);
    if (valid()) element.removeAttribute("aria-busy");
  }
}
function clearReport() {
  $("statement").hidden = $("evidence").hidden = true;
  $("evidence").onclick = $("reportHtml").onclick = null;
  $("statementBody").replaceChildren();
}

function presentReport(data, valid) {
  // Exclude the server-side snapshot handle from both downloads.
  const { snapshot, ...record } = data;
  const json = JSON.stringify(record, null, 2);
  const report = $("statementBody");
  if (record.review.version !== 2) throw new Error("Unsupported local report version");
  renderStatement(report, record, json);
  function download(ext, body, mime) {
    if (!valid() || $("statement").hidden) return;
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([body], { type: mime }));
    link.download =
      [
        "GUIXU",
        record.sample || "mainnet",
        record.migration ? "local" : "snapshot",
        record.block,
        record.address,
      ].join("-") +
      "." +
      ext;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 30000);
  }
  $("reportHtml").onclick = () => {
    const css = Array.from(document.styleSheets)
      .flatMap((s) => Array.from(s.cssRules, (rule) => rule.cssText))
      .filter((s) => s.includes(".gx-report"))
      .join("\n");
    const html = `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
      <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'">
      <meta name="viewport" content="width=device-width,initial-scale=1">
      <title>归墟 · 本地报告</title><style>${css}</style></head><body>${report.outerHTML}</body></html>`;
    download("html", html, "text/html;charset=utf-8");
  };
  $("evidence").onclick = () => download("json", json, "application/json");
  $("reportHtml").hidden = false;
  $("statement").hidden = $("evidence").hidden = false;
}

function invalidate() {
  clearReport();
  ++revision;
  frozen = null;
  $("publicAddress").removeAttribute("aria-invalid");
  $("factDetails").open = false;
  $("readStatus").className = "";
  $("assume").disabled = false;
  $("readBtn").disabled = false;
  $("accountResult").hidden = $("conditional").hidden = $("evidence").hidden = true;
  $("assume").checked = false;
  $("simulate").disabled = true;
  $("evidence").onclick = null;
  for (const id of ["simulation", "facts", "bytecode", "readStatus", "boundAccount"]) {
    $(id).replaceChildren();
    $(id).removeAttribute("aria-busy");
  }
}
$("publicAddress").addEventListener("input", invalidate);
$("provider").addEventListener("change", invalidate);
$("discover").onchange = () => {
  invalidate();
  $("scopeHint").textContent = $("discover").checked
    ? "在 8 项基础查询之外筛选常用合约和近期事件，最多深入核验 6 组资产与授权。可能需要几分钟。"
    : "仅核对账户和 8 项基础查询，预演限于 ETH 和 WETH。";
};
$("sample").onchange = () => {
  invalidate();
  const archive = !!$("sample").value;
  $("publicAddress").value = "";
  $("publicAddress").disabled = $("liveOptions").hidden = $("nodeOptions").hidden = archive;
  $("archiveNotice").hidden = !archive;
  $("readBtn").textContent = archive ? "离线核对样本" : "构建并核对";
};
$("publicAddress").addEventListener("change", () => {
  if (frozen && frozen.address !== $("publicAddress").value.trim().toLowerCase()) invalidate();
});
$("addressForm").onsubmit = async (event) => {
  event.preventDefault();
  invalidate();
  const stamp = revision;
  const field = $("publicAddress");
  const address = field.value.trim();
  const provider = $("provider").value;
  const sample = $("sample").value;
  const scope = $("discover").checked ? "extended" : "basic";
  const status = $("readStatus");
  $("accountResult").hidden = true;
  $("facts").replaceChildren();
  $("bytecode").textContent = "";
  if (!sample && !/^0x[a-fA-F0-9]{40}$/.test(address)) {
    field.setAttribute("aria-invalid", "true");
    field.focus();
    status.className = "error";
    status.textContent = "请输入以 0x 开头的 42 位公开地址。未向节点发送请求。";
    return;
  }
  const valid = () =>
    revision === stamp && field.value.trim() === address && $("sample").value === sample;
  $("readBtn").disabled = true;
  status.textContent = sample
    ? "正在离线核对样本证明…"
    : "正在固定主网区块、补齐证明并在本地重放查询，可能需数分钟…";
  try {
    const response = sample
      ? await checkedRequest("/api/sample", { "X-Guixu-Sample": sample }, status, valid, 60000)
      : await checkedRequest(
          "/api/sandbox",
          { "X-Public-Address": address, "X-Guixu-Provider": provider, "X-Guixu-Assets": scope },
          status,
          valid,
          480000,
        );
    const data = await response.json();
    if (!valid()) return;
    const matches = sample
      ? data.source === "PUBLIC_ARCHIVE" && data.sample === sample
      : data.address === address.toLowerCase() &&
        !data.sample &&
        data.provider === $("provider").selectedOptions[0].textContent &&
        (scope !== "extended" || data.code !== "0x" || data.inventory?.status === "SCOPED");
    if (!response.ok || !matches || !data.review || data.sandbox?.status !== "VERIFIED_SCOPE") {
      status.className = "error";
      status.textContent = data.error || "服务版本未更新，请重新启动本地服务。";
      return;
    }
    const inventory = data.inventory;
    const limit =
      inventory?.status === "SCOPED"
        ? "额外核验 " +
          inventory.verified.length +
          " 组资产与授权。" +
          (inventory.unknown.length || inventory.skipped || inventory.scan.status !== "SCANNED"
            ? "存在未查明或超出范围的项目。"
            : "")
        : "";
    status.className = "verified";
    status.textContent =
      (sample ? "已离线核对历史样本 · " + data.sampleTitle : "已核对 " + data.provider + " 主网快照") +
      " · 区块 #" +
      data.block +
      "。" +
      limit +
      (data.kind === "普通账户候选" ? "尚未验证控制权。" : "当前账户类型仅支持只读核验。");
    const box = data.sandbox;
    for (const [key, value] of Object.entries({
      公开地址: data.address,
      账户类型: data.kind,
      主网区块: data.block,
      区块哈希: data.hash,
      "ETH 余额": data.eth,
      Nonce: data.nonce,
      代码长度: data.bytes + " 字节",
      已核验依赖: box.accounts + " 个账户（含输入地址） · " + box.slots + " 个存储槽",
      主网状态根: box.mainnetRoot,
      局部状态根: box.localRoot,
      只读重放: box.checks.length + " 项一致，以下为合约原始整数，未按代币精度换算",
      ...Object.fromEntries(box.checks.map((c) => [c.label, c.value])),
    })) {
      const row = document.createElement("div");
      const label = document.createElement("dt");
      const content = document.createElement("dd");
      label.textContent = key;
      content.textContent = value;
      row.append(label, content);
      $("facts").append(row);
    }
    $("bytecode").textContent = data.code;
    if (data.review) {
      if (
        data.mainnetRoot !== box.mainnetRoot ||
        data.localRoot !== box.localRoot ||
        data.initial.balance_wei !== data.balanceWei ||
        data.initial.nonce !== data.nonce
      ) {
        invalidate();
        status.textContent = "快照证据不一致，未生成报告。";
        return;
      }
      presentReport(data, valid);
    }
    $("accountResult").hidden = false;
    if (data.snapshot && data.code === "0x") {
      frozen = data;
      $("boundAccount").textContent =
        (sample ? "离线 · " : "") +
        data.address.slice(0, 8) +
        "…" +
        data.address.slice(-6) +
        " · #" +
        data.block +
        " · " +
        data.eth +
        " ETH";
      $("conditional").hidden = false;
    }
  } catch {
    if (valid()) {
      clearReport();
      status.className = "error";
      status.textContent = "连接超时或本机服务不可用，请重试。";
    }
  } finally {
    if (stamp === revision) $("readBtn").disabled = false;
  }
};

$("assume").onchange = () => {
  $("simulate").disabled = !$("assume").checked;
};
$("simulate").onclick = async () => {
  const source = frozen,
    stamp = revision;
  const valid = () =>
    source &&
    stamp === revision &&
    (source.sample
      ? source.sample === $("sample").value
      : !$("sample").value && source.address === $("publicAddress").value.trim().toLowerCase());
  if (!valid() || !$("assume").checked) return;
  $("simulate").disabled = $("assume").disabled = true;
  clearReport();
  const output = $("simulation");
  output.textContent = "正在离线核验快照、切换权限并检查回滚与转账…";
  try {
    const response = await checkedRequest(
      "/api/conditional",
      {
        "X-Snapshot": source.snapshot,
        "X-Block-Hash": source.hash,
        "X-Public-Address": source.address,
        "X-Assume-Authorization": "yes",
      },
      output,
      valid,
      180000,
    );
    const r = await response.json();
    if (!valid()) return;
    if (
      !response.ok ||
      !r.review ||
      r.address !== source.address ||
      r.hash !== source.hash ||
      r.block !== source.block ||
      r.localRoot !== source.sandbox.localRoot ||
      r.provider !== source.provider ||
      r.mainnetRoot !== source.sandbox.mainnetRoot ||
      r.executionChain !== 31337 ||
      (r.sample || "") !== (source.sample || "") ||
      r.source !== (source.sample ? "PUBLIC_ARCHIVE" : "MAINNET") ||
      r.initial.balance_wei !== source.balanceWei ||
      r.initial.nonce !== source.nonce
    ) {
      output.textContent = r.error || "快照不一致，已丢弃结果。";
      return;
    }
    presentReport(r, valid);
    const names = new Set(["ETH", ...r.assetResults.map((a) => a.item.symbol)]);
    if (r.assets?.WETH?.direct) names.add("WETH");
    output.textContent = r.review.title + " · " + [...names].join("、") + " 和费用明细见下方报告。";
  } catch {
    if (valid()) {
      clearReport();
      output.textContent = "预演中断或超时，未确认结果。";
    }
  } finally {
    if (valid()) {
      $("assume").disabled = false;
      $("assume").checked = false;
      $("simulate").disabled = true;
    }
  }
};
