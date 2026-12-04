function node(tag, value = "", className = "") {
  const element = document.createElement(tag);
  if (value) element.textContent = value;
  if (className) element.className = className;
  if (tag === "button") element.type = "button";
  return element;
}

function field(label, input) {
  const group = node("label", label, "admin-operation-field");
  group.append(input);
  return group;
}

function selectField(placeholder, options, name) {
  const select = node("select");
  select.name = name;
  select.required = true;
  select.append(new Option(placeholder, ""), ...options.map(([value, name]) => new Option(name, value)));
  return select;
}

function candidateField(apiRequest, endpoint) {
  const container = node("div", "", "admin-operation-candidates");
  const search = node("input");
  search.type = "search";
  search.placeholder = "Имя персонажа";
  search.maxLength = 128;
  const find = node("button", "Найти");
  const next = node("button", "Ещё");
  next.hidden = true;
  const toolbar = node("div", "", "admin-picker-line");
  toolbar.append(field("Поиск по имени", search), find);
  const select = selectField("Выберите персонажа", [], "candidate");
  const feedback = node("p", "", "admin-muted");
  feedback.setAttribute("role", "status");
  container.append(toolbar, field("Кандидат", select), next, feedback);
  let generation = 0;
  let query = "";
  let offset = 0;
  async function load(append = false) {
    const turn = ++generation;
    if (!append) {
      query = search.value.trim();
      offset = 0;
      select.replaceChildren(new Option("Выберите персонажа", ""));
    }
    next.disabled = true;
    feedback.textContent = "Ищем персонажей…";
    try {
      const {items, has_more: more} = await (await apiRequest(endpoint + "/candidates?" +
        new URLSearchParams({q: query, offset}))).json();
      if (turn !== generation || !container.isConnected) return;
      select.append(...items.map(({id, name}) => new Option(name, id)));
      offset += items.length;
      next.hidden = !more;
      feedback.textContent = items.length ? "" : append ? "Это все результаты." : "Персонажи не найдены.";
    } catch (failure) {
      if (turn !== generation || !container.isConnected) return;
      feedback.textContent = failure.message;
      next.hidden = true;
    } finally {
      if (turn === generation) next.disabled = false;
    }
  }
  find.addEventListener("click", () => load());
  search.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      load();
    }
  });
  next.addEventListener("click", () => load(true));
  queueMicrotask(() => { if (container.isConnected) load(); });
  return {container, select};
}

const operationGroups = {
  massign: ["assign", "Назначить участника"],
  mteam: ["replace", "Управлять составом"],
  mpublish: ["publish", "Опубликовать набор"],
  mstart: ["start", "Начать миссию"],
  mcancel: ["cancel", "Отменить миссию"],
  mreport: ["report", "Подать отчёт"],
};

