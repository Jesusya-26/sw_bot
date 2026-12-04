import {dateLabel, node} from "./player-ui.js";

const endpoint = "/app/admin/api/users";
const directory = {filters: {}, cursors: [""]};
const villageGenitive = new Map([
  ["коноха", "Конохи"], ["ива", "Ивы"], ["суна", "Суны"],
  ["шигакуре", "Шигакуре"], ["кири", "Кири"], ["кумо", "Кумо"],
]);

function button(text, className = "admin-control") {
  const control = node("button", text, className);
  control.type = "button";
  return control;
}

function userName(user) {
  return user.name || (user.username ? "@" + user.username : "Пользователь Telegram");
}

function routeLink(text, route, navigate, className = "") {
  const link = node("a", text, className);
  link.href = "#" + route;
  link.addEventListener("click", (event) => {
    if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || !navigate) return;
    event.preventDefault();
    navigate(route);
  });
  return link;
}

function identity(user) {
  const result = node("div", "", "admin-user-identity");
  const name = userName(user);
  const initials = name.replace(/^@/, "").split(/\s+/).slice(0, 2).map((part) => Array.from(part)[0]).join("");
  const avatar = node("span", initials.toLocaleUpperCase("ru"), "admin-user-avatar");
  avatar.setAttribute("aria-hidden", "true");
  const text = node("span", "", "admin-user-names");
  text.append(node("strong", name));
  if (user.name && user.username) text.append(node("small", "@" + user.username));
  result.append(avatar, text);
  return result;
}

function accountStatus(user) {
  return node("span", user.blocked ? "Заблокирован" : "Активен", user.blocked
    ? "admin-user-badge admin-user-badge-blocked" : "admin-user-badge admin-user-badge-active");
}

function roles(user) {
  const labels = [];
  if (user.superadmin) labels.push("Суперадминистратор");
  for (const village of user.village_names || []) {
    const name = villageGenitive.get(village.toLocaleLowerCase("ru"));
    labels.push(name ? "Администратор " + name : "Администратор деревни «" + village + "»");
  }
  if (user.reviewer) labels.push("Анкетолог");
  if (!labels.length) labels.push("Игрок");
  const group = node("span", "", "admin-user-roles");
  for (const label of labels) group.append(node("span", label, "admin-user-badge"));
  return group;
}

