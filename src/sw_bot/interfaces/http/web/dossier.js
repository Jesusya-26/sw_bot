/** Edit and preview the saved design variants for one character's dossier. */
import {apiRequest, startTelegram} from "./telegram.js";
import {confirmAction} from "./app-confirmation.js";
import {guardDraftNavigation} from "./draft-navigation.js";

const byId = (id) => document.getElementById(id);
const character = new URLSearchParams(location.search).get("character") || "";
const path = "/app/dossier/characters/" + encodeURIComponent(character);
const presets = {
  brand: "Shinobi Way", standard: "Полевое досье", scroll: "Свиток", shadow: "Тёмный архив", flame: "Красная печать",
};
const coverFields = {village: "Деревня", rank: "Ранг", clan: "Клан", age: "Возраст"};
const photos = new Map();
let state;
let selected = 0;
let panel = "cover";
let view = "cover";
let dirty = false;
let publishedDefault = false;
let changes = 0;
let saving = false;
let exporting = false;
let publishedDesign = null;
const design = () => state.designs[selected];

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function button(label, handler, title, disabled = false) {
  const node = element("button", label);
  node.type = "button";
  node.disabled = disabled;
  if (title) {
    node.title = title;
    node.setAttribute("aria-label", title);
  }
  node.addEventListener("click", handler);
  return node;
}

function field(label, input) {
  const wrapper = element("label", undefined, "field");
  wrapper.append(element("span", label), input);
  return wrapper;
}

function controlsOf(key, label, options) {
  return field(label, picker(design()[key], Object.entries(options), (value) => {
    design()[key] = value;
    edited();
  }));
}

function picker(value, options, update) {
  const input = document.createElement("select");
  for (const [id, label] of options) input.add(new Option(label, id));
  input.value = value ?? "";
  input.addEventListener("change", () => update(input.value));
  return input;
}

function valueInput(value, update, {type = "text", maxLength = 80} = {}) {
  const input = document.createElement(type === "textarea" ? "textarea" : "input");
  if (type !== "textarea") input.type = type;
  if (type === "range") {
    input.min = "0";
    input.max = "100";
  } else if (type === "text" || type === "textarea") {
    input.maxLength = maxLength;
  }
  input.value = value;
  input.addEventListener("input", () => update(type === "range" ? Number(input.value) : input.value));
  return input;
}

function designInput(key, label, options) {
  return field(label, valueInput(design()[key], (value) => {
    design()[key] = value;
    edited();
  }, options));
}

function status(text = "", isError = false) {
  const node = byId("status");
  node.textContent = text;
  node.dataset.error = String(isError);
}

function setDirty(value) {
  dirty = value;
  byId("save").disabled = !dirty || saving;
  renderPublicationStatus();
}

function edited() {
  changes += 1;
  setDirty(true);
  status("Чтобы применить правки, нажми «Сохранить».");
  renderPreview();
}

function imagePicker(value, update) {
  const options = [["", "Без изображения"], ...state.gallery.map((item) => [item.id, item.name])];
  if (value && !state.gallery.some((item) => item.id === value)) options.push([value, "Изображение удалено"]);
  return picker(value, options, (id) => update(id || null));
}

function imageControl(key, label) {
  return field(label, imagePicker(design()[key], (value) => {
    design()[key] = value;
    edited();
  }));
}

function renderCoverControls(target) {
  target.append(
    designInput("name", "Название варианта", {maxLength: 64}),
    designInput("title", "Заголовок"),
    designInput("subtitle", "Подзаголовок"),
    designInput("quote", "Цитата", {type: "textarea", maxLength: 240}),
    imageControl("portrait", "Портрет"),
    imageControl("background", "Фон за портретом"),
    imageControl("emblem", "Эмблема"),
  );
  const crop = element("div", undefined, "row-two");
  crop.append(
    designInput("crop_x", "Кадр по горизонтали", {type: "range"}),
    designInput("crop_y", "Кадр по вертикали", {type: "range"}),
  );
  const facts = element("fieldset", undefined, "fact-options");
  facts.append(element("legend", "Сведения на обложке"));
  for (const [key, name] of Object.entries(coverFields)) {
    const check = document.createElement("input");
    check.type = "checkbox";
    check.checked = design().cover_fields.includes(key);
    check.addEventListener("change", () => {
      design().cover_fields = check.checked
        ? [...design().cover_fields, key]
        : design().cover_fields.filter((value) => value !== key);
      edited();
    });
    const label = element("label");
    label.append(check, name);
    facts.append(label);
  }
  target.append(crop, facts);
}

