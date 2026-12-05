import {button, display, empty, externalLink, field, formatNumber, node, routeLink} from "./player-ui.js";
import {mountSectionEditor} from "./player-section-editor.js";
import {discardDossierDraft, dossierDraftCount, dossierExport, mountDossierReview, mountRawDossier} from "./player-dossier-work.js";

const sectionOrder = ["overview", "stats", "features", "combat", "social", "equipment", "statistics"];
const coverLabels = {village: "Деревня", rank: "Ранг", clan: "Клан", age: "Возраст"};
const editableSections = new Set(sectionOrder);
const profileLinks = ["Анкета", "Происхождение"];
const walletAttempts = new Map();
const fallbackTheme = {
  paper: "#1b1d26", ink: "#f4f1f5", accent: "#ed8a93", frame: "line", typeface: "serif", spacing: "normal",
};

function hex(value, fallback) {
  return /^#[0-9a-f]{6}$/i.test(value || "") ? value : fallback;
}

function channelValues(color) {
  return [1, 3, 5].map((index) => Number.parseInt(color.slice(index, index + 2), 16));
}

function luminance(color) {
  const channels = channelValues(color).map((byte) => {
    const channel = byte / 255;
    return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
  });
  return channels[0] * 0.2126 + channels[1] * 0.7152 + channels[2] * 0.0722;
}

function contrast(first, second) {
  const values = [luminance(first), luminance(second)];
  return (Math.max(...values) + 0.05) / (Math.min(...values) + 0.05);
}

function mix(first, second, amount) {
  const rgb = channelValues(second);
  return "#" + channelValues(first).map((value, index) =>
    Math.round(value * (1 - amount) + rgb[index] * amount).toString(16).padStart(2, "0"),
  ).join("");
}

function readable(ink, paper) {
  if (contrast(ink, paper) >= 4.5) return ink;
  const target = contrast("#000000", paper) >= contrast("#ffffff", paper) ? "#000000" : "#ffffff";
  for (let step = 1; step < 20; step += 1) {
    const current = mix(ink, target, step / 20);
    if (contrast(current, paper) >= 4.5) return current;
  }
  return target;
}

function setTheme(view, appearance) {
  const theme = appearance || fallbackTheme;
  const paper = hex(theme.paper, fallbackTheme.paper);
  const ink = readable(hex(theme.ink, fallbackTheme.ink), paper);
  const accent = hex(theme.accent, fallbackTheme.accent);
  const accentText = readable(accent, paper);
  const muted = readable(mix(ink, paper, 0.24), paper);
  const tint = mix(paper, ink, 0.05);
  view.style.setProperty("--dossier-paper", paper);
  view.style.setProperty("--dossier-ink", ink);
  view.style.setProperty("--dossier-accent", accent);
  view.style.setProperty("--dossier-accent-text", accentText);
  view.style.setProperty("--dossier-muted", muted);
  view.style.setProperty("--dossier-group", [ink, muted, accentText].every((color) => contrast(color, tint) >= 4.5)
    ? tint : paper);
  view.dataset.frame = ["off", "line", "double"].includes(theme.frame) ? theme.frame : fallbackTheme.frame;
  view.dataset.font = ["editorial", "serif", "bold", "compact"].includes(theme.typeface)
    ? theme.typeface : fallbackTheme.typeface;
  view.dataset.spacing = ["compact", "normal", "wide"].includes(theme.spacing) ? theme.spacing : fallbackTheme.spacing;
}

function imageLoader(context) {
  const cache = new Map();
  return (id) => {
    if (!/^[1-9]\d{0,18}$/.test(id || "")) return Promise.resolve(null);
    if (!cache.has(id)) {
      cache.set(id, context.image(id).catch((failure) => {
        if (failure.status === 401 || failure.status === 403) context.handleAuth(failure);
        return null;
      }));
    }
    return cache.get(id);
  };
}

function addImage(parent, spec, loadImage) {
  if (!spec.id) return Promise.resolve(false);
  const image = node("img", "", spec.classes);
  image.alt = spec.alt || "";
  image.decoding = "async";
  image.hidden = true;
  if (spec.crop) image.style.objectPosition = spec.crop;
  parent.append(image);
  return loadImage(spec.id).then((url) => {
    if (url) {
      image.src = url;
      image.hidden = false;
      return true;
    }
    image.remove();
    return false;
  });
}

