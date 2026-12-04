import {button, dateLabel, externalLink, field, node, routeLink, villageScene} from "./player-ui.js";

const roleNames = {
  superadmin: "Суперадминистратор",
  village_admin: "Администратор деревни",
  questionnaire_reviewer: "Анкетолог",
};

const characterStatuses = {active: "Текущий", dead: "Погиб", archived: "Архив"};
const postStatuses = {approved: "Одобрен", pending: "На проверке", rejected: "Отклонён", cancelled: "Отменён"};
const postTypes = {solo: "Соло-пост", co_role: "Соролевой пост"};
const battleResults = {win: "Победа", loss: "Поражение", draw: "Ничья", unknown: "Без указанного итога"};
const missionResults = {success: "Успех", failure: "Провал", mixed: "Смешанный итог", unknown: "Без указанного итога"};
const eventStatuses = {
  planned: "Запланировано", in_progress: "В процессе", cancelled: "Отменено",
};
const numberFormat = new Intl.NumberFormat("ru-RU");
const count = (value) => numberFormat.format(value ?? 0);
const total = (values) => Object.values(values).reduce((sum, value) => sum + value, 0);

function facts(rows) {
  const list = node("dl", "", "player-facts");
  for (const [label, value] of rows) {
    if (!value) continue;
    const pair = node("div");
    pair.append(node("dt", label), node("dd", value));
    list.append(pair);
  }
  return list;
}

export async function mountAccount(context) {
  const {profile, roles, character, membership} = await context.json("/account");
  if (!context.active()) return;
  const name = [profile.first_name, profile.last_name].filter(Boolean).join(" ").trim();
  const username = profile.username ? "@" + profile.username : "";
  const identity = node("section", "", "player-card player-account-identity");
  const initials = (name || profile.username || "").split(/\s+/).slice(0, 2)
    .map((word) => Array.from(word)[0]).join("").toUpperCase();
  if (initials) {
    const avatar = node("span", initials, "player-account-avatar");
    avatar.setAttribute("aria-hidden", "true");
    identity.append(avatar);
  }
  const identityBody = node("div");
  identityBody.append(node("h2", name || username || "Аккаунт Telegram"));
  if (name && username) identityBody.append(node("p", username, "player-muted"));
  identity.append(identityBody);

  const details = node("section", "", "player-card player-account-panel");
  details.append(node("h2", "Аккаунт и доступ"), facts([
    ["Роль в Shinobi Way", roles.map((role) => roleNames[role]).filter(Boolean).join(", ") || "Игрок"],
    ["В проекте с", dateLabel(profile.created_at)],
    ["SHINOBIPASS", membership.source === "administrator" ? "Включён по роли" : "Активен"],
    ["Действует до", dateLabel(membership.expires_at)],
  ]));
  context.content.append(identity);
  if (character) {
    const cards = node("nav", "", "player-account-grid player-account-destinations");
    cards.setAttribute("aria-label", "Персонаж и деревня");
    const dossier = accountCard("Досье", character.name, "dossier");
    cards.append(dossier);
    if (character.portrait_id) context.image(character.portrait_id).then((url) => {
      if (!url || !context.active()) return;
      const portrait = node("img", "", "player-account-portrait");
      portrait.src = url;
      portrait.alt = "";
      dossier.prepend(portrait);
    }).catch(() => {});
    if (character.village_name) {
      const village = accountCard("Моя деревня", character.village_name, "village");
      village.dataset.scene = villageScene(character.village_name);
      cards.append(village);
    }
    context.content.append(cards);
  }
  const statistics = node("section", "", "player-card player-account-panel player-statistics");
  statistics.append(node("h2", "Статистика"));
  context.content.append(statistics, details);
  await mountStatistics(context, statistics, Boolean(character));
}

function accountCard(label, name, route) {
  const card = routeLink("", route, "player-account-destination");
  const caption = node("span", "", "player-account-destination-caption");
  caption.append(node("span", label), node("strong", name));
  card.append(caption);
  return card;
}

async function mountStatistics(context, panel, canSubmit) {
  const selector = node("select");
  const scope = field("Персонаж", selector);
  scope.hidden = true;
  const status = node("p", "", "player-muted");
  status.setAttribute("role", "status");
  const retry = button("Обновить статистику", "player-button");
  retry.hidden = true;
  const results = node("div", "", "player-statistics-results");
  panel.append(scope, status, retry, results);
  let version = 0;

  async function load() {
    const requestVersion = ++version;
    const selected = selector.value;
    const active = () => context.active() && version === requestVersion;
    const query = new URLSearchParams();
    if (selected) query.set("character_id", selected);
    results.replaceChildren();
    retry.hidden = true;
    status.textContent = "Загружаем статистику…";
    try {
      const data = await context.json("/account/statistics?" + query);
      if (!active()) return;
      const all = node("option", "Все мои персонажи");
      all.value = "";
      selector.replaceChildren(all, ...data.characters.map((character) => {
        const label = characterStatuses[character.status];
        const option = node("option", label ? `${character.name} · ${label}` : character.name);
        option.value = character.character_id;
        return option;
      }));
      selector.value = selected;
      scope.hidden = !data.characters.length;
      status.textContent = data.characters.length ? "" : "Здесь появится статистика после одобрения досье персонажа.";
      if (data.characters.length) {
        const hasActive = data.characters.some((character) => (
          character.status === "active" && (!selected || character.character_id === selected)
        ));
        results.append(...statisticSections(data, canSubmit && hasActive).map((definition) => (
          statisticSection(context, definition, selected, active)
        )));
      }
    } catch (failure) {
      if (!active() || context.handleAuth(failure)) return;
      status.textContent = failure.message || "Не удалось загрузить статистику.";
      retry.hidden = false;
    }
  }

  selector.addEventListener("change", load);
  retry.addEventListener("click", load);
  await load();
}

