"use strict";

const $ = (id) => document.getElementById(id);
const invited = document.documentElement.dataset.host === "invited";
const preview = document.documentElement.dataset.host === "preview";
const pilot = invited || preview;
const expectedHost = preview ? "LOCAL_PREVIEW" : "INVITED_SERVER";
const liveAllowed = !pilot || document.documentElement.dataset.live === "yes";
const migrationReady = typeof migrationMatches === "function" && typeof renderMigration === "function";
const interrupted = invited
  ? "无法连接测试服务器，请确认网络和邀请登录状态，刷新页面后重试。"
  : "无法连接本地服务，请确认服务已启动，再尝试恢复。";
function failure(response, body, fallback) {
  if (body.error) return body.error;
  if (response.status === 403)
    return invited
      ? "未能确认页面来源或邀请身份，请从邀请链接重新登录。"
      : "未能确认页面来源，请从本机入口重新打开归墟。";
  return fallback;
}
function request(url, options = {}) {
  // Addresses and tab identifiers must stay on the current origin, even on a login redirect.
  // WebKit can otherwise send Origin: null for same-origin POSTs under no-referrer.
  return fetch(url, {
    ...options,
    cache: "no-store",
    mode: "same-origin",
    redirect: "error",
    referrerPolicy: options.method === "POST" ? "same-origin" : "no-referrer",
  });
}
const owner =
  sessionStorage.getItem("guixu") ||
  Array.from(crypto.getRandomValues(new Uint8Array(32)), (n) => n.toString(16).padStart(2, "0")).join(
    "",
  );
sessionStorage.setItem("guixu", owner);
if (pilot) {
  $("network").textContent = preview ? "本机预览" : "邀请测试";
  $("pilotNotice").hidden = false;
  if (preview) {
    $("pilotNotice").querySelector("strong").textContent = "邀请版 · 本机预览";
    $("pilotNotice").querySelector("p").textContent =
      "预演只在本机沙盒运行。尚未完成开发网实际迁移对照，预演结果不保证主网迁移成功。";
    $("accessInfo").hidden = true;
  } else {
    $("archiveNotice").textContent =
      "测试服务器将核对固定区块的公开证明，不查询主网。样本无法代表当前持仓或真实控制权。";
  }
  $("liveHelp").hidden = !liveAllowed;
}

$("clearBtn").onclick = () => {
  $("clearError").textContent = "";
  $("clearDialog").showModal();
};
$("cancelClear").onclick = () => $("clearDialog").close();
$("clearDialog").oncancel = (event) => {
  if ($("clearNow").disabled) event.preventDefault();
};
$("clearNow").onclick = async () => {
  $("clearNow").disabled = $("cancelClear").disabled = true;
  try {
    const response = await request("/api/clear", {
      method: "POST",
      headers: { "X-Guixu-Session": owner },
      signal: AbortSignal.timeout(8000),
    });
    const body = await response.json();
    if (!response.ok || body.cleared !== true) {
      $("clearError").textContent = failure(response, body, "未能确认清除，请稍后重试。");
      return;
    }
    invalidate();
    clearTimeout(timer);
    ++generation;
    sessionStorage.removeItem("guixu");
    sessionStorage.removeItem("guixu.mode");
    sessionStorage.setItem("guixu.cleared", "1");
    location.replace("/");
  } catch {
    $("clearError").textContent = "未能确认清除。" + interrupted;
  } finally {
    $("clearNow").disabled = $("cancelClear").disabled = false;
  }
};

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