function appendArt(cover, character, appearance, loadImage) {
  const portrait = appearance ? appearance.portrait : character.portrait_id;
  const background = appearance?.background;
  const emblem = appearance?.emblem;
  if (!portrait && !background && !emblem) return;
  const art = node("div", "", "dossier-view-art");
  if (!portrait && !background) art.classList.add("dossier-view-emblem-only");
  const crop = [appearance?.crop_x, appearance?.crop_y].map((value) =>
    Number.isInteger(value) && value >= 0 && value <= 100 ? value + "%" : "50%",
  ).join(" ");
  cover.append(art);
  const photos = [
    {id: background, classes: "dossier-view-background"},
    {id: portrait, classes: "dossier-view-portrait", alt: character.name, crop},
    {id: emblem, classes: "dossier-view-emblem", alt: "Эмблема персонажа"},
  ];
  Promise.all(photos.map((spec) => addImage(art, spec, loadImage))).then((loaded) => {
    if (!loaded.some(Boolean)) art.remove();
    else if (!loaded[0] && !loaded[1]) art.classList.add("dossier-view-emblem-only");
  });
}

function coverFacts(character, appearance) {
  const facts = node("dl", "", "dossier-view-facts");
  for (const field of appearance?.cover_fields ?? Object.keys(coverLabels)) {
    const raw = character.profile[field];
    const value = raw && typeof raw === "object" ? raw.name : raw;
    if (!Object.hasOwn(coverLabels, field) || value === null || value === undefined || value === "") continue;
    const row = node("div");
    const detail = node("dd", display(value));
    if (character.presentation_mode && field === "clan") {
      detail.replaceChildren(spoiler(node("span", display(value)), true));
    }
    row.append(node("dt", coverLabels[field]), detail);
    facts.append(row);
  }
  return facts;
}

function coverScreen(character, loadImage) {
  const appearance = character.appearance;
  const cover = node("header", "", "dossier-view-cover dossier-view-paper");
  const main = node("div", "", "dossier-view-cover-main");
  appendArt(main, character, appearance, loadImage);
  const info = node("div", "", "dossier-view-cover-info");
  const title = appearance?.title || character.name;
  info.append(node("h2", title));
  if (title !== character.name) info.append(node("p", character.name, "dossier-view-name"));
  if (appearance?.subtitle) info.append(node("p", appearance.subtitle, "dossier-view-subtitle"));
  if (appearance?.quote) info.append(node("blockquote", "«" + appearance.quote + "»", "dossier-view-quote"));
  main.append(info);
  cover.append(main);
  const facts = coverFacts(character, appearance);
  if (facts.childElementCount) cover.append(facts);
  return cover;
}

function spoiler(content, inline = false) {
  const mask = node(inline ? "span" : "div", "", "dossier-spoiler");
  const reveal = button("Раскрыть скрытые данные", "dossier-spoiler-reveal");
  content.classList.add("dossier-spoiler-content");
  content.inert = true;
  mask.append(content, reveal);
  reveal.addEventListener("click", () => {
    const hadFocus = document.activeElement === reveal;
    content.inert = false;
    mask.replaceWith(content);
    if (hadFocus) {
      if (!content.matches("summary, a[href], button, [tabindex]")) content.tabIndex = -1;
      content.focus({preventScroll: true});
    }
  });
  return mask;
}

function renderGroup(group, {title = true, skip = [], presenting = false} = {}) {
  const result = node("div", "", "dossier-view-group");
  if (title && group.title) result.append(node("h4", group.title));
  const entries = (group.entries || []).filter((entry) => !skip.includes(entry.label));
  if (entries.length) {
    const data = node("dl", "", "dossier-view-entries");
    for (const entry of entries) {
      const row = node("div");
      const label = node("dt", entry.label);
      const value = node("dd");
      const text = entry.label === "Вместимость" ? formatLoad(entry.value) : display(entry.value, entry.numeric);
      const link = externalLink(text, entry.href);
      if (link) value.append(link);
      else if (presenting && entry.label === "Клан") value.append(spoiler(node("span", text), true));
      else value.textContent = text;
      row.append(label, value);
      data.append(row);
    }
    result.append(data);
  }
  if (group.text) result.append(node("p", group.text, "dossier-view-prose"));
  return result;
}

