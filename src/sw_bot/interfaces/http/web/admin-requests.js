import {apiRequest} from "./telegram.js";
import {display} from "./player-ui.js";

const endpoint = "/app/admin/requests";
const statuses = {auto: "Автоматически", all: "Все статусы", pending: "На проверке", approved: "Приняты", rejected: "Отклонены", cancelled: "Отменены"};
const statusLabels = {pending: "На проверке", approved: "Принята", rejected: "Отклонена", cancelled: "Отменена"};
const sorts = {auto: "По умолчанию", decided: "Сначала недавно рассмотренные", newest: "Сначала новые", oldest: "Сначала старые", priority: "Сначала SHINOBIPASS"};
const types = {
  character_registration: "Анкета и происхождение",
  character_profile: "Досье и профиль",
  post: "Игровой пост",
  combat_technique: "Боевая техника",
  social_technique: "Социальная техника",
  inventory: "Инвентарь",
  mission: "Миссия",
  battle: "Бой",
  team: "Команда",
  building: "Здание",
  village_budget: "Бюджет деревни",
  village_awareness: "Осведомлённость деревни",
  manual_adjustment: "Изменения персонажа",
};
const choiceFields = [
  {kind: "village", key: "village_id", title: "Деревня", all: "Все деревни", selected: "Выбранная деревня"},
  {kind: "submitter", key: "submitter_user_id", title: "Заявитель", all: "Все заявители", selected: "Выбранный заявитель"},
];
const dateFormat = new Intl.DateTimeFormat("ru-RU", {day: "2-digit", month: "2-digit", year: "numeric"});
const timestampFormat = new Intl.DateTimeFormat("ru-RU", {
  day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit", timeZone: "Europe/Moscow",
});
const initialFilters = {status: "auto", request_type: "", village_id: "", submitter_user_id: "", sort: "auto", page: 1};
let savedFilters = {...initialFilters};

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text) element.textContent = text;
  if (className) element.className = className;
  return element;
}

function button(text, className) {
  const element = node("button", text, className);
  element.type = "button";
  return element;
}

function option(value, label) {
  const element = node("option", label);
  element.value = value;
  return element;
}

function filter(title, options) {
  const label = node("label", "", "request-filter");
  const select = node("select");
  select.append(...Object.entries(options).map(([value, text]) => option(value, text)));
  label.append(node("span", title), select);
  return {label, select};
}

function tableFrame() {
  const table = node("table", "", "request-table");
  table.setAttribute("role", "table");
  table.setAttribute("aria-label", "Очередь заявок");
  const head = node("thead");
  head.setAttribute("role", "rowgroup");
  const headers = node("tr");
  headers.setAttribute("role", "row");
  for (const title of ["Номер", "Заявка", "Заявитель", "Поступила", "Статус"]) {
    const cell = node("th", title);
    cell.scope = "col";
    cell.setAttribute("role", "columnheader");
    headers.append(cell);
  }
  head.append(headers);
  const body = node("tbody");
  body.setAttribute("role", "rowgroup");
  table.append(head, body);
  return {table, body};
}

function requestRow(item, openRequest) {
  const row = node("tr");
  row.setAttribute("role", "row");
  const number = node("th", "", "request-number");
  number.scope = "row";
  number.setAttribute("role", "rowheader");
  const id = button("№ " + item.request_id, "request-link");
  id.setAttribute("aria-label", "Открыть заявку № " + item.request_id);
  id.addEventListener("click", () => openRequest(item.request_id));
  number.append(id);
  const subject = node("td", "", "request-subject");
  subject.append(node("strong", types[item.request_type] || "Игровая заявка"));
  if (item.description) subject.append(node("span", item.description, "request-description"));
  const submitter = node("td", item.submitter || "—", "request-submitter");
  const submitted = node("td", "", "request-date");
  const date = item.created_at && new Date(item.created_at);
  if (date && !Number.isNaN(date.getTime())) {
    const time = node("time", dateFormat.format(date));
    time.dateTime = date.toISOString();
    submitted.append(time);
  } else {
    submitted.textContent = "—";
  }
  const status = node("td", "", "request-state");
  const state = node("span", statusLabels[item.status] || "Неизвестен", "request-badge");
  state.dataset.status = item.status;
  status.append(state);
  for (const cell of [subject, submitter, submitted, status]) cell.setAttribute("role", "cell");
  row.append(number, subject, submitter, submitted, status);
  return row;
}

