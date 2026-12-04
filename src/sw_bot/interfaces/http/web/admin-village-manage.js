import {button, dateLabel, externalLink, node, routeLink} from "./player-ui.js";
import {describePlacement, legacyVillagePlacement, locationField, villageMapUrl} from "./village-map-location.js";
import {mountFilePicker} from "./app-file-picker.js";

const areas = {
  profile: ["Профиль деревни", "Название, глава и базовые ресурсы."],
  shinobi: ["Шиноби", "Действующие персонажи и их досье."],
  buildings: ["Сооружения", "Здания, их назначение, состав и изображения."],
  teams: ["Команды", "Состав, специализация и статус команд."],
  organizations: ["Организации", "Описание, участники и видимость организаций."],
  documents: ["Документы", "Документы и заметки деревни."],
  treasury: ["Казна", "Баланс деревни и история операций."],
  missions: ["Миссии", "Результаты миссий деревни по рангам."],
  awareness: ["Осведомлённость", "Уровни осведомлённости о других деревнях."],
  export: ["Экспорт", "Выгрузка данных деревни в PDF или JSON."],
};
const editableLists = new Set(["buildings", "teams", "organizations", "documents"]);
const itemLabels = {buildings: "Сооружение", teams: "Команда", organizations: "Организация", documents: "Документ"};
const memberSections = new Set(["buildings", "teams", "organizations"]);
const statusNames = {
  active: "Действует", inactive: "Неактивна", archived: "В архиве", disbanded: "Распущена",
  planned: "Запланировано", under_construction: "Строится", damaged: "Повреждено", closed: "Закрыто",
  document: "Документ", note: "Заметка",
};
const options = Object.fromEntries([
  ["villageStatus", ["active", "inactive", "archived"]],
  ["buildingStatus", ["planned", "under_construction", "active", "damaged", "closed", "archived"]],
  ["teamStatus", ["active", "disbanded"]],
  ["documentKind", ["document", "note"]],
].map(([key, keys]) => [key, keys.map((id) => ({id, name: statusNames[id]}))]));
const schemas = {
  profile: [
    ["name", "Краткое название", "required", 128], ["full_name", "Полное название", "text", 256],
    ["leader_name", "Глава деревни", "text", 256], ["status", "Статус", "villageStatus"],
    ["base_farms", "Базовое число ферм", "count"], ["base_mines", "Базовое число шахт", "count"],
    ["description", "Описание", "body"],
  ],
  buildings: [
    ["name", "Название", "required", 256], ["building_type_id", "Категория", "buildingType"],
    ["status", "Статус", "buildingStatus"],
    ["description", "Описание", "body"], ["effect", "Эффект", "body"],
  ],
  teams: [["name", "Название", "required", 256], ["specialization", "Специализация", "text", 256],
    ["status", "Статус", "teamStatus"], ["description", "Описание", "body"]],
  organizations: [["title", "Название", "required", 256], ["body", "Описание", "body"], ["is_private", "Только для администрации", "bool"]],
  documents: [["title", "Название", "required", 256], ["kind", "Тип", "documentKind"],
    ["body", "Текст", "body"], ["is_private", "Только для администрации", "bool"]],
  treasury: [["amount_ryo", "Изменение баланса, рё", "money"]],
  awareness: [["value", "Уровень осведомлённости", "score"]],
};
const standard = "admin-control";
const primary = "admin-control admin-primary";
const amount = new Intl.NumberFormat("ru-RU", {maximumFractionDigits: 0});
const ryo = (value) => value == null ? "Баланс не подтверждён" : amount.format(BigInt(value)) + " рё";

function feedback() {
  const message = node("p", "", "vmanage-feedback");
  message.setAttribute("role", "status");
  return message;
}

function show(message, text, failure = false) {
  message.textContent = text;
  message.dataset.error = String(failure);
}