function renderStyleControls(target) {
  const preset = picker(design().preset, Object.entries(presets), (value) => {
    Object.assign(design(), state.presets[value], {preset: value});
    edited();
    renderSettings();
  });
  const palette = element("div", undefined, "palette");
  palette.append(
    designInput("paper", "Фон", {type: "color"}),
    designInput("ink", "Текст", {type: "color"}),
    designInput("accent", "Акцент", {type: "color"}),
  );
  target.append(
    field("Основа оформления", preset),
    palette,
    controlsOf("typeface", "Типографика", {
      editorial: "Без засечек", serif: "С засечками", bold: "Крупная", compact: "Компактная",
    }),
    controlsOf("frame", "Рамка", {off: "Без рамки", line: "Одинарная", double: "Двойная"}),
    controlsOf("spacing", "Интервалы", {compact: "Плотные", normal: "Обычные", wide: "Широкие"}),
  );
}

function blockLabel(block) {
  if (block.kind === "section") return state.sections[block.section].title;
  return block.kind === "image" ? "Иллюстрация" : "Текст";
}

function moveBlock(from, to) {
  const blocks = design().blocks;
  if (to < 0 || to >= blocks.length || from === to) return;
  blocks.splice(to, 0, ...blocks.splice(from, 1));
  edited();
  renderSettings();
}

function blockControls(block, index) {
  const box = element("div", undefined, "block");
  const top = element("div", undefined, "block-top");
  const label = element("label");
  const check = document.createElement("input");
  check.type = "checkbox";
  check.checked = block.visible;
  check.addEventListener("change", () => {
    block.visible = check.checked;
    edited();
  });
  label.append(check, blockLabel(block));
  top.append(
    label,
    button("↑", () => moveBlock(index, index - 1), "Переместить выше", index === 0),
    button("↓", () => moveBlock(index, index + 1), "Переместить ниже", index === design().blocks.length - 1),
  );
  if (block.kind !== "section") {
    top.append(button("×", () => {
      design().blocks.splice(index, 1);
      edited();
      renderSettings();
    }, "Удалить блок"));
  }
  box.append(top, field("Свой заголовок", valueInput(block.title, (value) => {
    block.title = value;
    edited();
  })));
  if (block.kind === "image") {
    box.append(field("Фото из галереи", imagePicker(block.image, (value) => {
      block.image = value;
      edited();
    })));
  }
  if (block.kind !== "section") {
    box.append(field(block.kind === "image" ? "Подпись" : "Текст", valueInput(block.body, (value) => {
      block.body = value;
      edited();
    }, {type: "textarea", maxLength: 2400})));
  }
  return box;
}

function renderBlockControls(target) {
  function add(kind) {
    design().blocks.push({kind, section: null, title: "", body: "", image: null, visible: true});
    edited();
    renderSettings();
  }
  const tools = element("div", undefined, "row-two");
  const full = design().blocks.length >= 22;
  tools.append(button("+ Текст", () => add("text"), undefined, full), button("+ Фото", () => add("image"), undefined, full));
  target.append(tools, ...design().blocks.map(blockControls));
}

function renderSettings() {
  const container = byId("settings");
  container.replaceChildren();
  const views = {cover: renderCoverControls, style: renderStyleControls, blocks: renderBlockControls};
  views[panel](container);
  for (const tab of document.querySelectorAll("[data-panel]")) {
    tab.setAttribute("aria-pressed", String(tab.dataset.panel === panel));
  }
}

function selectedPhoto(ref, className) {
  if (!state.gallery.some((item) => item.id === ref)) return null;
  const photo = element("img", undefined, className);
  photo.alt = "";
  if (!photos.has(ref)) {
    photos.set(ref, apiRequest(path + "/images/" + ref)
      .then((response) => response.blob())
      .then((blob) => URL.createObjectURL(blob))
      .catch(() => {
        photos.delete(ref);
        return null;
      }));
  }
  photos.get(ref).then((url) => {
    if (url) photo.src = url;
    else photo.remove();
  });
  return photo;
}

