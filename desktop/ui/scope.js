import { $, all, element, notice, number } from "./dom.js";

const tables = [
  // 표시 이름은 기존 앱(core/table_types.py display_name)과 같은 영문 도메인 용어를 쓴다.
  ["PH", "Point History", "일별", "point_history"],
  ["PS", "Point Sec History", "일별", "point_sec_history"],
  ["TH", "Trend History", "월별", "trend_history"],
  ["ED", "Energy Display", "월별", "energy_display"],
  ["RT", "Running Time History", "월별", "running_time_history"],
];

let scan = null;
let restricted = true;
const pageSize = 100;

export function readScope() {
  return {
    start: $("#start-date").value,
    end: $("#end-date").value,
    kinds: all("[name=kind]:checked").map(input => input.value),
  };
}

export function validScope() {
  if (!all("input[type=date]").every(input => input.reportValidity())) return false;
  const { start, end, kinds } = readScope();
  if (start > end) {
    notice("종료일은 시작일과 같거나 이후여야 합니다.", true);
    return false;
  }
  if (!kinds.length) {
    notice("이관할 항목을 하나 이상 선택하세요.", true);
    return false;
  }
  return true;
}

export function selection() {
  return { id: scan.id, selected: scan.partitions.filter(p => scan.selected.has(p.name)).map(p => p.name) };
}

function visible() {
  const query = $("#filter").value.trim().toLowerCase();
  return scan.partitions.filter(p => p.name.toLowerCase().includes(query));
}

function summarize() {
  const items = scan ? visible() : [];
  const selected = scan?.selected ?? new Set();
  const checked = items.filter(item => selected.has(item.name)).length;
  $("#all").disabled = !items.length;
  $("#all").checked = checked > 0 && checked === items.length;
  $("#all").indeterminate = checked > 0 && checked < items.length;
  const rows = scan?.partitions.reduce((sum, p) => {
    if (!selected.has(p.name)) return sum;
    return p.rows === null || sum === null ? null : sum + p.rows;
  }, 0);
  $("#selection").textContent = scan ? `${number(selected.size)} / ${number(scan.partitions.length)}개 선택 · ${rows === null ? "rows 미상" : number(rows) + " rows"}` : "";
  $("#start").disabled = !selected.size || restricted;
  $("#start").title = restricted ? "라이선스 등록 후 새 작업을 시작할 수 있습니다." : "";
  $("#scan").classList.toggle("primary", !selected.size || restricted);
  $("#start").classList.toggle("primary", selected.size > 0 && !restricted);
}

export function setRestricted(value) {
  restricted = value;
  summarize();
}

function renderRows() {
  const items = scan ? visible() : [];
  const rows = document.createDocumentFragment();
  const page = scan?.page ?? 0;
  const pageCount = Math.ceil(items.length / pageSize);
  $("#pager").hidden = pageCount < 2;
  $("#pager span").textContent = `${page + 1} / ${pageCount}`;
  $("#prev-page").disabled = page === 0;
  $("#next-page").disabled = page + 1 >= pageCount;
  const slice = items.slice(page * pageSize, (page + 1) * pageSize);
  for (const [index, { name, rows: count }] of slice.entries()) {
    const row = element("tr");
    const checkbox = element("input");
    checkbox.type = "checkbox";
    checkbox.id = "item-" + index;
    checkbox.checked = scan.selected.has(name);
    checkbox.onchange = () => {
      if (checkbox.checked) scan.selected.add(name);
      else scan.selected.delete(name);
      summarize();
    };
    const label = element("label", name);
    label.htmlFor = checkbox.id;
    row.insertCell().append(checkbox);
    row.insertCell().append(label);
    row.insertCell().textContent = count === null ? "미상" : number(count);
    rows.append(row);
  }
  $("#partitions").replaceChildren(rows);
  $(".table-wrap").scrollTop = 0;
  $("#empty").hidden = items.length > 0;
  $("#empty").textContent = scan ? "조건에 맞는 파티션이 없습니다." : "기간과 항목을 정한 뒤 파티션을 찾으세요.";
  $("#count").textContent = scan ? number(items.length) + "개" : "";
  $("#filter").disabled = !scan;
  summarize();
}

export function setScan(result = null) {
  scan = result && { ...result, page: 0, selected: new Set(result.partitions.map(item => item.name)) };
  $("#filter").value = "";
  renderRows();
}

function preset(days) {
  const date = new Date();
  const localDate = () => [date.getFullYear(), String(date.getMonth() + 1).padStart(2, "0"), String(date.getDate()).padStart(2, "0")].join("-");
  $("#end-date").value = localDate();
  date.setDate(date.getDate() - days + 1);
  $("#start-date").value = localDate();
  setScan();
}

export function resetScope() {
  for (const input of all("[name=kind]")) input.checked = input.value === "PH";
  preset(1);
}

for (const [code, title, period, table] of tables) {
  const label = element("label", "", "check");
  label.title = `${table}_${period === "일별" ? "YYMMDD" : "YYMM"}`;
  const input = element("input");
  input.type = "checkbox";
  input.name = "kind";
  input.value = code;
  const text = element("span");
  text.append(element("strong", `${title} (${code})`), element("small", `${period} · ${period === "일별" ? "YYMMDD" : "YYMM"}`));
  label.append(input, text);
  $("#kinds .row").append(label);
}
for (const button of all("[data-days]")) button.onclick = () => preset(Number(button.dataset.days));
for (const group of all("#dates,#kinds")) group.oninput = () => setScan();
$("#filter").oninput = () => { scan.page = 0; renderRows(); };
$("#prev-page").onclick = () => { scan.page--; renderRows(); };
$("#next-page").onclick = () => { scan.page++; renderRows(); };
$("#all").onchange = event => {
  for (const item of visible()) {
    if (event.target.checked) scan.selected.add(item.name);
    else scan.selected.delete(item.name);
  }
  renderRows();
};
resetScope();