function heading(context, title, detail, links) {
  const toolbar = node("header", "", "vmanage-heading");
  const label = node("div");
  label.append(node("h2", title));
  if (detail) label.append(node("p", detail));
  const actions = node("div", "", "vmanage-actions");
  actions.append(...links);
  toolbar.append(label, actions);
  context.root.append(toolbar);
}

function makeRoute(context, section, entry) {
  return [context.route, section, entry].filter(Boolean).join("/");
}

function villageLink(context, text, section, entry, prominent = false) {
  return routeLink(text, makeRoute(context, section, entry), prominent ? primary : standard);
}

async function overview(context) {
  const map = node("a", "Карта", standard);
  map.href = villageMapUrl(context.id);
  heading(context, "Управление деревней", context.name, [routeLink("К деревне", context.overview, standard), map]);
  const message = feedback();
  show(message, "Загружаем разделы…");
  context.root.append(message);
  try {
    const data = await context.json("");
    const list = node("nav", "", "vmanage-areas");
    list.setAttribute("aria-label", "Разделы управления деревней");
    for (const section of data.sections.filter((section) => areas[section])) {
      const link = routeLink("", makeRoute(context, section), "vmanage-area");
      link.append(node("strong", areas[section][0]), node("span", areas[section][1]));
      list.append(link);
    }
    message.remove();
    context.root.append(list);
  } catch (failure) {
    show(message, failure.message, true);
  }
}

function recordMeta(section, item) {
  if (section === "shinobi") return item.rank_name;
  if (section === "treasury") return [dateLabel(item.created_at), "Остаток " + ryo(item.balance_after_ryo)].filter(Boolean).join(" · ");
  if (section === "awareness") return item.value + " из 10";
  if (section === "missions") return [item.success_count + " выполнено", item.failure_count + " провалено"].join(" · ");
  return "";
}

function record(context, section, item) {
  const row = node("li", "", "vmanage-entry");
  const identity = node("div");
  const title = section === "missions" ? "Ранг " + item.mission_rank : item.name;
  identity.append(node("strong", title));
  const meta = recordMeta(section, item);
  if (meta) identity.append(node("small", meta));
  row.append(identity);
  if (editableLists.has(section) || section === "awareness") {
    row.append(villageLink(context, "Редактировать", section, item.id));
  } else if (section === "shinobi" && item.can_open_dossier) {
    row.append(routeLink("Досье", "characters/" + item.id, standard));
  } else if (section === "shinobi") {
    let profile = externalLink("Анкета", item.profile_url);
    if (!profile && /^tg:\/\/user\?id=[1-9]\d{0,18}$/.test(item.profile_url || "")) {
      profile = node("a", "Профиль в Telegram");
      profile.href = item.profile_url;
    }
    if (profile) {
      profile.className = standard;
      row.append(profile);
    }
  } else if (section === "treasury") {
    const change = node("strong", (BigInt(item.amount_ryo) > 0n ? "+" : "") + ryo(item.amount_ryo), "vmanage-money");
    change.dataset.income = String(BigInt(item.amount_ryo) > 0n);
    row.append(change);
  }
  return row;
}