function addText(target, tag, text, className) {
  if (text) target.append(element(tag, text, className));
}

function renderCover(paper, current) {
  const art = element("div", undefined, "art");
  const background = selectedPhoto(current.background, "background");
  const portrait = selectedPhoto(current.portrait, background ? "portrait has-background" : "portrait");
  const emblem = selectedPhoto(current.emblem, "emblem");
  if (portrait) portrait.style.objectPosition = `${current.crop_x}% ${current.crop_y}%`;
  for (const image of [background, portrait, emblem]) if (image) art.append(image);
  paper.append(art, element("p", "SHINOBI WAY / ДОСЬЕ", "folio"), element("h2", current.title || state.name));
  if (current.title !== state.name && current.title) addText(paper, "p", state.name);
  addText(paper, "p", current.subtitle, "folio");
  if (current.quote) addText(paper, "blockquote", `«${current.quote}»`, "quote");
  const facts = element("div", undefined, "facts");
  for (const key of current.cover_fields) addText(facts, "span", state.facts[key]);
  paper.append(facts);
}

function renderContents(paper, current) {
  paper.append(element("p", state.name, "folio"));
  const blocks = current.blocks.filter((block) => block.visible);
  if (!blocks.length) paper.append(element("p", "Включи раздел или добавь свой блок."));
  for (const block of blocks) {
    addText(paper, "h3", block.title || blockLabel(block));
    if (block.kind === "image") {
      const photo = selectedPhoto(block.image, "illustration");
      if (photo) paper.append(photo);
      else addText(paper, "p", "Изображение недоступно");
    }
    if (block.kind === "section") {
      for (const line of state.sections[block.section].lines) addText(paper, "p", line);
    } else {
      addText(paper, "p", block.body);
    }
  }
}

function renderPreview() {
  const paper = byId("paper");
  const current = design();
  paper.style.setProperty("--paper", current.paper);
  paper.style.setProperty("--ink", current.ink);
  paper.style.setProperty("--accent", current.accent);
  paper.style.setProperty("--leading", {compact: "1.32", normal: "1.5", wide: "1.75"}[current.spacing]);
  paper.dataset.frame = current.frame;
  paper.dataset.font = current.typeface;
  paper.replaceChildren();
  if (view === "cover") renderCover(paper, current);
  else renderContents(paper, current);
}

function renderVariants() {
  const chooser = byId("variant");
  chooser.replaceChildren(...state.designs.map((item, index) => {
    const label = item.name.trim() || "Без названия";
    const suffix = !publishedDefault && item === publishedDesign ? " · в кабинете"
      : !state.use_default && index === 0 ? " · после сохранения" : "";
    return new Option(label + suffix, index);
  }));
  chooser.value = String(selected);
  byId("new-design").disabled = state.designs.length >= 8;
  byId("remove-design").disabled = state.designs.length <= 1;
  renderPublicationStatus();
}

function renderPublicationStatus() {
  byId("publish-design").disabled = saving || selected === 0 && !state.use_default;
  byId("standard-design").disabled = saving || state.use_default;
  const current = design();
  const label = current === publishedDesign
    ? "Сохранённая версия показывается в кабинете."
    : selected === 0 ? "Этот вариант появится в кабинете после сохранения." : "В кабинете показывается один вариант.";
  byId("cabinet-design-status").textContent = state.use_default
    ? publishedDefault
      ? "В кабинете используется стандартное оформление. Варианты сохранены."
      : "После сохранения в кабинете будет стандартное оформление. Варианты сохранятся."
    : publishedDefault && selected === 0 ? "После сохранения выбранный вариант появится в кабинете." : label;
}

function selectedDesign(index) {
  selected = index;
  renderVariants();
  renderSettings();
  renderPreview();
}