async function showDirectory(shell, request, navigate) {
  shell.classList.add("admin-users-directory");
  const form = node("form", "", "admin-users-search admin-directory-filters");
  const label = node("label", "", "admin-users-field");
  const input = node("input");
  input.type = "search";
  input.name = "q";
  input.placeholder = "Имя или @ник";
  input.maxLength = 128;
  input.autocomplete = "off";
  input.value = directory.filters.q || "";
  label.append(node("span", "Поиск пользователя"), input);
  form.append(label);
  const filters = [
    ["role", "Роль", "Все роли", [
      ["player", "Игрок"], ["reviewer", "Анкетолог"],
      ["village_admin", "Админ деревни"], ["superadmin", "Суперадминистратор"],
    ]],
    ["status", "Статус доступа", "Любой статус", [["active", "Активен"], ["blocked", "Заблокирован"]]],
    ["village_id", "Деревня", "Все деревни", []],
    ["membership", "SHINOBIPASS", "Любой статус", [["active", "Активен"], ["inactive", "Неактивен"]]],
  ];
  for (const [name, title, placeholder, options] of filters) {
    const select = node("select");
    select.name = name;
    select.append(new Option(placeholder, ""), ...options.map(([value, name]) => new Option(name, value)));
    select.value = directory.filters[name] || "";
    form.append(labeledField(title, select));
  }
  const selectVillage = form.elements.namedItem("village_id");
  selectVillage.setAttribute("aria-description", "Деревня активного персонажа или деревня, которой управляет пользователь.");
  const actions = node("div", "", "admin-directory-actions");
  const search = button("Найти", "admin-primary");
  search.type = "submit";
  const reset = button("Сбросить");
  actions.append(search, reset);
  form.append(actions);

  const content = node("div", "", "admin-users-results");
  const listHeader = node("div", "", "admin-users-columns");
  listHeader.setAttribute("aria-hidden", "true");
  for (const heading of ["Пользователь", "Роли", "Статус доступа"]) listHeader.append(node("span", heading));
  const list = node("ul", "", "admin-users-list");
  list.setAttribute("aria-label", "Пользователи");
  const notice = node("p", "", "admin-users-message");
  notice.setAttribute("role", "status");
  const pagination = node("nav", "", "admin-users-pagination");
  pagination.setAttribute("aria-label", "Страницы списка пользователей");
  const previous = button("Назад");
  const next = button("Далее");
  const pageNumber = node("span");
  pagination.append(previous, pageNumber, next);
  content.append(notice, listHeader, list, pagination);
  shell.append(form, content);
  let busy = false;
  let nextCursor;
  let villagesLoaded = false;

  async function load(filters, cursors) {
    if (busy) return;
    busy = true;
    search.disabled = reset.disabled = previous.disabled = next.disabled = true;
    content.setAttribute("aria-busy", "true");
    notice.textContent = "Загружаем пользователей…";
    try {
      const params = new URLSearchParams(Object.entries(filters).filter(([, value]) => value));
      if (cursors.at(-1)) params.set("cursor", cursors.at(-1));
      const response = await request(endpoint + "?" + params);
      const result = await response.json();
      if (!shell.isConnected) return;
      directory.filters = filters;
      directory.cursors = cursors;
      if (!villagesLoaded) {
        selectVillage.append(...result.villages.map(({id, name}) => new Option(name, id)));
        selectVillage.value = filters.village_id || "";
        villagesLoaded = true;
      }
      list.replaceChildren(...result.items.map((user) => {
        const row = node("li");
        const link = routeLink("", "users/" + user.id, navigate, "admin-users-row");
        link.dataset.adminUser = user.id;
        link.append(identity(user), roles(user), accountStatus(user));
        row.append(link);
        return row;
      }));
      nextCursor = result.next_cursor;
      pageNumber.textContent = "Страница " + cursors.length;
      listHeader.hidden = !result.items.length;
      notice.textContent = result.items.length ? "" : "Пользователи не найдены.";
    } catch (failure) {
      notice.textContent = failure.message;
    } finally {
      busy = false;
      search.disabled = reset.disabled = false;
      previous.disabled = directory.cursors.length <= 1;
      next.disabled = !nextCursor;
      pagination.hidden = previous.disabled && next.disabled;
      content.removeAttribute("aria-busy");
    }
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    load({...Object.fromEntries(new FormData(form)), q: input.value.trim()}, [""]);
  });
  reset.addEventListener("click", () => {
    form.reset();
    load({}, [""]);
  });
  previous.addEventListener("click", () => load(directory.filters, directory.cursors.slice(0, -1)));
  next.addEventListener("click", () => load(directory.filters, [...directory.cursors, nextCursor]));
  listHeader.hidden = pagination.hidden = true;
  await load(directory.filters, directory.cursors);
}

function setting(title, summary = "") {
  const section = node("section", "", "admin-user-setting");
  const heading = node("div", "", "admin-user-setting-heading");
  heading.append(node("h3", title));
  if (summary) heading.append(node("p", summary));
  section.append(heading);
  return section;
}

function labeledField(label, control) {
  const wrapper = node("label", "", "admin-users-field");
  wrapper.append(node("span", label), control);
  return wrapper;
}

function actionButton(label, action, callback) {
  const control = button(label);
  control.dataset.userAction = action;
  if (callback) control.addEventListener("click", callback);
  return control;
}