function formatLoad(value) {
  return value.replace(/([+-]?\d+\.\d+)(?=\/|[ ;)]|$)/g, (amount) => formatNumber(amount));
}

const statCategories = [
  ["talent", "Таланты"],
  ["skill", "Навыки"],
  ["chakra_control", "Контроль чакры"],
];
const equipmentCategories = [
  ["wallet", "Кошелёк"],
  ["equipped", "Надето"],
  ["carried", "С собой"],
  ["storage", "Хранилище"],
  ["other", "Без указанного места"],
];

function renderStat(group, presenting = false) {
  const card = node("div", "", "dossier-stat");
  const summary = node("div", "", "dossier-stat-heading");
  summary.append(node("h5", group.title));
  const total = node("strong", display(group.summary, true));
  summary.append(presenting ? spoiler(total, true) : total);
  card.append(summary);
  const details = renderGroup(group, {title: false, skip: ["Итого"]});
  if (details.childElementCount) card.append(presenting ? spoiler(details) : details);
  return card;
}

function renderEquipment(group) {
  const card = node("details", "", "dossier-item");
  const row = node("summary");
  const info = node("span");
  info.append(node("strong", group.title));
  if (group.modifiers?.length) {
    info.append(node("small", "Модификация · " + group.modifiers.join(" · "), "dossier-item-modification"));
  }
  const nested = group.children || [];
  if (nested.length) {
    const description = nested[0].title + (nested[0].summary ? " × " + formatNumber(nested[0].summary) : "");
    const label = group.per_item ? "В каждом" : "Вложено";
    info.append(node("small", label + " · " + description + (nested.length > 1 ? " и ещё " + (nested.length - 1) : "")));
  }
  row.append(info);
  if (group.summary) row.append(node("span", "× " + formatNumber(group.summary), "dossier-item-count"));
  card.append(row);
  const details = renderGroup(group, {title: false});
  if (details.childElementCount) card.append(details);
  if (nested.length) {
    const contents = node("div", "", "dossier-item-list dossier-item-contents");
    contents.append(...nested.map(renderEquipment));
    card.append(contents);
  }
  return card;
}

function renderWallet(groups, context, presenting = false) {
  const entries = groups.flatMap((group) => group.entries || []);
  const balances = node("dl", "", "dossier-wallet-balances");
  const amounts = entries.map(({label, value}) => {
    const card = node("div");
    const amount = node("span", display(value, true));
    const valueCell = node("dd");
    valueCell.append(presenting ? spoiler(amount, true) : amount);
    card.append(node("dt", label), valueCell);
    balances.append(card);
    return amount;
  });
  const wallet = node("div", "", "dossier-wallet");
  wallet.append(balances);
  if (!context?.characterId || amounts.length !== 2) return wallet;

  const transfer = node("form", "", "dossier-inline dossier-wallet-form");
  const input = node("input");
  input.inputMode = "numeric";
  input.autocomplete = "off";
  input.required = true;
  input.pattern = "[0-9]+";
  input.maxLength = 19;
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") event.preventDefault();
  });
  const deposit = button("Убрать в хранилище");
  const withdraw = button("Забрать из хранилища");
  deposit.type = withdraw.type = "submit";
  const actions = node("div", "", "player-form-actions");
  actions.append(deposit, withdraw);
  const status = node("p", "", "player-notice");
  status.setAttribute("role", "status");
  const error = node("p", "", "dossier-inline-error");
  error.setAttribute("role", "alert");
  transfer.append(field("Сумма, рё", input), actions, status, error);
  wallet.append(transfer);
  let busy = false;
  input.addEventListener("input", () => {
    input.setCustomValidity("");
    error.textContent = "";
    status.textContent = "";
  });
  transfer.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (busy || !event.submitter) return;
    const amount = input.value.replace(/^0+(?=\d)/, "");
    if (!/^[1-9]\d*$/.test(amount)) {
      input.setCustomValidity("Введи целую сумму больше нуля.");
      input.reportValidity();
      return;
    }
    const direction = event.submitter === withdraw ? "withdraw" : "deposit";
    const signature = context.characterId + ":" + direction + ":" + amount;
    if (!walletAttempts.has(signature)) walletAttempts.set(signature, crypto.randomUUID());
    const body = JSON.stringify({
      character_id: context.characterId, amount_ryo: amount, direction, submission_key: walletAttempts.get(signature),
    });
    const controls = [input, deposit, withdraw];
    busy = true;
    transfer.setAttribute("aria-busy", "true");
    controls.forEach((control) => { control.disabled = true; });
    status.textContent = "Переводим рё…";
    error.textContent = "";
    try {
      const {carried, storage} = await context.json("/wallet/transfer", {method: "POST", body});
      walletAttempts.delete(signature);
      if (!context.active()) return;
      amounts[0].textContent = display(carried, true);
      amounts[1].textContent = display(storage, true);
      input.value = "";
      status.textContent = direction === "deposit" ? "Рё в хранилище." : "Рё теперь при себе.";
    } catch (failure) {
      if (failure.status >= 400 && failure.status < 500) walletAttempts.delete(signature);
      if (!context.active() || context.handleAuth(failure)) return;
      status.textContent = "";
      error.textContent = !failure.status || failure.status >= 500
        ? "Не удалось получить подтверждение. Повтори перевод той же суммы."
        : failure.message;
    } finally {
      busy = false;
      transfer.removeAttribute("aria-busy");
      controls.forEach((control) => { control.disabled = false; });
    }
  });
  return wallet;
}