function reviewHeader(data) {
  const header = node("header", "", "request-review-header");
  const identity = node("div", "", "request-review-identity");
  const title = node("h2", [data.section || types[data.request_type] || "Заявка", data.subject]
    .filter(Boolean).join(" · "));
  const detail = node("div", "", "request-review-meta");
  if (data.submitter) detail.append(node("span", data.submitter));
  if (data.submitted_at) {
    const date = new Date(data.submitted_at);
    if (!Number.isNaN(date.getTime())) {
      const time = node("time", timestampFormat.format(date) + " МСК");
      time.dateTime = date.toISOString();
      detail.append(time);
    }
  }
  identity.append(title, detail);
  const status = node("span", statusLabels[data.status] || "Неизвестен", "request-badge");
  status.dataset.status = data.status;
  header.append(identity, status);
  return header;
}

function valueCell(label, value, style) {
  const cell = node("div", "", "request-review-value " + style);
  cell.append(node("span", label, "request-review-value-label"),
    node("span", display(value, true)));
  return cell;
}

function reviewComparison(data) {
  const changes = node("section", "", "request-review-changes");
  changes.append(node("h3", "Изменения в заявке"));
  let character = data.subject;
  for (const group of data.changes) {
    if (group.character && group.character !== character) {
      character = group.character;
      changes.append(node("h4", character, "request-review-character"));
    }
    const card = node("section", "", "request-review-group");
    const title = node("div", "", "request-review-group-title");
    title.append(node("h4", group.title));
    if (group.count > 1) title.append(node("span", "× " + group.count, "request-review-count"));
    card.append(title);
    if (group.note) card.append(node("p", group.note, "request-review-note"));
    if (group.rows?.length) {
      const fields = node("dl", "", "request-review-fields");
      for (const row of group.rows) {
        const values = node("dd", "", "request-review-values");
        values.append(valueCell("До", row.before, "request-review-before"), valueCell("После", row.after, "request-review-after"));
        const line = node("div", "", "request-review-field");
        line.append(node("dt", row.label), values);
        fields.append(line);
      }
      card.append(fields);
    }
    changes.append(card);
  }
  return changes;
}

function decisionForm(approve, reject, activate) {
  const form = node("form", "", "request-decision-form");
  const fieldset = node("fieldset");
  fieldset.append(node("legend", "Решение"));
  const choices = [
    {control: approve, title: "Одобрить", hint: "Применить показанные изменения", label: "Подтвердить одобрение"},
    {control: reject, title: "Отклонить", hint: "Потребуется указать причину", label: "Указать причину"},
  ].filter(({control}) => control);
  const submit = button("Продолжить", "admin-primary");
  submit.type = "submit";
  submit.disabled = true;
  for (const [index, choice] of choices.entries()) {
    const option = node("label", "", "request-decision-option");
    option.dataset.intent = choice.control.intent;
    const radio = node("input");
    radio.type = "radio";
    radio.name = "decision";
    radio.value = String(index);
    radio.required = true;
    const copy = node("span");
    copy.append(node("strong", choice.title), node("small", choice.hint));
    option.append(radio, copy);
    fieldset.append(option);
    radio.addEventListener("change", () => {
      submit.disabled = false;
      submit.textContent = choice.label;
      submit.dataset.intent = choice.control.intent;
    });
  }
  form.append(fieldset, submit);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const choice = choices[new FormData(form).get("decision")];
    if (choice) activate(choice.control.action);
  });
  return form;
}