function listEntries(context, section, {search = false} = {}) {
  const content = node("section", "", "vmanage-directory");
  const message = feedback();
  const list = node("ul", "", "vmanage-list");
  const more = button("Показать ещё", standard);
  more.hidden = true;
  context.root.append(content);
  let cursor = 0;
  let term = "";
  let generation = 0;
  if (search) {
    const form = node("form", "", "vmanage-search");
    const input = node("input");
    input.type = "search";
    input.placeholder = "Название";
    input.setAttribute("aria-label", "Поиск по названию");
    input.maxLength = 100;
    const searchButton = button("Найти", standard);
    searchButton.type = "submit";
    form.append(input, searchButton);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      term = input.value.trim();
      load();
    });
    form.addEventListener("search", () => {
      if (!input.value && term) {
        term = "";
        load();
      }
    });
    content.append(form);
  }
  content.append(message, list, more);

  async function load(append = false) {
    const version = ++generation;
    more.disabled = true;
    if (!append) {
      cursor = 0;
      more.hidden = true;
    }
    show(message, "Загружаем…");
    try {
      const query = new URLSearchParams({cursor, q: term});
      const data = await context.json("/entries/" + section + "?" + query);
      if (version !== generation || !content.isConnected) return;
      if (!append) list.replaceChildren();
      list.append(...data.items.map((item) => record(context, section, item)));
      show(message, list.children.length ? "" : term ? "По этому названию ничего не найдено." : "Здесь пока нет записей.");
      cursor = data.next_cursor;
      more.hidden = cursor == null;
    } catch (failure) {
      if (version === generation) show(message, failure.message, true);
    } finally {
      if (version === generation) more.disabled = false;
    }
  }
  more.addEventListener("click", () => load(true));
  load();
}

function directory(context, section) {
  const links = [villageLink(context, "К управлению")];
  if (editableLists.has(section)) links.push(villageLink(context, "Создать запись", section, "new", true));
  if (section === "buildings") links.push(routeLink("Вид игрока", context.overview + "/buildings/player", standard));
  if (section === "missions") {
    links.push(routeLink("Создать миссию", "missions/new/" + context.overview.split("/")[1], primary));
    links.push(routeLink("Все миссии", "missions", standard));
  }
  heading(context, areas[section][0], areas[section][1], links);
  if (section === "missions") missionCounts(context);
  else listEntries(context, section, {search: editableLists.has(section)});
}

function missionCounts(context) {
  const panel = node("section", "", "vmanage-directory");
  const list = node("div", "", "admin-mission-counts");
  const message = feedback();
  const reload = button("Обновить счётчики", standard);
  reload.hidden = true;
  panel.append(message, list, reload);
  context.root.append(panel);

  function rankForm(rank, initial) {
    const form = node("form", "", "vmanage-entry admin-mission-count-row");
    const label = node("h3", "Ранг " + rank);
    label.id = "mission-count-" + rank;
    form.setAttribute("aria-labelledby", label.id);
    const fields = ["Выполнено", "Провалено"].map((caption, index) => {
      const input = node("input");
      input.type = "number";
      input.min = "0";
      input.max = "2147483647";
      input.step = "1";
      input.required = true;
      input.value = initial[index];
      return {field: wrapField(caption, input), input};
    });
    const save = button("Сохранить", standard);
    save.type = "submit";
    save.disabled = true;
    const status = feedback();
    form.append(label, ...fields.map(({field}) => field), save, status);
    let previous = initial;
    let stale = false;
    const values = () => fields.map(({input}) => input.valueAsNumber);
    form.addEventListener("input", () => {
      save.disabled = stale || values().every((value, index) => value === previous[index]);
      if (!stale) show(status, "");
    });
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (save.disabled) return;
      const counts = values();
      save.disabled = reload.disabled = true;
      fields.forEach(({input}) => { input.disabled = true; });
      show(status, "Сохраняем…");
      try {
        await context.request(context.api + "/mission-statistics/" + rank, {
          method: "PATCH", body: JSON.stringify({previous, counts}),
        });
        previous = counts;
        show(status, "Сохранено.");
      } catch (failure) {
        stale = failure.status === 409;
        if (stale) reload.hidden = false;
        save.disabled = stale;
        show(status, failure.message, true);
      } finally {
        fields.forEach(({input}) => { input.disabled = false; });
        reload.disabled = false;
      }
    });
    return form;
  }

  async function load() {
    reload.hidden = true;
    list.replaceChildren();
    show(message, "Загружаем статистику…");
    try {
      const {items} = await context.json("/entries/missions");
      if (!panel.isConnected) return;
      const counts = new Map(items.map((entry) => [entry.mission_rank, [entry.success_count, entry.failure_count]]));
      list.append(...["D", "C", "B", "A", "S"].map((rank) => rankForm(rank, counts.get(rank) || [0, 0])));
      show(message, "После утверждения результата миссии счётчик обновляется автоматически.");
    } catch (failure) {
      show(message, failure.message, true);
      reload.hidden = false;
    }
  }
  reload.addEventListener("click", load);
  load();
}

