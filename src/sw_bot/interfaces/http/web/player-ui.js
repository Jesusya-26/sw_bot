export const playerApi = "/app/player";

export function villageScene(name) {
  const artwork = [["ива", "iwa"], ["конох", "konoha"], ["сун", "suna"], ["шига", "shigakure"]];
  return artwork.find(([prefix]) => name.toLowerCase().startsWith(prefix))?.[1] || "";
}

export function node(tag, text = "", classes = "") {
  const element = document.createElement(tag);
  element.textContent = text;
  if (classes) element.className = classes;
  return element;
}

export function button(text, classes = "") {
  const element = node("button", text, classes);
  element.type = "button";
  return element;
}

export function routeLink(text, route, classes = "") {
  const element = node("a", text, classes);
  element.href = "#" + route;
  element.dataset.route = route;
  return element;
}

export function externalLink(text, value) {
  if (!value) return null;
  try {
    const url = new URL(value);
    if (!["https:", "http:"].includes(url.protocol) || url.username || url.password) return null;
    const element = node("a", text);
    element.href = url.href;
    element.target = "_blank";
    element.rel = "noopener noreferrer";
    return element;
  } catch {
    return null;
  }
}

export function field(label, control, hint = "") {
  const wrapper = node("label", "", "player-field");
  wrapper.append(node("span", label), control);
  if (hint) wrapper.append(node("small", hint));
  return wrapper;
}

export function empty(container, text) {
  const panel = node("div", "", "player-card");
  panel.append(node("p", text, "player-empty"));
  container.replaceChildren(panel);
}

const dateFormat = new Intl.DateTimeFormat("ru-RU", {
  day: "numeric", month: "long", year: "numeric",
});

export function dateLabel(value) {
  if (!value) return "";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "" : dateFormat.format(date);
}

const decimalFormat = new Intl.NumberFormat("ru-RU", {useGrouping: false, maximumFractionDigits: 1});

export function formatNumber(value) {
  if (value == null || value === "") return "";
  const text = String(value).trim();
  if (typeof value !== "number" && !/^[+-]?(?:\d+(?:[.,]\d+)?|[.,]\d+)$/.test(text)) return String(value);
  const formatted = decimalFormat.format(text.replace(",", ".")).replace(/^-0$/, "0");
  return text.startsWith("+") && formatted !== "0" ? "+" + formatted : formatted;
}

export function display(value, numeric = false) {
  if (value === null || value === undefined || value === "") return "—";
  if (Array.isArray(value)) return value.length ? value.map((item) => display(item, numeric)).join("\n") : "—";
  if (typeof value === "boolean") return value ? "Да" : "Нет";
  if (typeof value === "object") return JSON.stringify(value, null, 2);
  if (typeof value === "number" || numeric) return formatNumber(value);
  return String(value);
}