function categorized(section, container, context, presenting) {
  const stats = section.key === "stats";
  const categories = stats ? statCategories : equipmentCategories;
  const valid = new Set(categories.map(([key]) => key));
  const load = section.groups?.find((group) => group.category === "carried_load");
  for (const [category, label] of categories) {
    const items = (section.groups || []).filter((group) =>
      group !== load && (valid.has(group.category) ? group.category : stats ? "talent" : "other") === category);
    if (!items.length && (category !== "carried" || !load)) continue;
    const block = node("section", "", "dossier-category");
    block.dataset.category = category;
    const title = node("h4", label);
    if (category === "carried" && load) {
      const amount = node("span", formatLoad(load.summary), "dossier-carried-load");
      title.append(presenting ? spoiler(amount, true) : amount);
    }
    block.append(title);
    const grid = category === "wallet" ? renderWallet(items, context, presenting)
      : node("div", "", stats ? "dossier-stat-grid" : "dossier-item-list");
    if (category !== "wallet") {
      grid.append(...items.map((item) => {
        if (stats) return renderStat(item, presenting);
        const equipment = renderEquipment(item);
        return presenting ? spoiler(equipment) : equipment;
      }));
    }
    block.append(grid);
    container.append(block);
  }
}

function renderStatistics(groups, container, presenting) {
  for (const [category, title] of [
    ["battles", "Бои"], ["missions", "Миссии"], ["teams", "Команды"], ["reputation", "Репутация"],
  ]) {
    const entries = groups.filter((group) => group.category === category);
    const block = node("section", "", "dossier-history-block");
    block.append(node("h4", title));
    if (category === "missions" && entries.length) {
      const table = node("table", "", "dossier-mission-summary");
      table.setAttribute("aria-label", "Итоги миссий по рангам");
      const header = table.createTHead().insertRow();
      for (const label of ["Ранг", "Выполнено", "Провалено"]) {
        const cell = node("th", label);
        cell.scope = "col";
        header.append(cell);
      }
      const body = table.createTBody();
      for (const mission of entries) {
        const row = body.insertRow();
        const rank = node("th", mission.title);
        rank.scope = "row";
        row.append(rank, ...mission.entries.map(({value}) => node("td", value)));
      }
      block.append(table);
    } else if (category === "teams" && entries.length) {
      const teams = node("ul", "", "dossier-team-list");
      for (const team of entries) {
        const row = node("li");
        const heading = node("div", "", "dossier-team-heading");
        heading.append(node("strong", team.title));
        if (team.role) heading.append(node("span", team.role));
        row.append(heading);
        if (team.members.length) {
          const names = node("ul", "", "dossier-teammates");
          for (const member of team.members) {
            const name = node("li", member.name);
            if (member.role) name.append(node("span", member.role));
            names.append(name);
          }
          row.append(names);
        } else row.append(node("p", "Нет активных напарников.", "dossier-view-empty"));
        teams.append(row);
      }
      block.append(teams);
    } else if (entries.length) {
      const list = node("dl", "", category === "battles" ? "dossier-battle-totals" : "dossier-reputation-list");
      for (const {label, value} of entries.flatMap((group) => group.entries)) {
        const row = node("div");
        row.append(node("dt", label), node("dd", value));
        list.append(row);
      }
      block.append(list);
    } else {
      const messages = {battles: "Бои ещё не записаны.", missions: "Итоги миссий ещё не записаны.",
        teams: "Нет активных команд.", reputation: "Репутация ещё не записана."};
      block.append(node("p", messages[category], "dossier-view-empty"));
    }
    if (presenting && entries.length) {
      const body = node("div");
      body.append(...[...block.children].slice(1));
      block.append(spoiler(body));
    }
    container.append(block);
  }
}

