export const $ = (selector, parent = document) => parent.querySelector(selector);
export const all = (selector, parent = document) => [...parent.querySelectorAll(selector)];
export const invoke = (command, args = {}) => window.__TAURI__.core.invoke(command, args);
export const number = (value) => value.toLocaleString("ko-KR");

export function element(tag, text = "", className = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  node.className = className;
  return node;
}

const paths = {
  flow: "M3 4h7v7H3z M14 13h7v7h-7z M14 7h4v3 M10 17H6v-3",
  clock: "M3 4v5h5 M3 9a9 9 0 1 1 0 6 M12 7v5l3 2",
  add: "M12 5v14 M5 12h14",
  close: "M6 6l12 12 M6 18 18 6",
  lock: "M5 10h14v11H5z M8 10V7a4 4 0 0 1 8 0v3 M12 14v3",
  key: "M10 11a5.5 5.5 0 1 1 3 3l-3 3H7v3H3v-4z M16 7h.1",
  db: "M4 6a8 3 0 1 0 16 0 8 3 0 1 0-16 0v12a8 3 0 0 0 16 0V6 M4 12a8 3 0 0 0 16 0",
  folder: "M3 6q0-2 2-2h5l3 3h6q2 0 2 2v9q0 2-2 2H5q-2 0-2-2z",
  plug: "M8 7V3 M16 7V3 M6 7h12v4a6 6 0 1 1-12 0z M12 17v4",
  save: "M4 4h12l4 4v12H4z M8 4v6h7V4 M8 20v-6h8v6",
  back: "M20 12H4l7-7 M4 12l7 7",
  next: "M4 12h16l-7-7 M20 12l-7 7",
  refresh: "M20 4v6h-6 M20 10a8.4 8.4 0 1 0 0 5",
  search: "M17 10a7 7 0 1 0-14 0 7 7 0 1 0 14 0 M15 15l6 6",
  play: "M6 4v16l13-8z",
  stop: "M5 5h14v14H5z",
  delete: "M4 6h16 M9 6V3h6v3 M6 6l1 15h10l1-15 M10 10v7 M14 10v7",
};

export function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const path = document.createElementNS(svg.namespaceURI, "path");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  path.setAttribute("d", paths[name]);
  path.setAttribute("fill", "none");
  path.setAttribute("stroke", "currentColor");
  path.setAttribute("stroke-width", "1.8");
  path.setAttribute("stroke-linecap", "round");
  path.setAttribute("stroke-linejoin", "round");
  svg.append(path);
  return svg;
}

export function notice(message = "", error = false) {
  $("#notice span").textContent = message;
  $("#notice").classList.toggle("error", error);
  $("#notice").hidden = !message;
}

$("#notice .icon-only").onclick = () => notice();

export function ask(title, message, action, danger = false) {
  const dialog = $("#question");
  $("#question-title").textContent = title;
  $("#question p").textContent = message;
  $("#accept").textContent = action;
  $("#accept").className = danger ? "push danger" : "push primary";
  $("#accept").onclick = () => dialog.close("yes");
  dialog.returnValue = "";
  dialog.showModal();
  return new Promise(resolve => {
    dialog.onclose = () => resolve(dialog.returnValue === "yes");
  });
}

for (const button of all(".dismiss")) button.onclick = () => button.closest("dialog").close();