async function allChoices(context, kind) {
  const results = [];
  let cursor = 0;
  do {
    const page = await context.json("/choices/" + kind + "?cursor=" + cursor);
    results.push(...page.items);
    cursor = page.next_cursor;
  } while (cursor != null && context.root.isConnected);
  return results;
}

function wrapField(label, control, full = false) {
  const wrapper = node("label", "", full ? "vmanage-field vmanage-field-full" : "vmanage-field");
  wrapper.append(node("span", label), control);
  return wrapper;
}

function inputFor(kind, limit, value, choices) {
  let input;
  if (choices) {
    input = node("select");
    if (kind === "buildingType" && value == null) {
      const placeholder = new Option("Выбрать категорию", "");
      placeholder.disabled = true;
      input.append(placeholder);
    }
    input.append(...choices.map((item) => new Option(item.name, item.id)));
    input.required = true;
  } else if (kind === "body") {
    input = node("textarea");
    input.rows = 6;
    input.maxLength = 20_000;
  } else {
    input = node("input");
    if (kind === "bool") {
      input.type = "checkbox";
      input.checked = value;
      return input;
    }
    if (["count", "score"].includes(kind)) {
      input.type = "number";
      input.min = 0;
      input.max = kind === "score" ? 10 : 2147483647;
      input.step = 1;
      input.required = kind === "score";
    } else if (kind === "money") {
      input.type = "text";
      input.inputMode = "numeric";
      input.pattern = "[+\\-]?[0-9]{1,19}";
      input.maxLength = 20;
      input.placeholder = "Например, -500 или +500";
      input.required = true;
    } else {
      input.type = "text";
      input.maxLength = limit;
      input.required = kind === "required";
    }
  }
  input.value = kind === "money" ? "" : value ?? "";
  return input;
}

function membersEditor(record, choices) {
  const section = node("fieldset", "", "vmanage-members");
  section.append(node("legend", "Состав"));
  const rows = node("div", "", "vmanage-member-rows");
  const empty = node("p", "Участники ещё не добавлены.", "vmanage-muted");
  const addBar = node("div", "", "vmanage-member-add");
  const choice = node("select");
  const add = button("Добавить", standard);
  addBar.append(wrapField("Выбрать персонажа", choice), add);
  const membersById = new Map((record.values.members || []).map((member) => [member.character_id, member.role]));
  const names = {...record.member_names, ...Object.fromEntries(choices.map((item) => [item.id, item.name]))};
  function draw() {
    rows.replaceChildren();
    for (const [id, role] of membersById) {
      const row = node("div", "", "vmanage-member");
      const roleInput = inputFor("text", 128, role);
      roleInput.addEventListener("input", () => membersById.set(id, roleInput.value.trim() || null));
      const name = names[id] || "Персонаж";
      const remove = button("Убрать", standard);
      remove.setAttribute("aria-label", "Убрать из состава " + name);
      remove.addEventListener("click", () => {
        membersById.delete(id);
        draw();
        choice.focus();
      });
      row.append(node("strong", name), wrapField("Роль в составе", roleInput), remove);
      rows.append(row);
    }
    choice.replaceChildren(...choices.filter((item) => !membersById.has(item.id)).map((item) => new Option(item.name, item.id)));
    empty.hidden = membersById.size !== 0;
    add.disabled = !choice.options.length;
    choice.disabled = add.disabled;
  }
  add.addEventListener("click", () => {
    if (!choice.value) return;
    membersById.set(choice.value, null);
    draw();
    rows.lastElementChild.querySelector("input").focus();
  });
  draw();
  section.append(empty, rows, addBar);
  const values = () => [...membersById].map(([character_id, role]) => ({character_id, role}));
  return {section, values, names};
}