let assetInspection = false;
function chooseMode(test) {
  $("rpcConsent").checked = false;
  sessionStorage.setItem("guixu.mode", test ? "test" : "public");
  $("publicMode").setAttribute("aria-pressed", String(!test && !$("sample").value && !assetInspection));
  $("testMode").setAttribute("aria-pressed", String(test));
  $("lookup").hidden = $("publicIntro").hidden = test;
  $("testArea").hidden = $("testIntro").hidden = $("historyBtn").hidden = !test;
  document.body.dataset.mode = test ? "test" : "public";
}
function switchSource(sample, assets = false) {
  assetInspection = assets;
  chooseMode(false);
  $("sample").value = sample;
  $("sample").onchange();
  if (assets) {
    $("discover").checked = true;
    $("discover").onchange();
  }
  $(sample ? "sample" : "publicAddress").focus({ preventScroll: true });
  $("lookup").scrollIntoView({ block: "start" });
}
$("demoMode").onclick = () => switchSource("erc721");
$("assetMode").hidden = !liveAllowed;
$("assetMode").onclick = () => switchSource("", true);
$("publicMode").onclick =
  $("backToWallet").onclick =
  $("backToMigration").onclick =
    () => {
      if ($("sample").value || assetInspection) switchSource("");
      else chooseMode(false);
    };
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
    response = await request("/api/jobs" + path, {
      method,
      cache: "no-store",
      headers: { "X-Guixu-Session": owner },
      signal: AbortSignal.timeout(6000),
    });
  } catch {
    throw new Error(interrupted);
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    const error = new Error(failure(response, body, interrupted));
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
  const [, stage, operation] = events[index] || ["setup", 0, "启动沙盒执行器"];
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
  $("clearSuccess").hidden = true;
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
    const info = await (await request("/api/health", { signal: AbortSignal.timeout(6000) })).json();
    if (info.service !== "guixu") throw new Error();
    if (info.engineReady === false) {
      $("network").textContent = "需安装 EELS 执行器";
      $("light").classList.add("offline");
      return;
    }
    $("network").textContent = preview ? "本机预览在线" : invited ? "邀请测试在线" : "本地沙盒在线";
    $("light").classList.remove("offline");
  } catch {
    $("network").textContent = invited ? "请检查邀请或网络" : "本地服务离线";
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

const pendingKey = "guixu.rehearsal";
const savedTicket = sessionStorage.getItem(pendingKey);
let revision = 0,
  frozen = null;
async function checkedRequest(path, headers, element, valid, timeout, ticket) {
  const id = ticket?.id || crypto.randomUUID().replaceAll("-", "");
  const asynchronous = pilot || !!ticket;
  const common = { "X-Guixu-Session": owner, "X-Guixu-Check": id };
  const start = performance.now();
  let pending = true,
    timer;
  element.setAttribute("aria-busy", "true");
  const signal = AbortSignal.timeout(timeout);
  function showStage(stage) {
    if (pending && valid())
      element.textContent = stage + " · 已用 " + Math.floor((performance.now() - start) / 1000) + " 秒";
  }
  async function update() {
    if (!pending || !valid()) return;
    try {
      const res = await request("/api/progress", { headers: common, signal: AbortSignal.timeout(4000) });
      if (res.ok) {
        const { stage } = await res.json();
        showStage(stage);
      }
    } catch {
      /* A missed progress update does not change the outcome. */
    }
    if (pending && valid()) timer = setTimeout(update, 1100);
  }
  async function outcome() {
    // Retry only status reads. Replaying the initial POST could trigger a second RPC job.
    for (let retry = 0; ; retry++) {
      const remaining = timeout - (performance.now() - start);
      if (!valid() || remaining <= 0) throw new Error("Check expired");
      try {
        return await request("/api/outcome", {
          headers: common,
          signal: AbortSignal.timeout(Math.min(12000, Math.ceil(remaining))),
        });
      } catch (error) {
        if (retry >= 2 || !valid()) throw error;
        showStage("连接中断，正在恢复进度，不会重复提交");
        await new Promise((resolve) => setTimeout(resolve, 1000 * (retry + 1)));
      }
    }
  }
  if (!asynchronous) timer = setTimeout(update, 600);
  try {
    let response = ticket?.resume
      ? await outcome()
      : await request(path, {
          method: "POST",
          headers: { ...common, ...headers },
          signal,
        });
    while (asynchronous && response.status === 202) {
      showStage((await response.json()).stage);
      await new Promise((resolve) => setTimeout(resolve, 900));
      response = await outcome();
    }
    return response;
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
  $("statementBody").classList.remove("gx-migration");
  $("factDetails").hidden = false;
  $("evidence").textContent = "下载证据 JSON";
}

function presentReport(data, valid, ticket) {
  // Exclude the server-side snapshot handle from both downloads.
  const { snapshot, ...record } = ticket ? data.report : data;
  const json = JSON.stringify(record, null, 2);
  const report = $("statementBody");
  if (ticket) {
    $("reportTitle").textContent = "以太坊账户抗量子迁移预演报告";
    $("factDetails").hidden = true;
    $("evidence").textContent = "下载报告 JSON";
    renderMigration(report, record, json, data.hasEvidence ? fullEvidence : null);
  } else {
    $("reportTitle").textContent =
      (record.sample ? "离线案例" : "钱包") + (record.migration ? "预演报告" : "检测报告");
    if (record.review.version !== 2) throw new Error("Unsupported local report version");
    renderStatement(report, record, json);
  }
  function download(ext, body, mime) {
    if (!valid() || $("statement").hidden) return;
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([body], { type: mime }));
    link.download = ticket
      ? [
          "GUIXU",
          ticket.source === "demo" ? "demo" : "migration",
          record.block || "unknown",
          record.address,
        ].join("-") +
        "." +
        ext
      : [
          "GUIXU",
          record.sample || "mainnet",
          record.migration ? (invited ? "invited" : "local") : "snapshot",
          record.block,
          record.address,
        ].join("-") +
        "." +
        ext;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 30000);
  }
  async function fullEvidence(button, message) {
    if (!valid()) return;
    message.textContent = "";
    button.disabled = true;
    try {
      const response = await request("/api/evidence", {
        headers: { "X-Guixu-Session": owner, "X-Guixu-Check": ticket.id },
        signal: AbortSignal.timeout(12000),
      });
      const raw = await response.json();
      if (!valid()) return;
      if (
        !response.ok ||
        raw.snapshot?.address !== data.address ||
        raw.snapshot?.header?.hash !== record.hash ||
        JSON.stringify(raw.report) !== JSON.stringify(record)
      ) {
        message.textContent = failure(response, raw, "无法绑定本次预演证据，请重新预演。");
        return;
      }
      download("evidence.json", JSON.stringify(raw, null, 2), "application/json");
    } catch {
      if (valid()) message.textContent = interrupted;
    } finally {
      button.disabled = false;
    }
  }
  $("reportHtml").onclick = () => {
    const css = Array.from(document.styleSheets)
      .flatMap((s) => Array.from(s.cssRules, (rule) => rule.cssText))
      .filter((s) => s.includes(".gx-report"))
      .join("\n");
    const copy = report.cloneNode(true);
    for (const el of copy.querySelectorAll("[data-online]")) el.remove();
    for (const details of copy.querySelectorAll("details")) details.open = false;
    const html = `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
      <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'">
      <meta name="viewport" content="width=device-width,initial-scale=1">
      <title>归墟 · 预演报告</title><style>${css}</style></head><body>${copy.outerHTML}</body></html>`;
    download("html", html, "text/html;charset=utf-8");
  };
  $("evidence").onclick = () => download("json", json, "application/json");
  $("reportHtml").hidden = false;
  $("statement").hidden = $("evidence").hidden = false;
}