function villageSettings(data, confirm) {
  const section = setting("Деревни", "Администратор управляет назначенными деревнями и их заявками.");
  if (data.assigned_villages.length) {
    const list = node("ul", "", "admin-user-villages");
    for (const village of data.assigned_villages) {
      const row = node("li");
      const remove = actionButton("Снять права", "revoke-village", () => confirm(
        {kind: "village", village_id: village.id, enabled: false},
        "Снять права администратора",
        "Деревня «" + village.name + "».",
      ));
      row.append(node("strong", village.name), remove);
      list.append(row);
    }
    section.append(list);
  } else {
    section.append(node("p", "Деревни не назначены.", "admin-users-message"));
  }
  const assigned = new Set(data.assigned_villages.map((village) => village.id));
  const options = data.villages.filter((village) => !assigned.has(village.id));
  if (options.length) {
    const form = node("form", "", "admin-users-inline-form");
    const select = node("select");
    select.required = true;
    select.append(new Option("Выбрать деревню", ""), ...options.map(({name, id}) => new Option(name, id)));
    const assign = actionButton("Назначить", "grant-village");
    assign.type = "submit";
    form.append(labeledField("Новая деревня", select), assign);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      confirm(
        {kind: "village", village_id: select.value, enabled: true},
        "Назначить администратором",
        "Деревня «" + select.selectedOptions[0].text + "».",
      );
    });
    section.append(form);
  }
  return section;
}

function membershipSettings({active, source, expires_at: expiry}, confirm) {
  const paidUntil = dateLabel(expiry);
  const hasTerm = Date.parse(expiry) > Date.now();
  const summary = source === "administrator" ? "Активен по роли администратора."
    : active ? "Подписка действует до " + paidUntil + "." : "Подписка не действует.";
  const section = setting("SHINOBIPASS", summary);
  if (source === "administrator" && hasTerm) {
    section.append(node("p", "Срок отдельной подписки до " + paidUntil + ".", "admin-users-message"));
  }

  const form = node("form", "", "admin-user-membership");
  const controls = node("div", "", "admin-user-membership-fields");
  const command = node("select");
  command.append(new Option(hasTerm ? "Продлить" : "Выдать", "grant-pass"),
    new Option("Отозвать", "revoke-pass"));
  const days = node("input");
  Object.assign(days, {type: "number", min: 1, max: 3650, step: 1, value: "30", required: true});
  const term = labeledField("Срок в днях", days);
  controls.append(labeledField("Действие", command), term);
  const reason = node("textarea");
  Object.assign(reason, {required: true, rows: 2, maxLength: 500});
  reason.placeholder = "Почему меняется срок подписки";
  reason.addEventListener("input", () => reason.setCustomValidity(""));
  const submit = actionButton(command.selectedOptions[0].text, "grant-pass");
  submit.type = "submit";
  command.addEventListener("change", () => {
    term.hidden = days.disabled = command.value === "revoke-pass";
    submit.dataset.userAction = command.value;
    submit.textContent = command.selectedOptions[0].text;
  });
  let previousDraft;
  let operationKey;
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const cause = reason.value.trim();
    if (!cause) {
      reason.setCustomValidity("Укажи причину изменения подписки.");
      reason.reportValidity();
      return;
    }
    const body = {kind: command.value, reason: cause};
    if (command.value === "grant-pass") body.days = days.valueAsNumber;
    const draft = JSON.stringify(body);
    if (draft !== previousDraft) {
      previousDraft = draft;
      operationKey = crypto.randomUUID();
    }
    const title = command.selectedOptions[0].text + " SHINOBIPASS";
    const details = [];
    if (body.days) details.push("Срок в днях — " + body.days + ".");
    else if (source === "administrator") details.push("Доступ по роли администратора сохранится.");
    details.push("Причина — " + cause);
    confirm({...body, operation_key: operationKey}, title, details.join("\n"));
  });
  form.append(controls, labeledField("Причина", reason), submit);
  section.append(form);
  return section;
}

