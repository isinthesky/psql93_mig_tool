import { $, all, ask, icon, invoke, notice } from "./dom.js";
import { clearSecrets, loadProfile, profile, renderProfiles, route, saveProfile, secrets, setupConnections, validateProfile } from "./profile.js";
import { readScope, resetScope, selection, setRestricted, setScan, validScope } from "./scope.js";
import { finish, history, progress, review } from "./review.js";

const titles = { setup: "연결 설정", scope: "범위/파티션 선택", execution: "작업 진행", history: "작업 이력" };
let overview;
let busy = false;
let monitor = null;

function show(page) {
  notice();
  for (const node of all(".page")) node.hidden = node.id !== page;
  $("h1").textContent = titles[page];
  $("h1").focus();
  $("#steps").hidden = page === "history";
  for (const [i, step] of all("#steps li").entries()) {
    if (Object.keys(titles)[i] === page) step.setAttribute("aria-current", "step");
    else step.removeAttribute("aria-current");
  }
  $("nav [aria-current]")?.removeAttribute("aria-current");
  $(page === "history" ? "#history-tab" : "#setup-tab").setAttribute("aria-current", "page");
  $("#" + page + " .scroller").scrollTop = 0;
}

function lockControls() {
  const locked = busy || Boolean(monitor) || !overview;
  $("#retry").hidden = busy || Boolean(overview);
  $("#notice .icon-only").hidden = !overview;
  $("#license-button").disabled = locked;
  $("#sidebar").inert = locked;
  $("#pages").inert = locked && !monitor;
  for (const dialog of all("dialog:not(#question)")) dialog.inert = busy;
}

async function perform(action) {
  if (busy || monitor) return;
  busy = true;
  notice();
  lockControls();
  try {
    await action();
  } catch (error) {
    const alert = $("dialog[open] .error");
    if (alert) alert.textContent = String(error);
    else notice(String(error), true);
  } finally {
    busy = false;
    lockControls();
  }
}

function displayLicense(license) {
  const { restricted, status, message, expires, machine_id } = license;
  const valid = status === "expiring" ? "만료 임박" : "사용 가능";
  $("#license-button span").textContent = "라이선스 · " + (restricted ? "제한 모드" : valid);
  $("#license-button").dataset.state = restricted || status === "expiring" ? "warning" : "ok";
  $("#license-status").textContent = message || (restricted ? "제한 모드입니다." : "유효한 라이선스입니다.");
  $("#expires").textContent = expires || "–";
  $("#machine").textContent = machine_id || "–";
  $("#restricted").hidden = !restricted;
  $("#save").disabled = restricted;
  $("#save").title = restricted ? "라이선스 등록 후 저장할 수 있습니다." : "";
  setRestricted(restricted);
}

function displaySetup(item) {
  loadProfile(item);
  resetScope();
  show("setup");
  if (!item) $("#profile-name").focus();
}

function deleteProfile(name) {
  perform(async () => {
    if (!await ask("프로필 삭제", `‘${name}’ 프로필을 삭제할까요? 작업 이력은 유지됩니다.`, "삭제", true)) return;
    await invoke("delete_profile", { name });
    if (profile().name === name) displaySetup();
    await refresh();
    notice("프로필을 삭제했습니다.");
  });
}

async function refresh() {
  overview = await invoke("overview");
  displayLicense(overview.license);
  renderProfiles(overview.profiles, displaySetup, deleteProfile);
  const unreadable = overview.unreadable || 0;
  $("#unreadable").hidden = !unreadable;
  $("#unreadable").textContent = unreadable
    ? `저장된 프로필·이력 ${unreadable}건을 읽을 수 없어 목록에서 제외했습니다. 해당 작업은 재개할 수 없으니 대상 데이터를 직접 확인하세요.`
    : "";
  history(overview.history, run => review(run, secret => launch("resume", { id: run.id, secret })));
}

function beginTracking(phase, id) {
  show("execution");
  $("#stop").hidden = false;
  $("#show-history").hidden = true;
  progress({ phase, partition: "", done: 0, total: 0, rows: 0, bytes: 0, elapsed: 0 });
  monitor = { phase, id, stopping: false };
  lockControls();
  return monitor;
}

