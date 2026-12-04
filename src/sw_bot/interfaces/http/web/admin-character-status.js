import {button, field, node} from "./player-ui.js";
import {reviewNotifications} from "./review-notifications.js";

const statusNames = {active: "Активен", dead: "Погиб", archived: "В архиве"};
const fields = [["rank", "Ранг"], ["clan", "Клан"], ["village", "Деревня"]];

function choices(options, initial, placeholder = null) {
  const select = node("select");
  if (placeholder) select.append(new Option(placeholder, ""));
  for (const {id, name} of options) select.append(new Option(name, id));
  select.value = initial || "";
  return select;
}

function statusForm(shell, data, context) {
  const form = node("form", "", "admin-character-status-form");
  const controls = node("fieldset", "", "admin-character-status-fields");
  controls.append(node("legend", "Игровой профиль"));
  const statusOptions = Object.entries(statusNames).map(([id, name]) => ({id, name}));
  const initialStatus = Object.hasOwn(statusNames, data.status) ? data.status : "";
  const status = choices(statusOptions, initialStatus, initialStatus ? null : "Выбрать статус");
  status.required = true;
  controls.append(field("Статус", status));
  const originals = {status: {value: status.value, label: "Статус", name: status.selectedOptions[0].text, select: status}};
  for (const [key, caption] of fields) {
    if (!Object.hasOwn(data.catalogs, key)) continue;
    const catalog = [...data.catalogs[key]];
    const current = data.current[key];
    if (current.id && !catalog.some((option) => option.id === current.id)) {
      catalog.unshift({id: current.id, name: current.name || "Текущее значение"});
    }
    const empty = key === "rank" ? (current.id ? null : "Ранг не указан") : key === "clan" ? "Без клана" : "Без деревни";
    const select = choices(catalog, current.id, empty);
    originals[key + "_id"] = {value: select.value, label: caption, name: select.selectedOptions[0].text, select};
    controls.append(field(caption, select));
  }

  const preview = node("section", "", "admin-character-status-preview");
  const differences = node("ul");
  preview.append(node("h3", "Изменения"), differences);
  const notifications = reviewNotifications(context, context.characterId);
  const error = node("p", "", "admin-character-status-message");
  error.setAttribute("role", "alert");
  const actions = node("div", "", "admin-character-status-actions");
  const save = button("Отправить заявку", "admin-primary");
  save.type = "submit";
  const cancel = button("К персонажу", "admin-control");
  const reload = button("Обновить данные", "admin-control");
  reload.hidden = true;
  reload.addEventListener("click", context.reload);
  cancel.addEventListener("click", () => context.onCancel?.());
  actions.append(save, cancel, reload);
  form.append(controls, preview, notifications.element, error, actions);

  let busy = false;
  let stale = false;
  let lastDraft;
  let submissionKey;
  function collect() {
    return Object.entries(originals).filter(([, entry]) => entry.select.value !== entry.value);
  }
  function update() {
    const changes = collect();
    differences.replaceChildren(...changes.map(([, item]) => {
      const line = node("li");
      line.append(node("strong", item.label), node("span", item.name + " → " + item.select.selectedOptions[0].text));
      return line;
    }));
    preview.hidden = !changes.length;
    save.disabled = busy || stale || !changes.length || !status.value;
    cancel.disabled = busy;
    controls.disabled = busy;
  }
  form.addEventListener("change", update);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (save.disabled) return;
    const recipients = notifications.selection();
    if (recipients?.length === 0) return;
    const payload = {
      character_id: String(context.characterId),
      profile_version: data.profile_version,
      changes: Object.fromEntries(collect().map(([key, {select}]) => [key, select.value || null])),
      notification_recipients: recipients,
    };
    const draft = JSON.stringify(payload);
    if (lastDraft !== draft) {
      lastDraft = draft;
      submissionKey = crypto.randomUUID();
    }
    busy = true;
    error.textContent = "";
    update();
    try {
      const result = await context.json("/status/edit", {method: "POST",
        body: JSON.stringify({...payload, submission_key: submissionKey})});
      if (!context.active()) return;
      stale = true;
      error.textContent = "Заявка отправлена.";
      context.onCreated?.(result.id);
    } catch (failure) {
      if (!context.active()) return;
      error.textContent = failure.message;
      if (failure.status === 409) stale = true;
      reload.hidden = !stale;
    } finally {
      busy = false;
      update();
    }
  });
  update();
  shell.replaceChildren(node("h2", "Игровой статус"), node("p", data.name, "admin-character-status-name"), form);
}

export async function mountCharacterStatus(root, request, {characterId, onCreated, onCancel} = {}) {
  const shell = node("section", "", "admin-native-document admin-character-status");
  root.append(shell);
  const endpoint = "/app/admin/characters/" + encodeURIComponent(characterId);
  const json = async (path, options) => (await request(endpoint + path, options)).json();
  const active = () => shell.isConnected;
  async function load() {
    const notice = node("p", "Загружаем игровой профиль…", "admin-character-status-message");
    notice.setAttribute("role", "status");
    shell.replaceChildren(notice);
    try {
      const data = await json("/status/edit");
      if (active()) statusForm(shell, data, {
        admin: true, active, json, characterId, onCreated, onCancel, reload: load, handleAuth: () => false,
      });
    } catch (failure) {
      if (!active()) return;
      notice.textContent = failure.message;
      const actions = node("div", "", "admin-character-status-actions");
      const retry = button("Повторить", "admin-control");
      retry.addEventListener("click", load);
      const cancel = button("К персонажу", "admin-control");
      cancel.addEventListener("click", () => onCancel?.());
      actions.append(retry, cancel);
      shell.append(actions);
    }
  }
  await load();
}