function sectionGroups(section, context, presenting = false) {
  const groups = node("div", "", "dossier-view-groups");
  groups.dataset.section = section.key;
  if (["stats", "equipment"].includes(section.key)) categorized(section, groups, context, presenting);
  else if (section.key === "statistics") renderStatistics(section.groups || [], groups, presenting);
  else {
    const development = section.groups?.filter((group) => group.category === "development") || [];
    const stageGroup = development.find((group) => group.key === "genomes" || group.title === "Геномы")
      || development.find((group) => group.key === "elements" || group.title === "Стихии");
    for (const group of section.groups || []) {
      if (["combat", "social"].includes(section.key)) {
        const classification = ["Тип", "Подтип"];
        const grouped = renderGroup(group, {title: false, skip: classification});
        const heading = node("header", "", "dossier-technique-heading");
        heading.append(node("h4", group.title));
        const tags = classification.map(
          (label) => group.entries?.find((entry) => entry.label === label)?.value,
        ).filter(Boolean);
        if (tags.length) heading.append(node("span", tags.join(" · "), "dossier-technique-subtype"));
        grouped.prepend(heading);
        groups.append(presenting ? spoiler(grouped) : grouped);
        continue;
      }
      if (section.key === "overview" && group.category === "profile") {
        const facts = renderGroup(group, {skip: profileLinks, presenting});
        if (facts.querySelector("dl")) groups.append(facts);
        const links = group.entries.filter((entry) => profileLinks.includes(entry.label));
        if (links.length) groups.append(renderGroup({title: "Анкета и происхождение", entries: links}));
        continue;
      }
      const rendered = renderGroup(group);
      if (context && section.key === "overview" && group === stageGroup) {
        const heading = rendered.querySelector("h4");
        heading.tabIndex = -1;
        const edit = node("div", "", "dossier-view-block-title");
        edit.dataset.editorSection = "genomes";
        const stage = {key: "genomes", title: group.title};
        const region = mountEditor(edit, stage, context, "Изменить стадию", () => {});
        heading.replaceWith(edit);
        edit.prepend(heading);
        rendered.append(region);
      }
      if (rendered.childElementCount) {
        if (presenting && section.key === "overview" && group.category === "development") {
          const value = rendered.querySelector(".dossier-view-prose");
          if (value) {
            const body = node("div");
            value.replaceWith(spoiler(body));
            body.append(value);
          }
          groups.append(rendered);
        } else groups.append(presenting ? spoiler(rendered) : rendered);
      }
    }
  }
  if (!groups.childElementCount) groups.append(node("p", "Сведений пока нет.", "dossier-view-empty"));
  return groups;
}

