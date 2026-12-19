import { $, all, element, number } from "./dom.js";
import { modeLabels, route } from "./profile.js";

const states = { running: "진행 중", stopped: "중지", failed: "실패", completed: "완료" };

function canResume(run) {
  return ["failed", "stopped"].includes(run.status);
}

export function history(runs, openRun) {
  const list = $("#history-list");
  list.replaceChildren();
  if (!runs.length) list.append(element("p", "아직 실행한 작업이 없습니다.", "empty"));
  for (const run of runs) {
    const item = element("article");
    const title = element("div");
    const time = new Date(run.updated).toLocaleString("ko-KR");
    title.append(element("h2", run.profile.name), element("p", `${modeLabels[run.profile.mode]} · ${time}`));
    const state = element("div");
    state.append(element("span", states[run.status], "state " + run.status),
      element("p", `${number(Object.keys(run.completed).length)} / ${number(run.selected.length)}개`));
    const details = element("button", canResume(run) ? "확인 및 재개" : "상세 보기", "details");
    details.onclick = () => openRun(run);
    item.append(title, state, details);
    list.append(item);
  }
}

function addSecret(name, title) {
  const label = element("label", title);
  const input = element("input");
  input.name = name;
  input.type = "password";
  input.autocomplete = "off";
  input.required = name === "passphrase";
  label.append(input);
  $("#secrets").append(label);
}

export function review(plan, confirm) {
  const { profile, selected, completed = {}, scope } = plan;
  const existing = Boolean(plan.status);
  const resume = existing && canResume(plan);
  const dialog = $("#review");
  $("#review-title").textContent = existing ? "작업 상세 · " + states[plan.status] : "이관 전 확인";
  route($("#review-route"), profile);
  $("#review-info").textContent = [modeLabels[profile.mode], scope.start + " – " + scope.end, plan.message].filter(Boolean).join(" · ");
  const pending = selected.length - Object.keys(completed).length;
  $("summary", dialog).textContent = existing ? `파티션 ${selected.length}개 · 미완료 ${pending}개` : `선택한 파티션 ${selected.length}개`;
  $("details", dialog).open = false;
  const list = document.createDocumentFragment();
  for (const name of selected) {
    const result = Object.hasOwn(completed, name) ? ` · 완료 ${number(completed[name])} rows` : "";
    list.append(element("li", name + result));
  }
  $("ul", dialog).replaceChildren(list);
  $("#secrets").replaceChildren();
  if (resume) {
    if (profile.source) addSecret("source", "원본 DB 비밀번호");
    if (profile.target) addSecret("target", "대상 DB 비밀번호");
    if (profile.mode !== "copy") addSecret("passphrase", "아카이브 암호");
  }
  const policy = profile.mode === "export" ? "기존 파일은 덮어쓰지 않습니다." : "대상 파티션에 데이터가 있으면 작업이 중단됩니다.";
  $("#safety").textContent = existing && !resume ? "" : policy;
  if (resume) {
    $("#safety").textContent = pending === 0 ? "완료한 파티션의 행 수를 다시 검증합니다." :
      "완료한 파티션을 검증하고 미완료 파티션만 다시 실행합니다. " + policy;
  }
  $(".error", dialog).textContent = "";
  $("#confirm").hidden = existing && !resume;
  $("#confirm").textContent = resume ? (pending === 0 ? "완료 검증" : "작업 재개") : "이관 시작";
  $("#confirm").onclick = () => {
    const inputs = all("#secrets input");
    if (!inputs.every(input => input.reportValidity())) return;
    const secret = { source: "", target: "", passphrase: "" };
    for (const input of inputs) secret[input.name] = input.value;
    confirm(secret);
  };
  dialog.onclose = () => {
    $("#secrets").replaceChildren();
    $("#confirm").onclick = null;
  };
  dialog.showModal();
  $(".scroller", dialog).scrollTop = 0;
}

export function progress(data) {
  const phases = { scan: "파티션 탐색 중", run: "데이터 이관 중", stopping: "작업 중지 중" };
  $("#phase").textContent = phases[data.phase];
  // 램프: 데이터 이관은 정상(초록), 탐색과 중지 처리는 확인 중(주황)
  $("#phase").dataset.state = data.phase === "run" ? "ok" : "busy";
  $("#partition").textContent = data.partition;
  if (data.phase !== "stopping") {
    const scanning = data.phase === "scan";
    $("#row-caption").textContent = scanning ? "조회 rows" : "반영 rows";
    $("#rate").parentElement.hidden = scanning;
    $("#bytes").parentElement.hidden = scanning;
  }
  $("#done").textContent = number(data.done) + " / " + (data.total ? number(data.total) : "–");
  $("#rows").textContent = number(data.rows);
  updateTransfer(data);
  $("#percent").textContent = data.total ? Math.floor(100 * data.done / data.total) + "%" : "";
  if (data.total) $("#bar").value = data.done / data.total;
  else $("#bar").removeAttribute("value");
  $("#stop").disabled = data.phase === "stopping";
  $("#run-info").textContent = data.phase === "scan" ? "원본 파티션과 행 수를 확인합니다." : "중지하면 완료한 파티션은 유지됩니다. 작업 이력에서 재개할 수 있습니다.";
}

function volume(bytes) {
  if (bytes < 1024) return number(Math.round(bytes)) + " B";
  if (bytes < 1048576) return (bytes / 1024).toFixed(1) + " KiB";
  return (bytes / 1048576).toFixed(1) + " MiB";
}

function updateTransfer(data) {
  $("#bytes").textContent = volume(data.bytes);
  $("#rate").textContent = data.elapsed ? volume(data.bytes / data.elapsed) + "/s" : "–";
  const seconds = Math.floor(data.elapsed);
  const parts = [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60];
  $("#elapsed").textContent = data.elapsed > 0 && seconds < 1 ? "1초 미만" : parts.map(value => String(value).padStart(2, "0")).join(":");
}

export function finish(run) {
  $("#phase").textContent = run ? "작업 " + states[run.status] : "작업 종료";
  $("#phase").dataset.state = { completed: "ok", running: "ok", stopped: "busy", failed: "error" }[run?.status] || "";
  $("#run-info").textContent = run?.message || "작업 이력에서 결과를 확인하세요.";
  $("#partition").textContent = "";
  if (run) {
    updateTransfer(run);
    const completed = Object.values(run.completed);
    const ratio = completed.length / run.selected.length;
    $("#bar").value = ratio;
    $("#percent").textContent = Math.floor(100 * ratio) + "%";
    $("#done").textContent = number(completed.length) + " / " + number(run.selected.length);
    $("#rows").textContent = number(completed.reduce((sum, count) => sum + count, 0));
  }
  $("#stop").hidden = true;
  $("#show-history").hidden = false;
}