function compareValue(value, kind, choices, names) {
  if (kind === "placement") return describePlacement(value);
  if (value == null || value === "") return "—";
  if (kind === "members") return value.map((member) => [names[member.character_id] || "Персонаж", member.role].filter(Boolean).join(" · ")).join("\n") || "—";
  if (kind === "buildingType") return choices.find((item) => item.id === value)?.name || "Категория";
  if (kind === "money") return ryo(value);
  if (typeof value === "boolean") return value ? "Да" : "Нет";
  return options[kind] ? statusNames[value] || String(value) : String(value);
}

function reviewChanges(container, data, fields, buildingTypes, names) {
  container.replaceChildren(node("h3", data.changes.delete ? "Подтвердите удаление" : "Проверьте изменения"));
  if (data.changes.delete) {
    container.append(node("p", "Запись будет удалена из деревни."));
    return;
  }
  const labels = Object.fromEntries(fields.map(([field, label, kind]) => [field, [label, kind]]));
  Object.assign(labels, {budget_ryo: ["Баланс", "money"], description: labels.description || ["Примечание", "body"], members: ["Состав", "members"]});
  labels.map_placement = ["Расположение", "placement"];
  const list = node("div", "", "vmanage-diff");
  for (const [key, change] of Object.entries(data.changes)) {
    const [label, kind] = labels[key] || [];
    if (!label || key === "description" && "amount_ryo" in data.changes) continue;
    const row = node("section", "", "vmanage-diff-row");
    row.append(node("h4", label));
    const pair = node("dl");
    for (const [title, value] of [["Было", change.before], ["Станет", change.after]]) {
      const cell = node("div");
      cell.append(node("dt", title), node("dd", compareValue(value, kind, buildingTypes, names)));
      pair.append(cell);
    }
    row.append(pair);
    list.append(row);
  }
  container.append(list);
}

function collect(fields, controls, original, roster) {
  const values = {};
  for (const [key, , kind] of fields) {
    const control = controls.get(key);
    let value = control.value;
    if (kind === "bool") value = control.checked;
    if (kind === "money") value = value.replace(/^\+/, "");
    if (["count", "score"].includes(kind)) value = value ? Number(value) : null;
    if (["text", "body"].includes(kind)) {
      if (value === (original[key] ?? "").replace(/\r\n?/g, "\n")) continue;
      if (!value.trim()) value = null;
    }
    if (value !== original[key]) values[key] = value;
  }
  if (roster && !roster.section.hidden) {
    const members = roster.values();
    if (JSON.stringify(members) !== JSON.stringify(original.members)) values.members = members;
  }
  return values;
}