export function renderReadOnlySection(container, {name, section}, portrait) {
  const view = node("section", "", "player-dossier-view dossier-admin-view");
  setTheme(view, {...fallbackTheme, typeface: "editorial"});
  if (section.key === "overview") {
    const identity = node("header", "", "admin-character-identity");
    const profile = section.groups.find((group) => group.category === "profile");
    const title = node("div", "", "admin-character-name");
    title.append(node("h2", name));
    const clan = profile?.entries.find((entry) => entry.label === "Клан");
    if (clan) title.append(node("p", "Клан · " + clan.value));
    if (portrait) identity.append(portrait);
    identity.append(title);
    if (profile) {
      const facts = node("div", "", "admin-character-facts");
      const rows = [
        ["Деревня", "Ранг"],
        ["Возраст", "Рост, см", "Вес, кг"],
        profileLinks,
      ];
      for (const labels of rows) {
        const entries = labels.map((label) => profile.entries.find((entry) => entry.label === label)).filter(Boolean);
        const links = labels === profileLinks;
        if (entries.length) facts.append(renderGroup(
          {...profile, entries, title: "Анкета и происхождение"}, {title: links},
        ));
      }
      identity.append(facts);
    }
    view.append(identity);
    const development = section.groups.filter((group) => group.category === "development");
    if (development.length) {
      const facts = node("div", "", "admin-character-development");
      facts.append(...development.map((group) => {
        const card = renderGroup(group);
        if (group.key) card.dataset.development = group.key;
        return card;
      }));
      view.append(facts);
    }
    const narrative = section.groups.filter((group) => !group.category);
    if (narrative.length) view.append(sectionGroups({...section, groups: narrative}));
  } else view.append(node("h2", name), sectionGroups(section));
  container.replaceChildren(view);
}

function defaultBlocks(sections) {
  const keys = [...new Set([...sectionOrder, ...sections.keys()])];
  return keys.filter((section) => sections.has(section)).map((section) => ({kind: "section", section, visible: true}));
}

function mountEditor(header, section, context, editLabel, toggleValues) {
  const edit = button(editLabel, "player-button");
  const region = node("div");
  region.id = "dossier-editor-" + section.key;
  region.hidden = true;
  edit.classList.add("dossier-view-edit");
  const label = section.key === "genomes" ? editLabel : "Редактировать раздел «" + section.title + "»";
  edit.setAttribute("aria-label", label);
  edit.setAttribute("aria-controls", region.id);
  edit.setAttribute("aria-expanded", "false");
  header.append(edit);
  let generation = 0;

  async function open() {
    const revision = ++generation;
    const active = () => context.active() && revision === generation && !region.hidden;
    region.hidden = false;
    toggleValues(true);
    edit.textContent = "Закрыть редактор";
    edit.setAttribute("aria-label", "Закрыть редактор раздела «" + section.title + "»");
    edit.setAttribute("aria-expanded", "true");
    const loading = node("p", "Загружаем поля…", "dossier-view-empty");
    loading.setAttribute("role", "status");
    region.replaceChildren(loading);
    try {
      if (section.key === "overview") {
        await context.openProfile(region, active);
      } else {
        await mountSectionEditor({...context, active}, region, section.key);
      }
      loading.remove();
    } catch (failure) {
      if (!active() || context.handleAuth(failure)) return;
      const error = node("p", failure.message, "dossier-inline-error");
      error.setAttribute("role", "alert");
      const retry = button("Повторить", "player-button");
      retry.addEventListener("click", open);
      region.replaceChildren(error, retry);
    }
  }

  edit.addEventListener("click", () => {
    if (region.hidden) {
      open();
    } else {
      generation += 1;
      edit.textContent = editLabel;
      edit.setAttribute("aria-label", label);
      edit.setAttribute("aria-expanded", "false");
      toggleValues(false);
      region.hidden = true;
      region.replaceChildren();
    }
  });
  if ((context.section || context.route?.section) === section.key) open();
  return region;
}

function appendSection(panel, heading, section, context, presenting) {
  const values = sectionGroups(section, context, presenting);
  if (!context || !editableSections.has(section.key)) {
    panel.append(heading, values);
    return;
  }
  const header = node("div", "", "dossier-view-block-title");
  header.dataset.editorSection = section.key;
  header.append(heading);
  const contents = section.key === "equipment"
    ? [...values.children].filter((child) => child.dataset.category !== "wallet") : [values];
  const region = mountEditor(header, section, context, "Редактировать", (open) => {
    for (const child of contents) child.hidden = open;
    if (section.key === "equipment") values.hidden = open && contents.length === values.childElementCount;
  });
  panel.append(header, values, region);
  if (section.key === "equipment") {
    const puppets = node("a", "Марионетки", "player-control");
    puppets.href = "#puppets";
    header.append(puppets);
  }
}