function reviewTools(controls, renderControl) {
  const materials = new Set(["rvview", "rsources", "sources", "req"]);
  const groups = [
    {title: "Материалы заявки", items: controls.filter(({intent}) => materials.has(intent))},
    {title: "Действия с заявкой", items: controls.filter(({intent}) => !materials.has(intent))},
  ];
  return groups.flatMap(({title, items}) => {
    const links = items.map(renderControl).filter(Boolean);
    if (!links.length) return [];
    const section = node("section", "", "request-review-tools");
    const list = node("ul");
    for (const link of links) {
      const item = node("li");
      item.append(link);
      list.append(item);
    }
    section.append(node("h3", title), list);
    return [section];
  });
}

export function renderReview(article, data, controls, {activate, renderControl, renderText}) {
  article.classList.add("request-review");
  article.dataset.rejecting = String(data.rejecting);
  article.append(reviewHeader(data));
  const layout = node("div", "", "request-review-layout");
  const dossier = node("div", "", "request-review-content");
  if (data.reason || data.source) {
    const reason = node("section", "", "request-review-reason");
    reason.append(node("h3", "Основание"));
    if (data.reason) reason.append(node("p", data.reason));
    const source = data.source && renderControl({text: "Открыть пост-основание", url: data.source});
    if (source) reason.append(source);
    dossier.append(reason);
  }
  if (data.posts?.length) {
    const sources = node("section", "", "request-review-reason");
    const links = node("ul", "", "request-post-links");
    for (const [index, url] of data.posts.entries()) {
      const link = renderControl({text: "Открыть пост " + (index + 1), url});
      if (link) {
        const row = node("li");
        row.append(link);
        links.append(row);
      }
    }
    sources.append(node("h3", "Новые посты"), links);
    dossier.append(sources);
  }
  if (data.profile) {
    const profile = node("section", "", "request-review-reason");
    profile.append(node("h3", "Профиль"), node("p", data.profile));
    dossier.append(profile);
  }
  if (data.changes?.length) dossier.append(reviewComparison(data));
  if (data.body?.trim()) renderText(dossier, data.body);
  if (!dossier.childElementCount) dossier.append(node("p", "Подробности изменений недоступны.", "request-review-note"));

  const aside = node("aside", "", "request-review-actions");
  const approve = controls.find(({intent}) => intent === "approve");
  const reject = controls.find(({intent}) => intent === "reject");
  if (data.issues) {
    const issue = node("section", "", "request-review-issues");
    issue.append(node("h3", "Требуется проверка"), node("p", data.issues));
    aside.append(issue);
  }
  if (data.rejecting) {
    const slot = node("div", "", "request-rejection-input");
    slot.append(node("h3", "Отклонение заявки"));
    aside.append(slot);
  } else if (approve || reject) {
    aside.append(decisionForm(approve, reject, activate));
  }
  if (data.review_note) {
    const note = node("section", "", "request-review-reason");
    note.append(node("h3", "Комментарий проверяющего"), node("p", data.review_note));
    dossier.append(note);
  }
  const other = controls.filter(({intent}) => !["approve", "reject", "qback"].includes(intent));
  if (data.rejecting) {
    const cancel = other.map(renderControl).filter(Boolean);
    if (cancel.length) {
      const commands = node("div", "", "request-rejection-actions");
      commands.append(...cancel);
      aside.append(commands);
    }
  } else {
    aside.append(...reviewTools(other, renderControl));
  }
  layout.append(dossier);
  if (aside.childElementCount) layout.append(aside);
  article.append(layout);
}

