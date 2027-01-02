"use strict";

const byId = id => document.getElementById(id);
const sample = byId("sample");
const cases = new Set(Array.from(sample.options, option => option.value));
const stages = { read: "只读快照", result: "迁移预演" };
const output = byId("output");
const record = byId("record");
let active;

function link() {
  const url = new URL(location.href);
  url.search = "";
  url.hash = sample.value + (sample.value === "account" ? "" : "/" + active.phase);
  return url.href;
}

function display(phase) {
  const account = active.id === "account";
  const report = account ? active.data : active.data[phase];
  const title = sample.selectedOptions[0].textContent;
  const stage = account ? "账户迁移" : stages[phase];
  const json = JSON.stringify(report, null, 2);
  if (report.source !== "PUBLIC_ARCHIVE" || !report.block) throw Error("Source mismatch");
  record.replaceChildren();
  record.classList.remove("gx-migration");
  if (account) {
    if (report.schema !== "guixu.migration.v1" || report.status !== "SUCCESS")
      throw Error("Invalid report");
    renderMigration(record, report, json);
  } else {
    if (report.review.version !== 2 || report.sample !== active.id ||
        (phase === "result") !== Boolean(report.migration)) throw Error("Wrong report");
    renderStatement(record, report, json);
  }
  Object.assign(active, { phase, json, name: "GUIXU-" + active.id + "-" + phase + "-" + report.block });
  for (const id of Object.keys(stages)) byId(id).setAttribute("aria-pressed", String(phase === id));
  byId("caption").textContent = stage + "　·　#" + report.block;
  byId("message").textContent = "";
  byId("template").value = [
    "归墟体验反馈　" + title + " / " + stage,
    link(),
    "设备和浏览器　",
    "我遇到的问题或建议　",
  ].join("\n");
  byId("phases").hidden = account;
  byId("share").disabled = byId("copyFeedback").disabled = false;
  output.hidden = false;
}

async function load(id, phase) {
  active?.request.abort();
  const request = new AbortController();
  active = { id, phase, request };
  sample.value = id;
  byId("share").disabled = byId("copyFeedback").disabled = true;
  byId("phases").hidden = byId("error").hidden = output.hidden = true;
  byId("template").value = byId("copied").textContent = "";
  byId("message").textContent = "正在读取历史案例…";
  record.replaceChildren();
  try {
    const response = await fetch("data/" + id + ".json", {
      signal: request.signal, credentials: "omit", mode: "same-origin",
    });
    if (!response.ok) throw Error("Unavailable");
    const data = await response.json();
    if (request.signal.aborted) return;
    if (id !== "account" && (data.read.hash !== data.result.hash ||
        data.read.address !== data.result.address || data.read.sample !== data.result.sample ||
        data.read.source !== data.result.source || data.read.block !== data.result.block ||
        data.read.review.overview.mode !== "READ_ONLY" || data.result.review.overview.mode !== "CONDITIONAL"))
      throw Error("Snapshots differ");
    active.data = data;
    display(phase);
  } catch {
    if (request.signal.aborted) return;
    byId("message").textContent = "";
    byId("error").hidden = false;
  }
}

function restore() {
  const [id, phase] = location.hash.slice(1).split("/");
  if (id === "feedback" && active) return;
  load(cases.has(id) ? id : "account", phase === "read" && cases.has(id) && id !== "account" ? "read" : "result");
}

sample.onchange = () => {
  const id = sample.value;
  const phase = id === "account" ? "result" : "read";
  load(id, phase);
  history.replaceState(null, "", link());
};
for (const phase of Object.keys(stages)) {
  byId(phase).onclick = () => {
    display(phase);
    byId("copied").textContent = "";
    history.replaceState(null, "", link());
  };
}
byId("retry").onclick = () => load(active.id, active.phase);
window.addEventListener("hashchange", restore);

async function copy(text, note) {
  try {
    await navigator.clipboard.writeText(text);
    note.textContent = "已复制";
  } catch {
    window.prompt("请手动复制", text);
  }
}
byId("share").onclick = () => copy(link(), byId("message"));
byId("copyFeedback").onclick = () => copy(byId("template").value, byId("copied"));

function download(content, type, extension) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([content], { type: type + ";charset=utf-8" }));
  a.download = active.name + "." + extension;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 30000);
}
byId("json").onclick = () => download(active.json, "application/json", "json");
byId("html").onclick = () => {
  const css = Array.from(byId("reportStyles").sheet.cssRules, rule => rule.cssText).join("\n");
  const article = record.cloneNode(true);
  for (const details of article.querySelectorAll("details")) details.open = false;
  const html = '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">' +
    '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; base-uri \'none\'">' +
    '<meta name="viewport" content="width=device-width, initial-scale=1">' +
    '<title>归墟 · 公开样本报告</title><style>' + css + '</style></head><body>' +
    article.outerHTML + '</body></html>';
  download(html, "text/html", "html");
};
restore();