function renderBlock(block, sections, loadImage, index, context, presenting) {
  const section = block.kind === "section" ? sections.get(block.section) : null;
  if (block.kind === "section" && !section) return null;
  const title = block.title || section?.title || (block.kind === "image" ? "Иллюстрация" : "Заметка");
  const panel = node("section", "", "dossier-view-block");
  const heading = node("h3", title);
  heading.id = "dossier-block-" + (index + 1);
  heading.tabIndex = -1;
  panel.setAttribute("aria-labelledby", heading.id);
  if (section) appendSection(panel, heading, section, context, presenting);
  else panel.append(heading);
  if (block.kind === "image") {
    const figure = node("figure", "", "dossier-view-figure");
    panel.append(figure);
    addImage(figure, {id: block.image, classes: "dossier-view-illustration", alt: block.title || ""}, loadImage)
      .then((available) => {
        if (!available) figure.append(node("p", "Изображение недоступно.", "dossier-view-empty"));
      });
  }
  if (!section && block.body) {
    const text = node("p", block.body, "dossier-view-prose");
    panel.append(presenting ? spoiler(text) : text);
  }
  const contents = node("a", "К оглавлению ↑", "dossier-contents-link");
  contents.href = "#dossier-contents-toggle";
  contents.addEventListener("click", (event) => {
    const toggle = panel.closest(".player-dossier-view")?.querySelector(".dossier-index-toggle");
    if (!toggle) return;
    event.preventDefault();
    if (toggle.getAttribute("aria-expanded") !== "true") toggle.click();
    toggle.focus({preventScroll: true});
    toggle.scrollIntoView({block: "start"});
  });
  panel.append(contents);
  return {panel, heading};
}

function blockNavigation(blocks, close) {
  const nav = node("nav", "", "dossier-view-nav");
  nav.setAttribute("aria-label", "Разделы досье");
  const list = node("ul");
  for (const {heading, panel} of blocks) {
    const link = node("a", heading.textContent);
    link.href = "#" + heading.id;
    link.addEventListener("click", (event) => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      const extra = panel.closest("details");
      if (extra) extra.open = true;
      close();
      heading.focus({preventScroll: true});
      heading.scrollIntoView({block: "start"});
    });
    const item = node("li");
    item.append(link);
    list.append(item);
  }
  nav.append(list);
  return nav;
}

function otherSections(blocks, selected) {
  const options = node("details", "", "dossier-view-extra");
  options.append(node("summary", "Остальные разделы досье"));
  const body = node("div", "", "dossier-view-extra-body");
  body.append(...blocks.map(({panel}) => panel));
  options.open = blocks.some(({panel}) => [...panel.querySelectorAll("[data-editor-section]")].some(
    (heading) => heading.dataset.editorSection === selected,
  ));
  options.append(body);
  return options;
}

function dossierIndex(blocks, cover, context) {
  const rail = node("aside", "", "dossier-view-index");
  const toggle = button("Оглавление", "dossier-index-toggle");
  toggle.id = "dossier-contents-toggle";
  const up = button("", "dossier-index-up");
  up.setAttribute("aria-label", "К началу досье");
  up.title = "К началу досье";
  const title = cover.querySelector("h2");
  title.tabIndex = -1;
  const nav = blockNavigation(blocks, () => setOpen(false));
  nav.id = "dossier-contents";
  toggle.setAttribute("aria-controls", nav.id);
  function setOpen(open) {
    rail.dataset.open = String(open);
    toggle.setAttribute("aria-expanded", String(open));
  }
  setOpen(false);
  toggle.addEventListener("click", () => setOpen(rail.dataset.open !== "true"));
  rail.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || rail.dataset.open !== "true") return;
    setOpen(false);
    toggle.focus();
  });
  up.addEventListener("click", () => {
    setOpen(false);
    title.focus({preventScroll: true});
    cover.scrollIntoView({block: "start"});
  });
  rail.append(node("h3", "Оглавление", "dossier-index-title"), toggle, nav, up);
  const observer = new IntersectionObserver(([entry]) => {
    rail.dataset.belowCover = String(!entry.isIntersecting && entry.boundingClientRect.bottom < 0);
  });
  observer.observe(cover);
  context.onCleanup(() => observer.disconnect());
  return rail;
}