function invalidate() {
  sessionStorage.removeItem(pendingKey);
  $("resumeRead").hidden = true;
  $("demoRehearsal").disabled = false;
  $("rpcConsent").checked = false;
  $("clearSuccess").hidden = true;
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
function privacy() {
  const provider = $("provider").selectedOptions[0].textContent;
  $("privacy").textContent =
    (invited
      ? "地址经 Cloudflare 和测试服务器发送至 " + provider + "，节点可见服务器出口 IP。"
      : "本机将地址发送至 " + provider + "，节点可见你的出口 IP。") +
    (assetInspection ? "快照最多保留 10 分钟。" : "本次只核验账户，报告和证明暂存 5 分钟。") +
    "第三方日志按各自政策保留。";
}
$("provider").onchange = () => {
  invalidate();
  privacy();
};
privacy();
$("discover").onchange = () => {
  invalidate();
  $("scopeHint").textContent = $("discover").checked
    ? "在 8 项基础查询之外筛选常用合约和近期事件，最多深入核验 6 组资产与授权。可能需要几分钟。"
    : "仅核对账户和 8 项基础查询，预演限于 ETH 和 WETH。";
};
$("sample").onchange = () => {
  invalidate();
  const archive = !!$("sample").value;
  const basic = !archive && !assetInspection;
  $("addressForm").hidden = basic && !migrationReady;
  $("versionNotice").hidden = !basic || migrationReady;
  if (invited && !migrationReady)
    $("versionNotice").textContent = "迁移报告组件未加载。请刷新页面或稍后重试。";
  $("publicAddress").value = "";
  $("publicAddress").disabled = $("liveOptions").hidden = archive || !liveAllowed;
  $("walletUnavailable").hidden = liveAllowed || archive;
  $("readBtn").hidden = !liveAllowed && !archive;
  $("assetOptions").hidden = !assetInspection;
  $("consentLabel").hidden = !basic && !pilot;
  $("consentText").textContent = basic
    ? "我同意本次只读查询，并理解旧密钥授权仅为沙盒假设"
    : "我同意将此地址发送至所选节点，进行本次只读检测";
  $("demoRehearsal").hidden = $("demoHint").hidden = !basic;
  $("backToMigration").hidden = !assetInspection;
  if (!assetInspection) $("discover").checked = false;
  privacy();
  $("archiveOptions").hidden = !archive;
  $("demoMode").hidden = archive;
  $("publicIntro").querySelector("h1").textContent = archive
    ? "离线演示"
    : assetInspection
      ? "资产与授权检测"
      : "抗量子迁移预演";
  $("publicIntro").querySelector("p").textContent = archive
    ? "仅复核历史案例，不查询你的钱包，也不访问主网。"
    : assetInspection
      ? "独立核验资产与授权，按需预演沙盒中的资产操作。"
      : liveAllowed
        ? "输入以太坊公开地址，在账户副本中模拟密钥切换，查看迁移报告。"
        : "用公开样本在账户副本中模拟密钥切换，查看迁移报告。";
  $("readBtn").textContent = archive ? "核对历史案例" : assetInspection ? "开始检测" : "开始预演";
  $("publicMode").setAttribute("aria-pressed", String(document.body.dataset.mode === "public" && basic));
};
$("sample").value = "";
$("sample").onchange();
if (sessionStorage.getItem("guixu.cleared")) {
  sessionStorage.removeItem("guixu.cleared");
  $("clearSuccess").hidden = false;
}
document.documentElement.dataset.ready = "true";
$("publicAddress").addEventListener("change", () => {
  if (frozen && frozen.address !== $("publicAddress").value.trim().toLowerCase()) invalidate();
});
$("addressForm").onsubmit = async (event) => {
  event.preventDefault();
  const consent = $("rpcConsent").checked;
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
    if (/^(0x)?[a-f0-9]{64}$/i.test(address) || address.split(/\s+/).length >= 12) {
      field.value = "";
      status.textContent =
        "内容可能含有私钥或助记词，已清空输入框。未向节点发送请求。请只粘贴公开地址。";
    } else {
      status.textContent = "请输入以 0x 开头的 42 位公开地址。未向节点发送请求。";
    }
    return;
  }
  if (!sample && (pilot || !assetInspection) && (!liveAllowed || !consent)) {
    status.className = "error";
    status.textContent = liveAllowed
      ? "请先确认本次查询的数据去向和模拟前提。未向节点发送请求。"
      : "本站已暂停钱包检测。";
    if (liveAllowed) $("rpcConsent").focus();
    return;
  }
  if (!sample && !assetInspection) return startRehearsal(provider);
  const valid = () =>
    revision === stamp && field.value.trim() === address && $("sample").value === sample;
  $("readBtn").disabled = true;
  status.textContent = sample
    ? "正在核对样本证明…"
    : "正在固定主网区块并核实账户信息，完整检测可能需要几分钟…";
  status.scrollIntoView({ block: "nearest" });
  try {
    const response = sample
      ? await checkedRequest("/api/sample", { "X-Guixu-Sample": sample }, status, valid, 60000)
      : await checkedRequest(
          "/api/sandbox",
          {
            "X-Public-Address": address,
            "X-Guixu-Provider": provider,
            "X-Guixu-Assets": scope,
            ...(pilot ? { "X-Guixu-Consent": "rpc" } : {}),
          },
          status,
          valid,
          480000,
        );
    const data = await response.json();
    if (!valid()) return;
    const accountOnly =
      !sample &&
      data.review?.overview?.mode === "ACCOUNT_ONLY" &&
      data.accountOnly &&
      !data.snapshot &&
      !data.sandbox &&
      !data.migration &&
      /^0x[a-f0-9]{64}$/i.test(data.storageRoot) &&
      /^0x[a-f0-9]{64}$/i.test(data.mainnetRoot);
    const matches = sample
      ? data.source === "PUBLIC_ARCHIVE" && data.sample === sample
      : data.address === address.toLowerCase() &&
        data.source === "MAINNET" &&
        data.sourceChain === 1 &&
        !data.sample &&
        data.provider === $("provider").selectedOptions[0].textContent &&
        (accountOnly ||
          scope !== "extended" ||
          data.code !== "0x" ||
          data.inventory?.status === "SCOPED");
    if (
      !response.ok ||
      !matches ||
      (pilot && data.executionHost !== expectedHost) ||
      !data.review ||
      (!accountOnly && data.sandbox?.status !== "VERIFIED_SCOPE")
    ) {
      status.className = "error";
      status.textContent = failure(response, data, "未能确认快照和核验范围，请重新核对。");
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
    status.className = accountOnly ? "limited" : "verified";
    status.textContent = accountOnly
      ? data.kind +
        " · " +
        data.provider +
        " 主网区块 #" +
        data.block +
        "。仅核实账户信息，暂不支持迁移预演。" +
        data.accountOnly
      : (sample ? "已离线核对历史样本 · " + data.sampleTitle : "已核对 " + data.provider + " 主网快照") +
        " · 区块 #" +
        data.block +
        "。" +
        limit +
        (data.kind === "普通账户候选"
          ? "普通账户候选，尚未验证控制权。"
          : data.kind + "，当前仅支持只读核验。");
    const box = data.sandbox;
    for (const [key, value] of Object.entries({
      公开地址: data.address,
      账户类型: data.kind,
      主网区块: data.block,
      区块哈希: data.hash,
      "ETH 余额": data.eth,
      Nonce: data.nonce,
      代码长度: data.bytes + " 字节",
      主网状态根: data.mainnetRoot,
      ...(accountOnly
        ? { 账户存储根: data.storageRoot }
        : {
            已核验依赖: box.accounts + " 个账户（含输入地址） · " + box.slots + " 个存储槽",
            局部状态根: box.localRoot,
            只读重放: box.checks.length + " 项一致，以下为合约原始整数，未按代币精度换算",
            ...Object.fromEntries(box.checks.map((c) => [c.label, c.value])),
          }),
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
        (!accountOnly && (data.mainnetRoot !== box.mainnetRoot || data.localRoot !== box.localRoot)) ||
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
    if (!$("lookup").hidden) status.scrollIntoView({ block: "nearest" });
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
      status.textContent = invited ? interrupted : "连接超时或本机服务不可用，请重试。";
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
  output.scrollIntoView({ block: "nearest" });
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
      (pilot && r.executionHost !== expectedHost) ||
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
      output.textContent = failure(response, r, "快照不一致，已丢弃结果。");
      return;
    }
    presentReport(r, valid);
    const names = new Set(["ETH", ...r.assetResults.map((a) => a.item.symbol)]);
    if (r.assets?.WETH?.direct) names.add("WETH");
    output.textContent = r.review.title + " · " + [...names].join("、") + " 和费用明细见下方报告。";
  } catch {
    if (valid()) {
      clearReport();
      output.textContent = "预演中断或超时，未确认结果。" + (invited ? interrupted : "");
    }
  } finally {
    if (valid()) {
      $("assume").disabled = false;
      $("assume").checked = false;
      $("simulate").disabled = true;
    }
  }
};

// A reload can only poll the same random ticket. No address, proof, consent or report is persisted.
async function startRehearsal(source, resumeId) {
  if (!migrationReady) return;
  const ticket = { source, id: resumeId || crypto.randomUUID().replaceAll("-", ""), resume: !!resumeId };
  const demo = source === "demo";
  const stamp = revision;
  const field = $("publicAddress");
  const status = $("readStatus");
  let expected = field.value.trim().toLowerCase();
  const valid = () =>
    stamp === revision &&
    field.value.trim().toLowerCase() === expected &&
    !$("sample").value &&
    !assetInspection &&
    (demo || source === $("provider").value);
  sessionStorage.setItem(pendingKey, source + "/" + ticket.id);
  $("readBtn").disabled = $("demoRehearsal").disabled = true;
  $("resumeRead").hidden = true;
  $("rpcConsent").checked = false;
  status.className = "";
  status.textContent = ticket.resume
    ? "正在找回本页预演…"
    : demo
      ? "正在读取历史账户证明，不访问主网…"
      : "正在核验以太坊主网账户…";
  if (!ticket.resume) status.scrollIntoView({ block: "nearest" });
  try {
    const headers = { "X-Assume-Authorization": "yes" };
    if (!demo && !ticket.resume)
      Object.assign(headers, {
        "X-Public-Address": expected,
        "X-Guixu-Provider": source,
        "X-Guixu-Consent": "rpc",
      });
    const response = await checkedRequest(
      demo ? "/api/demo" : "/api/rehearsal",
      headers,
      status,
      valid,
      205000,
      ticket,
    );
    const data = await response.json();
    if (!valid()) return;
    if (!response.ok) {
      sessionStorage.removeItem(pendingKey);
      status.className = "error";
      status.textContent = failure(
        response,
        data,
        "⚪ 当前无法判断或暂不支持。未获得可核验的预演结果。",
      );
      return;
    }
    if (
      !migrationMatches(
        data,
        demo,
        expected,
        ticket.resume,
        $("provider").selectedOptions[0].textContent,
      ) ||
      (pilot && data.executionHost !== expectedHost)
    ) {
      sessionStorage.removeItem(pendingKey);
      status.className = "error";
      status.textContent = "⚪ 当前无法判断或暂不支持。预演与请求不一致，已丢弃结果。";
      return;
    }
    if (ticket.resume && !demo) {
      expected = data.address;
      field.value = expected;
    }
    presentReport(data, valid, ticket);
    $("accountResult").hidden = false;
    status.textContent = "";
    if (!$("lookup").hidden) {
      $("reportTitle").focus({ preventScroll: true });
      $("statement").scrollIntoView({ block: "start" });
    }
  } catch {
    if (!valid()) return;
    clearReport();
    status.className = "error";
    status.textContent = "⚪ 当前无法判断或暂不支持。连接中断，可恢复查询进度，无需重新提交地址。";
    $("resumeRead").hidden = false;
    $("resumeRead").onclick = () => {
      if (valid()) startRehearsal(source, ticket.id);
    };
  } finally {
    if (valid()) $("readBtn").disabled = $("demoRehearsal").disabled = false;
  }
}

$("demoRehearsal").onclick = () => {
  invalidate();
  $("publicAddress").value = "";
  startRehearsal("demo");
};

if (/^(demo|drpc|publicnode)\/[a-f0-9]{32}$/.test(savedTicket || "")) {
  const [source, id] = savedTicket.split("/");
  if (source === "demo" || liveAllowed) {
    if (source !== "demo") {
      $("provider").value = source;
      privacy();
    }
    startRehearsal(source, id);
  }
}