function editorForm(context, section, entry, data, buildingTypes, members, path) {
  const fields = schemas[section];
  const form = node("form", "", "vmanage-form");
  const message = feedback();
  const editable = node("fieldset", "", "vmanage-editable");
  const grid = node("div", "", "vmanage-fields");
  const controls = new Map();
  for (const [key, label, kind, limit] of fields) {
    const control = inputFor(kind, limit, data.values[key], kind === "buildingType" ? buildingTypes : options[kind]);
    control.name = key;
    controls.set(key, control);
    const wrapper = wrapField(label, control, kind === "body" || kind === "bool");
    if (kind === "bool") wrapper.classList.add("vmanage-check");
    grid.append(wrapper);
  }
  const placement = section === "buildings"
    ? locationField(context.id, data.values.map_placement ?? legacyVillagePlacement(data.values.map_x, data.values.map_y))
    : null;
  if (placement) grid.append(placement.area);
  editable.append(grid);
  const roster = memberSections.has(section) ? membersEditor(data, members) : null;
  if (roster) editable.append(roster.section);
  if (roster && section === "buildings") {
    const type = controls.get("building_type_id");
    const toggleRoster = () => { roster.section.hidden = buildingTypes.find((item) => item.id === type.value)?.code !== "operational"; };
    type.addEventListener("change", toggleRoster);
    toggleRoster();
  }
  const reason = node("textarea");
  reason.rows = 2;
  reason.name = "reason";
  reason.required = true;
  reason.maxLength = 2000;
  editable.append(wrapField(section === "treasury" ? "Основание операции" : "Причина изменения", reason, true));

  const actions = node("div", "", "vmanage-actions");
  const preview = button("Проверить изменения", primary);
  preview.type = "submit";
  actions.append(preview);
  const review = node("section", "", "vmanage-review");
  review.hidden = true;
  const reviewBody = node("div");
  const reviewActions = node("div", "", "vmanage-actions");
  const confirm = button("Сохранить изменения", primary);
  const back = button("Продолжить редактирование", standard);
  reviewActions.append(confirm, back);
  review.append(reviewBody, reviewActions);
  form.append(editable, message, actions, review);
  context.root.append(form);
  let pending;
  let busy = false;
  const reload = button("Загрузить актуальную версию", standard);
  reload.hidden = true;
  reload.addEventListener("click", () => {
    context.root.replaceChildren();
    mountEditor(context, section, entry);
  });
  message.after(reload);
  function fail(failure) {
    show(message, failure.message, true);
    reload.hidden = failure.status !== 409;
  }
  function lock(value) {
    busy = value;
    confirm.disabled = back.disabled = preview.disabled = value;
  }
  async function prepare(values) {
    if (busy) return;
    if (!reason.reportValidity()) return;
    if (!reason.value.trim()) {
      show(message, "Укажите причину изменения.", true);
      reason.focus();
      return;
    }
    if (!Object.keys(values).length) {
      show(message, "Изменений пока нет.", true);
      return;
    }
    pending = {values, revision: data.revision, reason: reason.value.trim(), submission_key: crypto.randomUUID()};
    lock(true);
    reload.hidden = true;
    show(message, "Проверяем изменения…");
    try {
      const result = await context.json(path("preview"), {method: "POST", body: JSON.stringify(pending)});
      if (!Object.keys(result.changes).length) {
        show(message, "Изменений пока нет.", true);
        return;
      }
      show(message, "");
      reviewChanges(reviewBody, result, fields, buildingTypes, roster?.names || {});
      confirm.textContent = values.delete ? "Удалить запись" : "Сохранить изменения";
      editable.disabled = true;
      actions.hidden = true;
      review.hidden = false;
    } catch (failure) {
      fail(failure);
    } finally {
      lock(false);
      if (!review.hidden) back.focus();
    }
  }
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (!review.hidden) return;
    const values = collect(fields, controls, data.values, roster);
    const location = placement?.change();
    if (location !== undefined) values.map_placement = location;
    prepare(values);
  });
  if (entry && ["documents", "organizations"].includes(section)) {
    const remove = button("Удалить запись", standard + " vmanage-danger");
    remove.addEventListener("click", () => prepare({delete: true}));
    actions.append(remove);
  }
  back.addEventListener("click", () => {
    actions.hidden = false;
    editable.disabled = false;
    review.hidden = true;
    preview.focus();
  });
  confirm.addEventListener("click", async () => {
    if (!pending || busy) return;
    lock(true);
    show(message, "Сохраняем изменения…");
    try {
      const result = await context.json(path("save"), {method: "POST", body: JSON.stringify(pending)});
      if (!context.root.isConnected) return;
      if (result.values.delete || entry === "new") {
        location.hash = makeRoute(context, section, result.values.delete ? null : result.entry_id);
      } else {
        context.root.replaceChildren();
        mountEditor(context, section, entry, "Изменения сохранены.");
      }
    } catch (failure) {
      fail(failure);
      lock(false);
    }
  });
  if (section === "treasury" && data.values.budget_ryo == null) {
    editable.disabled = true;
    actions.hidden = true;
    show(message, "Операции доступны после подтверждения баланса.");
  }
}