export function missionOperations(data, controls, {apiRequest, superadmin, refresh}) {
  const available = controls.filter(({intent}) => Object.hasOwn(operationGroups, intent));
  if (!available.length) return null;
  const panel = node("section", "", "admin-operation-panel");
  const menu = node("div", "", "admin-operation-switch");
  const editor = node("div", "", "admin-operation-editor");
  const endpoint = "/app/admin/missions/" + data.id;
  panel.append(node("h3", "Управление миссией"), menu, editor);

  function open(action, title, trigger) {
    menu.querySelectorAll("button").forEach((button) => button.setAttribute("aria-expanded", String(button === trigger)));
    const form = node("form", "", "admin-operation-form");
    form.append(node("h4", title));
    const options = {};
    let submitLabel = title;
    let operation = action;
    let notifications;
    const submission = {key: "", payload: ""};
    if (action === "replace") {
      const select = selectField("Выберите участника", data.roster.map(({id, name}) => [id, name]), "character");
      const change = selectField("Выберите действие", [["replace", "Заменить"], ["remove", "Убрать из состава"]], "action");
      change.value = "replace";
      const {container, select: replacement} = candidateField(apiRequest, endpoint);
      form.append(field("Текущий участник", select), field("Действие", change), container);
      options.character_id = select;
      options.replacement_id = replacement;
      change.addEventListener("change", () => {
        operation = change.value;
        container.hidden = replacement.disabled = operation === "remove";
      });
      submitLabel = "Сохранить состав";
    } else if (action === "assign") {
      const {container, select} = candidateField(apiRequest, endpoint);
      form.append(container);
      options.character_id = select;
    } else if (action === "publish") {
      const audiences = [...(data.village_publication ? [["village", "Игроки деревни"]] : []),
        ...(superadmin ? [["all", "Все игроки"]] : [])];
      const select = selectField("Выберите получателей", audiences, "audience");
      if (audiences.length === 1) select.value = audiences[0][0];
      form.append(field("Кто получит уведомление", select));
      options.audience = select;
    } else if (action === "cancel") {
      const reason = node("textarea");
      reason.required = true;
      reason.maxLength = 4000;
      reason.rows = 3;
      form.append(field("Причина отмены", reason));
      options.reason = reason;
    } else if (action === "report") {
      const outcomes = [["success", "Успех"], ["failure", "Провал"], ["mixed", "Частичный успех"]];
      const result = selectField("Выберите итог", outcomes, "result");
      const report = node("textarea");
      report.required = true;
      report.rows = 6;
      report.maxLength = 16000;
      const source = node("input");
      source.type = "url";
      source.maxLength = 2048;
      const characterPath = "/app/admin/characters/" + data.reporter;
      notifications = reviewNotifications({
        admin: true,
        active: () => form.isConnected,
        handleAuth: () => false,
        json: async (path) => (await apiRequest(characterPath + path)).json(),
      }, data.reporter);
      form.append(field("Результат", result), field("Отчёт", report),
        field("Ссылка на пост (необязательно)", source), notifications.element);
      Object.assign(options, {result, report, post_url: source});
      submitLabel = "Отправить отчёт";
    } else {
      form.append(node("p", "После запуска состав миссии изменить нельзя.", "admin-muted"));
    }
    const feedback = node("p", "", "admin-mission-error");
    feedback.setAttribute("role", "status");
    const footer = node("div", "", "admin-operation-switch");
    const save = node("button", submitLabel, "admin-primary");
    save.type = "submit";
    const close = node("button", "Закрыть");
    close.addEventListener("click", () => {
      editor.replaceChildren();
      trigger.setAttribute("aria-expanded", "false");
      trigger.focus();
    });
    footer.append(save, close);
    form.append(feedback, footer);
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (save.disabled) return;
      const payload = notifications ? {} : {action: operation, revision: data.revision};
      for (const [key, control] of Object.entries(options)) {
        if (!control.disabled) payload[key] = control.value;
      }
      if (notifications) {
        const recipients = notifications.selection();
        if (recipients?.length === 0) return;
        payload.notification_recipients = recipients;
        const serialized = JSON.stringify(payload);
        if (submission.payload !== serialized) {
          submission.key = crypto.randomUUID();
          submission.payload = serialized;
        }
        payload.submission_key = submission.key;
      }
      save.disabled = close.disabled = true;
      feedback.textContent = "";
      try {
        const response = await apiRequest(endpoint + (notifications ? "/report" : "/operations"),
          {method: "POST", body: JSON.stringify(payload)});
        if (!form.isConnected) return;
        if (notifications) {
          const result = await response.json();
          if (!form.isConnected) return;
          const link = node("a", "Открыть заявку", "admin-control");
          link.href = "#requests/" + result.id;
          editor.replaceChildren(node("p", "Отчёт отправлен на рассмотрение."), link);
          trigger.setAttribute("aria-expanded", "false");
          link.focus();
        } else await refresh();
      } catch (failure) {
        feedback.textContent = failure.message;
      } finally {
        if (form.isConnected) save.disabled = close.disabled = false;
      }
    });
    editor.replaceChildren(form);
    form.querySelector("input, select, textarea, button[type=submit]").focus();
  }
  for (const {intent} of available) {
    const [action, title] = operationGroups[intent];
    const trigger = node("button", title);
    trigger.dataset.missionOperation = action;
    trigger.setAttribute("aria-expanded", "false");
    trigger.addEventListener("click", () => open(action, title, trigger));
    menu.append(trigger);
  }
  return panel;
}
import {reviewNotifications} from "./review-notifications.js";