function statisticSections(data, canSubmit) {
  const {posts, battles, missions} = data;
  const rankRows = Object.entries(missions).map(([rank, outcomes]) => [
    `Ранг ${rank}`, outcomeLine(outcomes, [["success", "успех"], ["failure", "провал"], ["mixed", "смешанный итог"], ["unknown", "без итога"]]),
  ]);
  return [
    {
      key: "posts", title: "Посты", headline: `${count(posts.approved)} одобрено`, canSubmit,
      overview: facts([["На проверке", count(posts.pending)], ["Отклонено", count(posts.rejected)], ["Отменено", count(posts.cancelled)]]),
      empty: "В истории пока нет постов.",
    },
    {
      key: "battles", title: "Бои", headline: `${count(total(battles))} завершено`,
      overview: facts([
        ["Победы", count(battles.win)], ["Поражения", count(battles.loss)], ["Ничьи", count(battles.draw)],
        ["Без указанного итога", battles.unknown ? count(battles.unknown) : ""],
      ]),
      empty: "В истории пока нет отдельных записей о боях.",
    },
    {
      key: "missions", title: "Миссии", headline: `${count(Object.values(missions).reduce((sum, row) => sum + total(row), 0))} завершено`,
      overview: rankRows.length ? facts(rankRows) : null,
      empty: "В истории пока нет отдельных записей о миссиях.",
    },
  ];
}

function outcomeLine(outcomes, labels) {
  return labels.filter(([key], index) => index < 2 || outcomes[key])
    .map(([key, label]) => `${label} ${count(outcomes[key])}`).join(" · ");
}

function statisticSection(context, definition, characterId, active) {
  const section = node("section", "", "player-statistics-category");
  const header = node("div", "", "player-statistics-category-heading");
  const caption = node("div", "", "player-statistics-caption");
  caption.append(node("h3", definition.title), node("strong", definition.headline));
  header.append(caption);
  if (definition.canSubmit) header.append(routeLink("Отправить посты", "post", "player-button"));
  section.append(header);
  if (definition.overview) section.append(definition.overview);

  const disclosure = node("details", "", "player-statistics-history");
  disclosure.append(node("summary", "История"));
  const history = node("ul", "", "player-statistics-history-list");
  const status = node("p", "", "player-muted");
  status.setAttribute("role", "status");
  const more = button("Показать ещё", "player-button");
  more.hidden = true;
  disclosure.append(history, status, more);
  section.append(disclosure);
  let offset = 0;
  let loading = false;
  let loaded = false;

  async function load() {
    if (loading || offset === null || !active()) return;
    loading = true;
    more.disabled = true;
    status.textContent = "Загружаем историю…";
    const query = new URLSearchParams({offset: String(offset)});
    if (characterId) query.set("character_id", characterId);
    try {
      const page = await context.json(`/account/statistics/${definition.key}?${query}`);
      if (!active()) return;
      history.append(...page.items.map((row) => historyRow(definition.key, row, !characterId)));
      offset = page.next_offset;
      more.hidden = offset === null;
      more.textContent = "Показать ещё";
      status.textContent = history.childElementCount ? "" : definition.empty;
    } catch (failure) {
      if (!active() || context.handleAuth(failure)) return;
      status.textContent = failure.message || "Не удалось загрузить историю.";
      more.hidden = false;
      more.textContent = "Повторить загрузку";
    } finally {
      loading = false;
      more.disabled = false;
    }
  }

  disclosure.addEventListener("toggle", () => {
    if (disclosure.open && !loaded) {
      loaded = true;
      load();
    }
  });
  more.addEventListener("click", load);
  return section;
}

function historyRow(kind, row, showCharacter) {
  const item = node("li");
  const isPost = kind === "posts";
  const title = isPost ? (postTypes[row.post_type] || "Игровой пост") : (row.title || "Без названия");
  item.append(externalLink(title, row.url) || node("strong", title));
  const result = kind === "battles" ? battleResults[row.result] : missionResults[row.result];
  const eventResult = row.status === "completed" || row.status === "failed" ? result : eventStatuses[row.status];
  const details = [
    showCharacter ? row.character_name : "", isPost ? postStatuses[row.status] : eventResult,
    row.purpose, row.rank ? `Ранг ${row.rank}` : "", row.reward_ryo ? `${count(row.reward_ryo)} рё` : "", dateLabel(row.date),
  ].filter(Boolean);
  item.append(node("span", details.join(" · "), "player-muted"));
  return item;
}