async function mountEditor(context, section, entry, notice = "") {
  const message = feedback();
  const id = entry !== "new" && entry;
  const suffix = id ? "?entry_id=" + id : "";
  const path = (action) => "/editor/" + section + (action ? "/" + action : "") + suffix;
  const links = [editableLists.has(section) || section === "awareness"
    ? villageLink(context, "К списку", section) : villageLink(context, "К управлению")];
  if (section === "buildings" && id) links.push(routeLink("Страница здания", context.overview + "/buildings/admin/" + id, standard));
  const title = entry === "new" ? "Создание записи" : areas[section][0];
  heading(context, title, context.name, links);
  const caption = context.root.querySelector("h2");
  context.root.append(message);
  show(message, "Загружаем форму…");
  try {
    const [data, types, members] = await Promise.all([
      context.json(path()),
      section === "buildings" ? allChoices(context, "building_type") : [],
      memberSections.has(section) ? allChoices(context, "character") : [],
    ]);
    if (!context.root.isConnected) return;
    if (section === "buildings" && data.values.building_type_id && !types.some((type) => type.id === data.values.building_type_id)) {
      types.unshift({id: data.values.building_type_id, name: data.reference_names.building_type_id || "Текущая категория"});
    }
    caption.textContent = section === "awareness" ? data.reference_names.target_village_id
      : editableLists.has(section) ? (data.values.name || data.values.title || itemLabels[section] + " · создание")
      : title;
    show(message, notice);
    if (section === "treasury") context.root.append(node("p", ryo(data.values.budget_ryo), "vmanage-balance"));
    editorForm(context, section, entry, data, types, members, path);
    if (section === "treasury") {
      context.root.append(node("h3", "История операций"));
      listEntries(context, "treasury");
    }
    if (section === "buildings" && id) files(context, id);
  } catch (failure) {
    show(message, failure.message, true);
    const retry = button("Повторить загрузку", standard);
    retry.addEventListener("click", () => {
      context.root.replaceChildren();
      mountEditor(context, section, entry, notice);
    });
    context.root.append(retry);
  }
}