async function poll(job) {
  while (monitor === job) {
    await new Promise(resolve => setTimeout(resolve, 450));
    if (monitor !== job) return;
    try {
      const data = await invoke("progress");
      if (monitor !== job) return;
      if (data) {
        progress(data);
        if (job.stopping) $("#stop").disabled = true;
      } else if (job.phase !== "scan" || job.detached) {
        await refresh();
        if (overview.active) continue;
        if (job.id) {
          finish(overview.history.find(run => run.id === job.id));
        } else {
          show("setup");
          notice("탐색 중 화면을 다시 불러왔습니다. 연결 정보를 입력하고 다시 탐색하세요.");
        }
        monitor = null;
        lockControls();
      }
    } catch (error) {
      notice("진행 상태를 확인하지 못했습니다. " + String(error), true);
    }
  }
}

function launch(command, args) {
  perform(async () => {
    const id = await invoke(command, args);
    $("#review").close();
    clearSecrets();
    setScan();
    poll(beginTracking("run", id));
  });
}

$("#stop").onclick = async () => {
  const job = monitor;
  if (!job || job.stopping) return;
  job.stopping = true;
  $("#stop").disabled = true;
  try {
    await invoke("stop");
  } catch (error) {
    if (monitor !== job) return;
    job.stopping = false;
    $("#stop").disabled = false;
    notice(String(error), true);
  }
};

$("#scan").onclick = () => {
  if (!validScope()) return;
  perform(async () => {
    setScan();
    const request = invoke("scan", { profile: profile(), secret: secrets(), scope: readScope() });
    poll(beginTracking("scan"));
    try {
      setScan(await request);
    } finally {
      monitor = null;
      show("scope");
      $(".partition-header").scrollIntoView({ block: "nearest" });
    }
  });
};

$("#start").onclick = () => {
  const { id, selected } = selection();
  review({ selected, profile: profile(), scope: readScope() }, () => launch("start", { id, selected, secret: secrets() }));
};
$("#next").onclick = () => {
  if (!validateProfile(true)) return;
  route($("#scope-route"), profile());
  show("scope");
};
$("#save").onclick = () => {
  if (!validateProfile(false)) return;
  perform(async () => {
    if (!await saveProfile(overview.profiles)) return;
    await refresh();
    notice("프로필을 저장했습니다.");
  });
};
$("#new").onclick = () => displaySetup();
for (const button of all("#setup-tab,#back,#go-setup")) button.onclick = () => show("setup");
for (const button of all("#history-tab,#show-history,#refresh")) button.onclick = () => perform(async () => {
  await refresh();
  show("history");
});

const licenseDialog = $("#license-dialog");
for (const button of all("#license-button,#activate")) button.onclick = () => {
  $(".error", licenseDialog).textContent = "";
  licenseDialog.showModal();
};
licenseDialog.onclose = () => { $("#key").value = ""; };
$("#register").onclick = () => {
  if (!$("#key").reportValidity()) return;
  perform(async () => {
    overview.license = await invoke("register", { key: $("#key").value.trim() });
    displayLicense(overview.license);
    licenseDialog.close();
    notice(overview.license.message || "라이선스를 등록했습니다.", overview.license.restricted);
  });
};

setupConnections(perform, () => setScan());
for (const placeholder of all("[data-icon]")) {
  const svg = icon(placeholder.dataset.icon);
  if (placeholder.className) svg.setAttribute("class", placeholder.className);
  placeholder.replaceWith(svg);
}
for (const dialog of all("dialog:not(#question)")) {
  dialog.oncancel = event => { if (busy) event.preventDefault(); };
}
function initialize() {
  perform(async () => {
    await refresh();
    if (overview.active) {
      const id = overview.active.run_id;
      const job = beginTracking(id ? "run" : "scan", id);
      job.detached = true;
      poll(job);
    }
  });
}
$("#retry").onclick = initialize;
initialize();
