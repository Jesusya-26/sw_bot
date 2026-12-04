import {button, node} from "./player-ui.js";
import {reviewNotifications} from "./review-notifications.js";

function field(label, control) {
  const wrapper = node("label", "", "admin-operation-field");
  wrapper.append(node("span", label), control);
  return wrapper;
}

const labelFor = (item) => item.detail ? item.name + " · " + item.detail : item.name;

export function mountCharacterDevelopment(container, {characterId, kind, apiRequest, onClose, onCreated}) {
  const endpoint = "/app/admin/characters/" + characterId;
  const path = "/development";
  const isClass = kind === "class";
  const title = isClass ? "Классы персонажа" : "Стихии и геномы";
  const subject = isClass ? "класс" : "стихию или геном";
  const panel = node("section", "", "admin-operation-panel admin-character-development");
  const form = node("form", "", "admin-operation-form");
  const editor = node("div", "", "admin-operation-candidates");
  const selection = node("div", "", "admin-operation-candidates");
  const action = node("select");
  action.append(new Option("Добавить", "add"), new Option("Убрать из досье", "remove"));
  const toolbar = node("div", "", "admin-picker-line");
  const query = node("input");
  query.type = "search";
  query.maxLength = 100;
  query.placeholder = "Название";
  const find = button("Найти");
  toolbar.append(field("Поиск по названию", query), find);
  const match = node("select");
  match.required = true;
  const more = button("Показать ещё");
  more.hidden = true;
  const lookup = node("p", "", "admin-muted");
  lookup.setAttribute("role", "status");
  selection.append(toolbar, field("Выберите " + subject, match), more, lookup);
  const reason = node("textarea");
  reason.rows = 3;
  reason.required = true;
  reason.maxLength = 10_000;
  const basis = node("input");
  basis.type = "url";
  basis.maxLength = 1024;
  basis.placeholder = "https://";
  const footer = node("div", "", "admin-operation-switch");
  const preview = button("Проверить изменения", "admin-primary");
  preview.type = "submit";
  const close = button("Закрыть");
  close.addEventListener("click", () => onClose ? onClose() : panel.remove());
  footer.append(preview, close);
  const current = node("p", "Загружаем записи…", "admin-muted");
  current.setAttribute("role", "status");
  editor.append(field("Действие", action), selection, field("Причина изменения", reason), field("Ссылка на пост", basis), footer);
  const alert = node("p", "", "admin-mission-error");
  alert.setAttribute("role", "status");
  const review = node("div", "", "admin-operation-candidates");
  review.hidden = true;
  form.append(editor, review, alert);
  panel.append(node("h3", title), current, form);
  container.append(panel);
  const json = async (suffix, options) => (await apiRequest(endpoint + suffix, options)).json();
  const notifications = reviewNotifications({admin: true, active: () => panel.isConnected, handleAuth: () => false, json}, characterId);
  notifications.element.style.setProperty("--player-border", "var(--admin-border)");
  notifications.element.style.setProperty("--player-muted", "var(--admin-muted)");

  let version = 0;
  let offset = 0;
  let searching = "";
  let busy = false;
  function write(suffix, body) {
    return json(path + suffix, {method: "POST", body: JSON.stringify(body)});
  }
  async function load(append = false) {
    const turn = ++version;
    if (!append) {
      offset = 0;
      searching = query.value.trim();
      match.replaceChildren(new Option("Выбрать из списка", ""));
      match.disabled = true;
      preview.disabled = true;
    }
    more.disabled = true;
    lookup.textContent = "Загружаем список…";
    try {
      const {items, current: records, next_offset: next} = await json(path + "?" +
        new URLSearchParams({kind, action: action.value, q: searching, offset}));
      if (turn !== version || !panel.isConnected) return;
      current.textContent = records.length ? records.map(labelFor).join(", ") : "В досье пока нет записей в этом разделе.";
      for (const item of items) {
        const option = new Option(labelFor(item) + (item.unavailable ? " · уже в досье" : ""), item.id);
        if (item.acquisition_id) option.dataset.acquisition = item.acquisition_id;
        if (item.unavailable) option.disabled = true;
        match.append(option);
      }
      lookup.textContent = items.length ? "" : "Подходящих записей нет.";
      offset = next;
      more.hidden = next == null;
      preview.disabled = match.disabled = ![...match.options].some((option) => option.value && !option.disabled);
    } catch (failure) {
      if (turn === version) {
        lookup.textContent = failure.message;
        more.hidden = true;
      }
    } finally {
      if (turn === version) more.disabled = false;
    }
  }
  for (const [control, event] of [[find, "click"], [action, "change"]]) {
    control.addEventListener(event, () => load());
  }
  query.addEventListener("keydown", (event) => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    load();
  });
  more.addEventListener("click", () => load(true));

  function showReview(data, proof, name) {
    const heading = node("h4", "Проверка заявки");
    const summary = node("p", (data.action === "add" ? "Добавить" : "Убрать из досье") + " · " + name);
    const actions = node("div", "", "admin-operation-switch");
    const confirm = button("Отправить заявку", "admin-primary");
    const edit = button("Вернуться к редактированию");
    edit.addEventListener("click", () => {
      alert.textContent = "";
      review.hidden = true;
      editor.hidden = false;
      footer.append(close);
      preview.focus();
    });
    confirm.addEventListener("click", async () => {
      if (busy) return;
      const selection = notifications.selection();
      if (selection?.length === 0) return;
      busy = confirm.disabled = edit.disabled = true;
      alert.textContent = "";
      try {
        const result = await write("/submit", {...data, proof, notification_recipients: selection});
        if (!panel.isConnected) return;
        if (onCreated) onCreated(result.request);
        else form.replaceChildren(node("p", "Заявка отправлена на рассмотрение."), close);
      } catch (failure) {
        alert.textContent = failure.message;
      } finally {
        busy = confirm.disabled = edit.disabled = false;
      }
    });
    actions.append(confirm, edit, close);
    review.replaceChildren(heading, summary, notifications.element, actions);
    editor.hidden = true;
    review.hidden = false;
    edit.focus();
  }
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (busy || !review.hidden || !match.value) return;
    const selected = match.selectedOptions[0];
    if (!reason.value.trim()) {
      alert.textContent = "Укажите причину изменения.";
      reason.focus();
      return;
    }
    const data = {
      character_id: String(characterId), kind, action: action.value, catalog_id: match.value,
      acquisition_id: selected.dataset.acquisition || null, reason: reason.value.trim(), basis_url: basis.value.trim() || null,
      submission_key: crypto.randomUUID(),
    };
    busy = preview.disabled = true;
    alert.textContent = "";
    try {
      const {proof} = await write("/preview", data);
      if (panel.isConnected) showReview(data, proof, selected.text);
    } catch (failure) {
      alert.textContent = failure.message;
    } finally {
      busy = preview.disabled = false;
    }
  });
  load();
}
