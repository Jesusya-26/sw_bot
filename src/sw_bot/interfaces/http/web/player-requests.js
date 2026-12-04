import {button, dateLabel, display, externalLink, field, node, routeLink} from "./player-ui.js";

const types = {
  character_registration: "Анкета регистрации",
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
const statuses = {
  pending: "На рассмотрении",
  approved: "Принята",
  rejected: "Отклонена",
  cancelled: "Отменена",
};
const filterLabels = {
  "": "Все статусы",
  pending: "На рассмотрении",
  approved: "Принятые",
  rejected: "Отклонённые",
  cancelled: "Отменённые",
};

let savedStatus = "";
let offsets = [0];

function badge(status) {
  const result = node("span", statuses[status] || "Статус неизвестен", "player-badge");
  result.dataset.status = status;
  return result;
}

function time(value) {
  const label = dateLabel(value);
  if (!label) return null;
  const result = node("time", label, "player-request-date");
  result.dateTime = value;
  return result;
}

function renderRow(item) {
  const row = node("article", "", "player-request-row");
  const link = routeLink("№ " + item.id + " · " + (types[item.type] || "Игровая заявка"), "requests/" + item.id);
  row.append(link, badge(item.status));
  if (item.description) row.append(node("p", item.description, "player-request-description player-muted"));
  const submitted = time(item.created_at);
  if (submitted) row.append(submitted);
  return row;
}

function detailValue({value, field, before, after}) {
  if (before !== undefined && after !== undefined) {
    return node("span", display(before, true) + " → " + display(after, true));
  }
  const values = Array.isArray(value) ? value : [value];
  if (values.length && values.every((item) => typeof item === "string" && /^https?:\/\//i.test(item))) {
    const links = node("ul", "", "player-links");
    for (const item of values) {
      const link = externalLink(item, item);
      if (!link) return node("span", display(value));
      const element = node("li");
      element.append(link);
      links.append(element);
    }
    return links;
  }
  return node("span", display(value, field === "height_cm" || field === "weight_kg"));
}

async function mountDetail(context) {
  const item = await context.json("/requests/" + encodeURIComponent(context.route.id));
  if (!context.active()) return;
  context.setTitle("Заявка № " + item.id);
  context.actions.append(routeLink("К списку", "requests", "player-button"));
  const panel = node("article", "", "player-card");
  panel.append(node("h2", types[item.type] || "Игровая заявка"));
  const submitted = time(item.created_at);
  const dateRow = node("div", "", "player-actions");
  dateRow.append(badge(item.status));
  if (submitted) dateRow.append(submitted);
  panel.append(dateRow);
  if (item.description) panel.append(node("p", item.description, "player-prose"));
  const details = node("dl", "", "player-request-details");
  for (const entry of item.details) {
    const pair = node("div");
    const value = node("dd");
    value.append(detailValue(entry));
    pair.append(node("dt", entry.label), value);
    details.append(pair);
  }
  if (item.reviewer_comment) {
    const reason = node("div");
    reason.append(node("dt", "Комментарий проверяющего"), node("dd", item.reviewer_comment));
    details.append(reason);
  }
  if (details.childElementCount) panel.append(details);
  context.content.append(panel);
}

export async function mountRequests(context) {
  if (context.route.id) {
    await mountDetail(context);
    return;
  }
  context.actions.append(routeLink("Подать заявку", "new-request", "player-button player-primary"));
  const stack = node("div", "", "player-stack");
  const status = node("select");
  for (const [value, label] of Object.entries(filterLabels)) {
    const option = node("option", label);
    option.value = value;
    status.append(option);
  }
  status.value = savedStatus;
  const filter = field("Статус", status);
  filter.classList.add("player-filter");
  const rows = node("section", "", "player-card player-request-list");
  rows.setAttribute("aria-label", "Список заявок");
  rows.hidden = true;
  const notice = node("p", "", "player-notice");
  notice.setAttribute("role", "status");
  const error = node("p", "", "player-form-error");
  error.setAttribute("role", "alert");
  error.hidden = true;
  const retry = button("Повторить загрузку");
  retry.hidden = true;
  const controls = node("nav", "", "player-pagination");
  controls.setAttribute("aria-label", "Страницы заявок");
  const previous = button("Назад");
  const next = button("Вперёд");
  controls.append(previous, next);
  stack.append(filter, notice, rows, error, retry, controls);
  context.content.append(stack);

  let generation = 0;
  let nextOffset = null;
  async function load() {
    const revision = ++generation;
    const current = () => revision === generation && context.active();
    previous.disabled = next.disabled = true;
    error.hidden = retry.hidden = true;
    notice.textContent = "Загружаем заявки…";
    notice.hidden = false;
    rows.hidden = true;
    rows.replaceChildren();
    const params = new URLSearchParams({offset: offsets.at(-1)});
    if (savedStatus) params.set("status", savedStatus);
    try {
      const result = await context.json("/requests?" + params);
      if (!current()) return;
      nextOffset = result.next_offset;
      rows.replaceChildren(...result.items.map(renderRow));
      rows.hidden = result.items.length === 0;
      notice.textContent = savedStatus ? "Заявок с этим статусом пока нет." : "Здесь появятся отправленные заявки.";
      notice.hidden = !rows.hidden;
      previous.disabled = offsets.length === 1;
      next.disabled = nextOffset === null;
    } catch (failure) {
      if (!current() || context.handleAuth(failure)) return;
      notice.hidden = true;
      error.textContent = failure.message;
      error.hidden = retry.hidden = false;
    }
  }

  status.addEventListener("change", () => {
    savedStatus = status.value;
    offsets = [0];
    load();
  });
  previous.addEventListener("click", () => {
    offsets.pop();
    load();
  });
  next.addEventListener("click", () => {
    offsets.push(nextOffset);
    load();
  });
  retry.addEventListener("click", load);
  await load();
}