async function save() {
  if (saving || !dirty) return;
  saving = true;
  setDirty(dirty);
  const savedThrough = changes;
  const chosenForCabinet = state.designs[0];
  const useDefault = state.use_default;
  status("Сохраняем…");
  try {
    const response = await apiRequest(path, {
      method: "PUT", body: JSON.stringify({revision: state.revision, designs: state.designs, use_default: useDefault}),
    });
    state.revision = (await response.json()).revision;
    publishedDesign = chosenForCabinet;
    publishedDefault = useDefault;
    setDirty(changes !== savedThrough);
    renderVariants();
    status(dirty ? "Есть новые правки. Сохрани их перед выходом." : "Оформление сохранено.");
  } catch (error) {
    status(error.message, true);
  } finally {
    saving = false;
    setDirty(dirty);
  }
}

async function exportPdf() {
  if (exporting) return;
  exporting = true;
  byId("send-pdf").disabled = true;
  status("Готовим PDF…");
  try {
    await apiRequest(path + "/pdf?send_to_chat=true", {method: "POST", body: JSON.stringify(design())});
    status("PDF отправлен в личный чат с ботом.");
  } catch (error) {
    status(error.message, true);
  } finally {
    exporting = false;
    byId("send-pdf").disabled = false;
  }
}

async function start() {
  const authenticated = startTelegram();
  if (authenticated && new URLSearchParams(location.search).get("from") === "player") {
    byId("player-back").hidden = false;
  }
  if (!authenticated || !/^[1-9][0-9]{0,18}$/.test(character)) {
    byId("start").textContent = "Открой «Оформление» в карточке персонажа в боте.";
    return;
  }
  try {
    state = await (await apiRequest(path)).json();
  } catch (error) {
    byId("start").textContent = error.message;
    return;
  }
  publishedDesign = state.has_saved_design ? state.designs[0] : null;
  publishedDefault = state.use_default ?? false;
  state.use_default = publishedDefault;
  byId("character-name").textContent = state.name;
  byId("start").hidden = true;
  byId("editor").hidden = false;
  document.querySelectorAll("[data-panel]").forEach((tab) => tab.addEventListener("click", () => {
    panel = tab.dataset.panel;
    renderSettings();
  }));
  byId("preview-toggle").addEventListener("click", (event) => {
    const expanded = event.currentTarget.getAttribute("aria-expanded") === "true";
    event.currentTarget.setAttribute("aria-expanded", String(!expanded));
    event.currentTarget.setAttribute("aria-label", expanded ? "Развернуть предпросмотр" : "Свернуть предпросмотр");
    byId("preview").dataset.collapsed = String(expanded);
  });
  document.querySelectorAll("[data-view]").forEach((tab) => tab.addEventListener("click", () => {
    view = tab.dataset.view;
    document.querySelectorAll("[data-view]").forEach((candidate) => {
      candidate.setAttribute("aria-pressed", String(candidate === tab));
    });
    byId("preview-canvas").scrollTop = 0;
    renderPreview();
  }));
  byId("variant").addEventListener("change", (event) => selectedDesign(Number(event.target.value)));
  byId("publish-design").addEventListener("click", () => {
    if (saving || selected === 0 && !state.use_default) return;
    state.use_default = false;
    const [chosen] = state.designs.splice(selected, 1);
    state.designs.unshift(chosen);
    selectedDesign(0);
    edited();
  });
  byId("standard-design").addEventListener("click", () => {
    state.use_default = true;
    renderVariants();
    edited();
  });
  byId("new-design").addEventListener("click", () => {
    const variant = JSON.parse(JSON.stringify(design()));
    variant.name = variant.name.slice(0, 55) + " · копия";
    state.designs.push(variant);
    selectedDesign(state.designs.length - 1);
    edited();
  });
  byId("remove-design").addEventListener("click", async () => {
    const description = selected === 0 && !state.use_default
      ? "После сохранения этот вариант исчезнет, а в кабинете будет показан следующий."
      : "Вариант исчезнет из списка после сохранения изменений.";
    if (!await confirmAction({title: "Удалить вариант оформления?", description, confirmLabel: "Удалить вариант"})) return;
    state.designs.splice(selected, 1);
    selectedDesign(Math.max(0, selected - 1));
    edited();
  });
  byId("save").addEventListener("click", save);
  byId("send-pdf").addEventListener("click", exportPdf);
  selectedDesign(0);
  setDirty(false);
}

guardDraftNavigation(() => dirty, "Изменения оформления ещё не сохранены. При переходе они будут потеряны.");
start();
