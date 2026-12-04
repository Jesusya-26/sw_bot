import {button, field, node} from "./player-ui.js";

export function reviewNotifications(context, characterId) {
  const element = node("details", "", "dossier-review-notifications");
  const summary = node("summary");
  const caption = node("small", "По умолчанию");
  summary.append(node("strong", "Кого уведомить"), caption);
  const body = node("div", "", "dossier-review-notification-body");
  const mode = node("select");
  for (const [value, label] of [["default", "По умолчанию"], ["manual", "Выбрать вручную"]]) {
    const option = node("option", label);
    option.value = value;
    mode.append(option);
  }
  const modeField = field("Получатели уведомления", mode);
  modeField.hidden = true;
  const list = node("div", "", "dossier-review-notification-list");
  list.setAttribute("role", "group");
  list.setAttribute("aria-label", "Администраторы");
  const status = node("p", "", "player-notice");
  status.setAttribute("role", "status");
  const refresh = button("Обновить список");
  refresh.hidden = true;
  body.append(modeField, list, status, refresh);
  element.append(summary, body);
  const selected = new Set();
  let candidates = null;
  let loading = false;

  function update() {
    const manual = mode.value === "manual";
    list.hidden = !manual;
    caption.textContent = manual ? `Выбрано ${selected.size}` : "По умолчанию";
    if (candidates) {
      const defaults = candidates.filter((row) => row.default).map((row) => row.name);
      status.textContent = manual ? "" : defaults.length
        ? `Уведомление получат ${defaults.join(", ")}.` : "Автоматических получателей для этого досье нет.";
    }
  }

  async function load() {
    if (loading) return;
    loading = true;
    refresh.hidden = true;
    status.textContent = "Загружаем получателей…";
    try {
      const path = "/notification-recipients" + (context.admin ? "" : `?character_id=${encodeURIComponent(characterId)}`);
      const {recipients} = await context.json(path);
      if (!context.active()) return;
      candidates = recipients;
      const available = new Set(candidates.map((row) => row.id));
      for (const id of selected) if (!available.has(id)) selected.delete(id);
      list.replaceChildren(...candidates.map((row) => {
        const label = node("label");
        const input = node("input");
        input.type = "checkbox";
        input.checked = selected.has(row.id);
        input.addEventListener("change", () => {
          if (input.checked) selected.add(row.id);
          else selected.delete(row.id);
          update();
        });
        const identity = node("span");
        identity.append(node("strong", row.name), node("small", [row.username, row.role].filter(Boolean).join(" · ")));
        label.append(input, identity);
        return label;
      }));
      if (!candidates.length) mode.value = "default";
      modeField.hidden = !candidates.length;
      update();
    } catch (failure) {
      if (!context.active() || context.handleAuth(failure)) return;
      status.textContent = "Не удалось загрузить список получателей.";
    } finally {
      loading = false;
      if (context.active()) refresh.hidden = false;
    }
  }

  element.addEventListener("toggle", () => {
    if (element.open && candidates === null) load();
  });
  mode.addEventListener("change", update);
  refresh.addEventListener("click", load);
  update();

  return {
    element,
    selection() {
      if (mode.value !== "manual") return null;
      if (selected.size) return [...selected];
      element.open = true;
      status.textContent = "Выбери хотя бы одного получателя или верни настройку по умолчанию.";
      list.querySelector("input")?.focus();
      return [];
    },
  };
}
