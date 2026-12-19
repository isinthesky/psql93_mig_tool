import { $, all, ask, element, icon, invoke, notice } from "./dom.js";

const sides = ["source", "target"];
const field = (side, name) => $(`#${side} input[name=${name}]`);
const mode = () => $("input[name=mode]:checked").value;

export const modeLabels = { copy: "DB 간 복사", export: "파일 내보내기", import: "파일 가져오기" };

function endpoint(side) {
  return {
    host: field(side, "host").value.trim(),
    port: field(side, "port").valueAsNumber,
    database: field(side, "database").value.trim(),
    user: field(side, "user").value.trim(),
    tls: field(side, "tls").checked,
  };
}

export function profile() {
  return {
    name: $("#profile-name").value.trim(),
    mode: mode(),
    source: mode() === "import" ? null : endpoint("source"),
    target: mode() === "export" ? null : endpoint("target"),
    folder: mode() === "copy" ? "" : $("#folder").value.trim(),
  };
}

export function secrets() {
  return {
    source: mode() === "import" ? "" : field("source", "password").value,
    target: mode() === "export" ? "" : field("target", "password").value,
    passphrase: mode() === "copy" ? "" : $("#passphrase").value,
  };
}

function clearArchiveSecret() {
  $("#passphrase").value = "";
  $("#repeat").value = "";
}

export function clearSecrets() {
  clearArchiveSecret();
  for (const side of sides) field(side, "password").value = "";
}

function applyMode() {
  const importing = mode() === "import";
  $("#archive").hidden = mode() === "copy";
  $("#archive").classList.toggle("import", importing);
  $("#archive h2").textContent = importing ? "원본 폴더" : "대상 폴더";
  $("#source").hidden = importing;
  $("#target").hidden = mode() === "export";
  $("#repeat-label").hidden = importing;
  $("#file-policy").textContent = importing
    ? "인증된 v3 아카이브만 가져올 수 있습니다. 내보낼 때 사용한 암호를 입력하세요."
    : "암호는 파일의 변조 여부를 확인하는 데 쓰입니다. 데이터는 암호화되지 않으므로 폴더 접근 권한을 제한하세요.";
  clearSecrets();
  for (const side of sides) resetTest(side);
}

export function loadProfile(item) {
  $("#profile-name").value = item?.name ?? "";
  for (const input of all("[name=mode]")) input.checked = input.value === (item?.mode ?? "copy");
  for (const side of sides) {
    const data = item?.[side];
    for (const key of ["host", "database", "user"]) field(side, key).value = data?.[key] ?? "";
    field(side, "port").value = data?.port ?? 5432;
    field(side, "tls").checked = data?.tls ?? true;
  }
  $("#folder").value = item?.folder ?? "";
  applyMode();
  highlightProfile();
}

function highlightProfile() {
  for (const button of all(".load")) {
    button.classList.toggle("selected", button.title === $("#profile-name").value.trim());
  }
}

export function renderProfiles(items, load, remove) {
  const list = $("#profiles");
  list.replaceChildren();
  if (!items.length) list.append(element("p", "저장한 프로필이 없습니다."));
  for (const item of items) {
    const row = element("div", "", "profile");
    const button = element("button", "", "load");
    button.append(icon(item.mode === "copy" ? "db" : "folder"), element("span", item.name));
    button.title = item.name;
    button.onclick = () => load(item);
    const del = element("button", "", "quiet icon-only");
    del.setAttribute("aria-label", item.name + " 프로필 삭제");
    del.title = "프로필 삭제";
    del.append(icon("delete"));
    del.onclick = () => remove(item.name);
    row.append(button, del);
    list.append(row);
  }
  highlightProfile();
}

export function route(container, item) {
  const describe = db => db ? `${db.user}@${db.host}:${db.port}/${db.database}${db.tls ? "" : " (TLS 꺼짐)"}` : item.folder;
  container.replaceChildren(element("strong", item.name), element("span", describe(item.source)),
    icon("next"), element("span", describe(item.target)));
}

function validEndpoint(side) {
  return all("input", $("#" + side)).every(input => input.reportValidity());
}

export function validateProfile(requirePhrase) {
  if (!$("#profile-name").reportValidity()) return false;
  for (const side of sides) if (!$("#" + side).hidden && !validEndpoint(side)) return false;
  if (mode() === "copy") return true;
  if (!$("#folder").reportValidity()) return false;
  if (!requirePhrase) return true;
  if (!$("#passphrase").reportValidity()) return false;
  if (mode() === "export" && $("#repeat").value !== $("#passphrase").value) {
    notice("두 아카이브 암호가 다릅니다.", true);
    $("#repeat").focus();
    return false;
  }
  return true;
}

function resetTest(side) {
  const status = $(".test-status", $("#" + side));
  const tls = field(side, "tls").checked;
  status.textContent = tls ? "연결 확인 전" : "TLS가 꺼져 있습니다. 통신 내용이 노출될 수 있습니다.";
  status.dataset.state = tls ? "" : "warning";
}

export function setupConnections(perform, invalidate) {
  for (const side of sides) {
    const section = $("#" + side);
    section.append($("#connection").content.cloneNode(true));
    $("h2", section).textContent = side === "source" ? "원본 DB" : "대상 DB";
    section.oninput = event => {
      if (event.target.name !== "password") field(side, "password").value = "";
      resetTest(side);
    };
    $(".test", section).onclick = () => {
      if (!validEndpoint(side)) return;
      perform(async () => {
        const status = $(".test-status", section);
        status.textContent = "연결 확인 중…";
        status.dataset.state = "busy";
        try {
          const result = await invoke("test_connection", { endpoint: endpoint(side), password: field(side, "password").value });
          status.textContent = result;
          status.dataset.state = "ok";
        } catch (error) {
          status.textContent = String(error);
          status.dataset.state = "error";
        }
      });
    };
  }
  $("#profile-name").oninput = highlightProfile;
  $(".mode").onchange = applyMode;
  $("#folder").oninput = clearArchiveSecret;
  $("#browse").onclick = () => perform(async () => {
    const folder = await invoke("choose_folder");
    if (!folder || folder === $("#folder").value) return;
    $("#folder").value = folder;
    clearArchiveSecret();
    invalidate();
  });
  $("#setup").oninput = invalidate;
  applyMode();
}

export async function saveProfile(items) {
  const data = profile();
  if (items.some(item => item.name === data.name)) {
    const approved = await ask("프로필 변경", `‘${data.name}’의 연결 설정을 덮어쓸까요? 작업 이력은 유지됩니다.`, "덮어쓰기");
    if (!approved) return false;
  }
  await invoke("save_profile", { profile: data });
  return true;
}