async function download(context, path, name) {
  const result = await context.request(context.api + path);
  const url = URL.createObjectURL(await result.blob());
  const link = node("a");
  link.href = url;
  link.download = name;
  context.root.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function files(context, id) {
  const path = "/buildings/" + id + "/files";
  const panel = node("section", "", "vmanage-files");
  panel.append(node("h3", "Изображения и файлы"));
  const upload = node("form", "", "vmanage-file-upload");
  const chooser = node("input");
  chooser.type = "file";
  chooser.required = true;
  const send = button("Загрузить", primary);
  send.type = "submit";
  upload.append(wrapField("Файл до 10 МБ", chooser), send);
  const filePicker = mountFilePicker(chooser);
  const info = feedback();
  const items = node("ul", "", "vmanage-list");
  const more = button("Показать ещё", standard);
  more.hidden = true;
  panel.append(upload, info, items, more);
  context.root.append(panel);
  let cursor = 0;
  let generation = 0;
  let submissionKey;
  chooser.addEventListener("change", () => { submissionKey = crypto.randomUUID(); });
  function fileRow(item) {
    const row = node("li", "", "vmanage-entry vmanage-file");
    const name = button(item.name, "vmanage-download");
    const actions = node("div", "", "vmanage-actions");
    const remove = button("Убрать", standard);
    remove.setAttribute("aria-label", "Убрать файл " + item.name);
    name.addEventListener("click", () => perform(() => download(context, path + "/" + item.id, item.name), name));
    remove.addEventListener("click", () => {
      const cancel = button("Отмена", standard);
      const confirm = button("Убрать файл", standard + " vmanage-danger");
      cancel.addEventListener("click", () => {
        actions.replaceChildren(remove);
        remove.focus();
      });
      confirm.addEventListener("click", () => perform(async () => {
        cancel.disabled = true;
        try {
          await context.request(context.api + path + "/" + item.id, {method: "DELETE"});
          await load();
        } finally {
          cancel.disabled = false;
        }
      }, confirm));
      actions.replaceChildren(confirm, cancel);
      cancel.focus();
    });
    actions.append(remove);
    row.append(name, actions);
    return row;
  }
  async function perform(task, control) {
    control.disabled = true;
    show(info, "");
    try {
      await task();
    } catch (failure) {
      show(info, failure.message, true);
    } finally {
      control.disabled = false;
    }
  }
  async function load(append = false) {
    const version = ++generation;
    show(info, "Загружаем список файлов…");
    more.disabled = true;
    try {
      const data = await context.json(path + "?cursor=" + (append ? cursor : 0));
      if (version !== generation || !panel.isConnected) return;
      if (!append) items.replaceChildren();
      items.append(...data.items.map(fileRow));
      cursor = data.next_cursor;
      more.hidden = cursor == null;
      show(info, items.children.length ? "" : "Файлов пока нет.");
    } catch (failure) {
      if (version === generation) show(info, failure.message, true);
    } finally {
      if (version === generation) more.disabled = false;
    }
  }
  upload.addEventListener("submit", (event) => {
    event.preventDefault();
    const file = chooser.files[0];
    if (!file) return;
    if (file.size > 10 * 1024 * 1024) {
      show(info, "Размер файла превышает 10 МБ.", true);
      return;
    }
    perform(async () => {
      chooser.disabled = true;
      show(info, "Загружаем файл…");
      try {
        await context.request(context.api + path, {method: "POST", body: file, headers: {
          "X-Attachment-Name": encodeURIComponent(file.name), "X-Submission-Key": submissionKey ??= crypto.randomUUID(),
        }});
        filePicker.clear();
        submissionKey = null;
        await load();
      } finally {
        chooser.disabled = false;
      }
    }, send);
  });
  more.addEventListener("click", () => load(true));
  load();
}

function exportsPanel(context) {
  heading(context, areas.export[0], context.name, [routeLink("К деревне", context.overview, standard)]);
  const form = node("form", "", "vmanage-export");
  const select = node("select");
  select.append(new Option("PDF", "pdf"), new Option("JSON", "json"));
  const send = button("Отправить в чат", primary);
  send.type = "submit";
  const message = feedback();
  form.append(wrapField("Формат", select), send);
  context.root.append(form, message);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    send.disabled = true;
    show(message, "Готовим файл…");
    try {
      await context.request(context.api + "/export/" + select.value, {method: "POST"});
      show(message, "Файл отправлен в чат с ботом.");
    } catch (failure) {
      show(message, failure.message, true);
    } finally {
      send.disabled = false;
    }
  });
}

export function mountVillageManagement(container, {id, name, section, entry, apiRequest}) {
  const activeSection = Object.hasOwn(areas, section) ? section : null;
  const root = node("div", "", "vmanage");
  root.dataset.section = activeSection || "overview";
  container.append(root);
  const base = "villages/" + id;
  const api = "/app/admin/" + base + "/manage";
  const context = {
    root, id, name, api, overview: base, route: base + "/manage", request: apiRequest,
    json: async (path, options) => (await apiRequest(api + path, options)).json(),
  };
  if (activeSection === "export") exportsPanel(context);
  else if (activeSection === "profile" || activeSection === "treasury" || (entry && schemas[activeSection])) {
    mountEditor(context, activeSection, entry);
  } else if (activeSection) directory(context, activeSection);
  else overview(context);
}