function renderDetail(shell, data, update, navigate, success) {
  const {user} = data;
  const back = routeLink("К списку пользователей", "users", navigate, "admin-control admin-user-back");
  const header = node("header", "", "admin-user-detail-header");
  header.append(identity(user), accountStatus(user), roles(user));
  const notice = node("p", success || "", "admin-users-message");
  notice.setAttribute("role", "status");

  const dialog = node("dialog", "", "admin-user-confirm");
  dialog.setAttribute("aria-labelledby", "admin-user-confirm-title");
  const title = node("h3");
  title.id = "admin-user-confirm-title";
  const description = node("p", "", "admin-user-confirm-body");
  const error = node("p", "", "admin-users-error");
  error.setAttribute("role", "alert");
  const actions = node("div", "", "admin-user-confirm-actions");
  const cancel = button("Отмена");
  cancel.autofocus = true;
  const apply = button("Подтвердить", "admin-primary");
  actions.append(cancel, apply);
  dialog.append(title, description, error, actions);
  cancel.addEventListener("click", () => dialog.close());
  dialog.addEventListener("cancel", (event) => {
    if (apply.disabled) event.preventDefault();
  });

  function confirm(body, label, details = "") {
    title.textContent = label;
    description.textContent = [userName(user), details].filter(Boolean).join("\n");
    error.textContent = "";
    apply.onclick = async () => {
      apply.disabled = cancel.disabled = true;
      error.textContent = "";
      try {
        await update(body, () => dialog.close());
      } catch (failure) {
        error.textContent = failure.message;
      } finally {
        apply.disabled = cancel.disabled = false;
      }
    };
    dialog.showModal();
  }

  const reviewer = setting("Анкетолог", user.reviewer ? "Может проверять анкеты из всех деревень."
    : "Проверка анкет не назначена.");
  const reviewerAction = user.reviewer ? "Снять роль анкетолога" : "Назначить анкетологом";
  reviewer.append(actionButton(reviewerAction, "reviewer", () => confirm(
    {kind: "reviewer", enabled: !user.reviewer}, reviewerAction,
  )));

  const access = setting("Доступ к аккаунту", user.blocked ? "Пользователь не может войти в бота и Mini App."
    : "При блокировке сохраняются роли и данные аккаунта.");
  const blockAction = user.blocked ? "Разблокировать" : "Заблокировать";
  access.append(actionButton(blockAction, "block", () => confirm(
    {kind: "block", enabled: !user.blocked}, blockAction + " пользователя",
  )));
  shell.replaceChildren(back, header, notice, villageSettings(data, confirm), reviewer,
    membershipSettings(data.membership, confirm), access, dialog);
  if (success) {
    notice.tabIndex = -1;
    notice.focus({preventScroll: true});
  }
}

export async function mountAdminUsers(root, request, {userId, navigate} = {}) {
  const shell = node("section", "", "admin-document admin-native-document admin-users");
  root.append(shell);
  if (!userId) return showDirectory(shell, request, navigate);
  shell.classList.add("admin-user-detail");
  const path = endpoint + "/" + encodeURIComponent(userId);

  async function load(success = "") {
    const message = node("p", success || "Загружаем профиль…", "admin-users-message");
    message.setAttribute("role", "status");
    shell.replaceChildren(routeLink("К списку пользователей", "users", navigate, "admin-control admin-user-back"), message);
    try {
      const response = await request(path);
      const data = await response.json();
      if (!shell.isConnected) return;
      renderDetail(shell, data, async (body, done) => {
        await request(path, {method: "PATCH", body: JSON.stringify(body)});
        done();
        if (shell.isConnected) await load("Изменения сохранены.");
      }, navigate, success);
    } catch (failure) {
      message.textContent = success ? success + " " + failure.message : failure.message;
      const retry = button("Повторить");
      retry.addEventListener("click", () => load());
      shell.append(retry);
    }
  }

  await load();
}