export async function mountRequests(container, {openRequest, onError} = {}) {
  const filters = {...savedFilters};
  const queue = node("div", "", "request-queue");
  const controls = node("div", "", "request-filters");
  const status = filter("Статус", statuses);
  const type = filter("Тип заявки", {"": "Все типы", ...types});
  const sort = filter("Сортировка", sorts);
  status.select.name = "status";
  type.select.name = "request_type";
  sort.select.name = "sort";
  status.select.value = filters.status;
  type.select.value = filters.request_type;
  sort.select.value = filters.sort;
  const choices = choiceFields.map((field) => {
    const picker = filter(field.title, {"": field.all});
    picker.select.name = field.key;
    const more = button("Ещё", "request-more");
    more.setAttribute("aria-label", "Загрузить ещё · " + field.title);
    more.hidden = true;
    const wrapper = node("div", "", "request-choice");
    wrapper.append(picker.label, more);
    return {...field, ...picker, more, wrapper, page: 0, generation: 0};
  });
  const reset = button("Сбросить", "request-reset");
  reset.setAttribute("aria-label", "Сбросить фильтры и сортировку");
  controls.append(status.label, type.label, ...choices.map((choice) => choice.wrapper), sort.label, reset);

  const {table, body} = tableFrame();
  table.hidden = true;
  const tablePanel = node("div", "", "request-table-panel");
  const empty = node("p", "", "request-empty");
  const localError = node("div", "", "request-error");
  localError.setAttribute("role", "alert");
  const retry = button("Повторить загрузку");
  retry.hidden = true;
  tablePanel.append(table, empty, localError, retry);
  const pagination = node("div", "", "request-pagination");
  const counts = node("span", "", "request-count");
  counts.setAttribute("role", "status");
  const pageControls = node("nav", "", "request-page-controls");
  pageControls.setAttribute("aria-label", "Страницы заявок");
  const previous = button("Назад");
  const next = button("Вперёд");
  pageControls.append(previous, next);
  pagination.append(counts, pageControls);
  queue.append(controls, tablePanel, pagination);
  container.replaceChildren(queue);

  let listGeneration = 0;
  const active = () => queue.parentNode === container && queue.isConnected;
  const filtered = () => filters.status !== "auto" || Boolean(filters.request_type || filters.village_id || filters.submitter_user_id);

  function report(failure) {
    if (failure.status === 401 || failure.status === 403) {
      listGeneration += 1;
      savedFilters = {...initialFilters};
      body.replaceChildren();
      table.hidden = true;
      empty.textContent = "";
      counts.textContent = "";
      localError.textContent = onError ? "" : failure.message;
      tablePanel.setAttribute("aria-busy", "false");
      reset.disabled = previous.disabled = next.disabled = status.select.disabled = type.select.disabled = sort.select.disabled = true;
      for (const choice of choices) {
        choice.generation += 1;
        choice.select.replaceChildren(option("", choice.all));
        choice.select.disabled = true;
        choice.more.hidden = true;
      }
      onError?.(failure);
    }
  }

  async function loadList() {
    const generation = ++listGeneration;
    const params = new URLSearchParams(Object.entries(filters).filter(([, value]) => value !== ""));
    const current = () => generation === listGeneration && active();
    previous.disabled = next.disabled = true;
    reset.disabled = !filtered() && filters.sort === initialFilters.sort;
    tablePanel.setAttribute("aria-busy", "true");
    counts.textContent = "Загружаем заявки…";
    table.hidden = true;
    body.replaceChildren();
    empty.textContent = "";
    localError.textContent = "";
    retry.hidden = true;
    try {
      const data = await (await apiRequest(endpoint + "?" + params)).json();
      if (!current()) return;
      const allowedTypes = Object.entries(types).filter(([value]) =>
        value === "character_registration" ? data.request_scope.questionnaires : data.request_scope.game,
      );
      if (type.select.options.length !== allowedTypes.length + 1) {
        type.select.replaceChildren(option("", "Все типы"), ...allowedTypes.map(([value, title]) => option(value, title)));
        type.select.value = filters.request_type;
      }
      if (!type.select.value && filters.request_type) {
        change("request_type", "");
        return;
      }
      filters.page = data.page;
      savedFilters = {...filters};
      const items = data.items;
      const start = (data.page - 1) * data.page_size + 1;
      body.append(...items.map((item) => requestRow(item, openRequest)));
      table.hidden = items.length === 0;
      if (!items.length) {
        empty.textContent = filtered()
          ? "По этим фильтрам заявок нет. Измени условия или сбрось фильтры."
          : "Заявок пока нет.";
      }
      counts.textContent = items.length ? start + "–" + (start + items.length - 1) + " из " + data.total : "0 заявок";
      previous.disabled = data.page <= 1;
      next.disabled = data.page * data.page_size >= data.total;
    } catch (failure) {
      if (!current()) return;
      localError.textContent = failure.message;
      retry.hidden = failure.status === 401 || failure.status === 403;
      counts.textContent = "";
      report(failure);
    } finally {
      if (current()) tablePanel.setAttribute("aria-busy", "false");
    }
  }

  async function loadChoices(choice, replace = false) {
    const generation = ++choice.generation;
    const page = replace ? 1 : choice.page + 1;
    const params = new URLSearchParams({kind: choice.kind, status: filters.status, page});
    const current = () => generation === choice.generation && active();
    choice.more.disabled = true;
    choice.select.disabled = true;
    if (replace) {
      const stored = filters[choice.key];
      const selectedLabel = choice.select.selectedOptions[0]?.value === stored
        ? choice.select.selectedOptions[0].textContent : choice.selected;
      choice.select.replaceChildren(option("", choice.all));
      if (stored) choice.select.append(option(stored, selectedLabel));
      choice.select.value = stored;
      choice.page = 0;
      choice.more.hidden = true;
    }
    try {
      const {items, has_more: hasMore} = await (await apiRequest(endpoint + "/filter-options?" + params)).json();
      if (!current()) return;
      for (const item of items) {
        const existing = Array.from(choice.select.options).find((entry) => entry.value === item.id);
        if (existing) existing.textContent = item.label;
        else choice.select.append(option(item.id, item.label));
      }
      choice.page = page;
      choice.more.textContent = "Ещё";
      choice.more.setAttribute("aria-label", "Загрузить ещё · " + choice.title);
      choice.more.hidden = !hasMore;
    } catch (failure) {
      if (!current()) return;
      if (failure.status === 401 || failure.status === 403) {
        report(failure);
      } else {
        choice.more.textContent = "Повторить";
        choice.more.setAttribute("aria-label", "Повторить загрузку · " + choice.title);
        choice.more.hidden = false;
      }
    } finally {
      if (current()) {
        choice.select.disabled = false;
        choice.more.disabled = false;
      }
    }
  }

  function change(key, value) {
    filters[key] = value;
    filters.page = 1;
    loadList();
  }

  status.select.addEventListener("change", () => {
    change("status", status.select.value);
    for (const choice of choices) loadChoices(choice, true);
  });
  type.select.addEventListener("change", () => change("request_type", type.select.value));
  sort.select.addEventListener("change", () => change("sort", sort.select.value));
  for (const choice of choices) {
    choice.select.addEventListener("change", () => change(choice.key, choice.select.value));
    choice.more.addEventListener("click", () => loadChoices(choice));
  }
  reset.addEventListener("click", () => {
    const reloadChoices = filters.status !== "auto";
    Object.assign(filters, initialFilters);
    status.select.value = filters.status;
    type.select.value = "";
    sort.select.value = filters.sort;
    for (const choice of choices) {
      choice.select.value = "";
      if (reloadChoices) loadChoices(choice, true);
    }
    loadList();
  });
  previous.addEventListener("click", () => {
    filters.page -= 1;
    loadList();
  });
  next.addEventListener("click", () => {
    filters.page += 1;
    loadList();
  });
  retry.addEventListener("click", loadList);

  await Promise.all([loadList(), ...choices.map((choice) => loadChoices(choice, true))]);
}