export async function mountDossier(context) {
  const character = await context.dossier();
  if (!context.active()) return;
  if (!character) {
    empty(context.content, "Активного персонажа пока нет. Статус регистрации можно посмотреть в заявках.");
    context.actions.append(routeLink("Мои заявки", "requests", "player-button"));
    return;
  }
  const presenting = Boolean(character.presentation_mode);
  const presentation = button(presenting ? "Отключить спойлеры" : "Скрыть игровые данные", "player-button");
  presentation.addEventListener("click", async () => {
    presentation.disabled = true;
    try {
      await context.json("/dossier/presentation", {
        method: "POST", body: JSON.stringify({enabled: !presenting}),
      });
      if (context.active()) context.navigate("dossier");
    } catch (failure) {
      presentation.disabled = false;
      if (context.active() && !context.handleAuth(failure)) empty(context.content, failure.message);
    }
  });
  context.actions.append(presentation);
  if (presenting) {
    context.content.append(node("p", "Нажми на скрытое поле, чтобы раскрыть его.", "player-notice"));
  }

  const appearanceLink = node("a", "Оформление досье", "player-button");
  appearanceLink.href = "/app/dossier?character=" + encodeURIComponent(character.id) + "&from=player";
  const mode = context.route?.dossierMode;
  if (mode) context.actions.append(routeLink("К досье", "dossier", "player-button"));
  else context.actions.append(routeLink("Подать заявку", "new-request", "player-button"), appearanceLink);
  if (mode !== "raw") context.actions.append(routeLink("Редактор текста", "dossier/raw", "player-button"));
  context.actions.append(dossierExport(context));
  if (mode === "raw") {
    mountRawDossier(context, character);
    return;
  }
  if (mode === "review") {
    mountDossierReview(context, character);
    return;
  }
  const draftBar = node("div", "", "dossier-draft-bar");
  const draftCount = node("span");
  draftCount.setAttribute("role", "status");
  const draftActions = node("div", "", "player-form-actions");
  draftActions.append(
    routeLink("Собрать заявку", "dossier/review", "player-button player-primary"),
    discardDossierDraft(context, character.id),
  );
  draftBar.append(draftCount, draftActions);
  const updateDraftCount = () => {
    const count = dossierDraftCount(character.id);
    draftCount.textContent = "Разделов с правками — " + count;
    draftBar.hidden = count === 0;
  };
  updateDraftCount();
  context.content.append(draftBar);
  const view = node("article", "", "player-dossier-view");
  setTheme(view, character.appearance);
  const loadImage = imageLoader(context);
  const column = node("div", "", "dossier-view-column");
  const cover = coverScreen(character, loadImage);
  column.append(cover);

  const sections = new Map((character.sections || []).map((section) => [section.key, section]));
  const editContext = {
    ...context, characterId: character.id, onDossierDraft: updateDraftCount,
    openProfile: (region, active) => context.openProfile(region, active, character, updateDraftCount),
  };
  const visible = (character.appearance?.blocks ?? defaultBlocks(sections)).filter(
    (block) => block.visible,
  );
  const blocks = visible.map(
    (block, index) => renderBlock(block, sections, loadImage, index, editContext, presenting),
  ).filter(Boolean);
  if (blocks.length) {
    const pages = node("div", "", "dossier-view-pages dossier-view-paper");
    pages.append(...blocks.map(({panel}) => panel));
    column.append(pages);
  }
  const shown = new Set(visible.filter(({kind}) => kind === "section").map(({section}) => section));
  const other = [...sections.values()].filter(({key}) => !shown.has(key)).map(
    ({key}, index) => renderBlock(
      {kind: "section", section: key}, sections, loadImage, visible.length + index, editContext, presenting,
    ),
  );
  if (other.length) column.append(otherSections(other, context.route?.section));
  if (blocks.length || other.length) {
    view.classList.add("dossier-view-with-index");
    view.append(dossierIndex([...blocks, ...other], cover, context));
  }
  view.append(column);
  context.content.append(view);
  const selected = [...view.querySelectorAll("[data-editor-section]")].find(
    (entry) => entry.dataset.editorSection === context.route?.section,
  );
  if (selected) {
    selected.scrollIntoView({block: "start"});
    selected.querySelector("h3, h4").focus({preventScroll: true});
  }
}
