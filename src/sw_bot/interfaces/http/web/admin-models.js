import {showCharacterModel} from "./character-model-view.js";
import {button, node} from "./player-ui.js";
import {apiRequest, startTelegram} from "./telegram.js";
import {mountFilePicker} from "./app-file-picker.js";

const api = "/app/admin/models/characters";
const byId = (id) => document.getElementById(id);
const selectedId = location.pathname.match(/^\/app\/admin\/characters\/([1-9]\d{0,18})\/model$/)?.[1];
const search = byId("models-search");
const list = byId("models-characters");
const owner = byId("model-owner");
const file = byId("model-file");
mountFilePicker(file);
const upload = byId("model-upload");
const save = byId("model-save");
const toggle = byId("toggle-model");
const preview = byId("preview-model");
const previewPanel = byId("admin-model-preview");
const startStatus = byId("models-start");
const listStatus = byId("models-list-status");
const status = byId("model-status");
const message = byId("model-message");
let character;
let target;
let model;
let roster = [];
let maxModelBytes;
let busy = false;
let destroyPreview;
let selectionRevision = 0;
let searchTimer;
let searchRequest;
let uploadAttempt;

function announce(output, text = "", error = false) {
  output.textContent = text;
  output.hidden = !text;
  output.dataset.error = String(error);
}

function closePreview() {
  destroyPreview?.();
  destroyPreview = null;
  previewPanel.hidden = true;
  preview.setAttribute("aria-expanded", "false");
  preview.textContent = "Предпросмотр";
}

function renderRoster() {
  list.replaceChildren();
  for (const item of roster) {
    const row = node("li");
    const select = button(item.name);
    if (item.village) select.append(node("small", item.village));
    if (item.id === target) select.setAttribute("aria-current", "true");
    select.disabled = busy;
    select.addEventListener("click", () => selectCharacter(item, true));
    row.append(select);
    list.append(row);
  }
}

function renderSettings() {
  owner.textContent = character?.name ?? "Выбери персонажа";
  byId("model-state").hidden = !model;
  upload.hidden = !character;
  if (!character) return;
  announce(status, model ? "" : "Модель ещё не загружена.");
  save.textContent = model ? "Заменить модель" : "Загрузить модель";
  if (!model) return;
  byId("model-name").textContent = model.file_name;
  byId("model-visibility").textContent = model.enabled ? "Видна игроку" : "Скрыта от игрока";
  toggle.textContent = model.enabled ? "Скрыть от игрока" : "Показать игроку";
}

function applySizeLimit(bytes) {
  maxModelBytes = bytes;
  byId("model-format").textContent = `GLB со встроенными текстурами, до ${maxModelBytes / 1024 ** 2} МиБ.`;
}

async function selectCharacter(item, moveFocus) {
  if (busy) return;
  const revision = ++selectionRevision;
  target = item.id;
  character = model = null;
  uploadAttempt = null;
  upload.reset();
  closePreview();
  renderSettings();
  owner.textContent = item.name;
  renderRoster();
  announce(message);
  announce(status, "Загружаем настройки…");
  try {
    const settings = await (await apiRequest(api + "/" + target)).json();
    if (revision !== selectionRevision) return;
    ({character, model} = settings);
    applySizeLimit(settings.max_model_bytes);
    renderSettings();
    if (moveFocus) owner.focus();
    if (selectedId) byId("models-back").textContent = character.name;
    else history.replaceState(null, "", "?character=" + encodeURIComponent(character.id));
  } catch (failure) {
    if (revision !== selectionRevision) return;
    announce(status);
    announce(message, failure.message, true);
  }
}

async function openSelectedCharacter() {
  document.body.classList.add("model-admin-single");
  byId("models-back").href = "/app/admin#characters/" + selectedId;
  byId("models-crumb").textContent = "3D-модель";
  document.querySelector(".model-admin-main h1").textContent = "3D-модель персонажа";
  announce(startStatus);
  byId("models-layout").hidden = false;
  await selectCharacter({id: selectedId, name: "Персонаж"}, false);
}

async function listCharacters(initial = false) {
  searchRequest?.abort();
  const controller = new AbortController();
  searchRequest = controller;
  const {signal} = controller;
  if (!initial) announce(listStatus, "Ищем персонажей…");
  try {
    const params = new URLSearchParams({q: search.value.trim()});
    const result = await (await apiRequest(api + "?" + params, {signal})).json();
    if (signal.aborted) return;
    roster = result.characters;
    applySizeLimit(result.max_model_bytes);
    renderRoster();
    announce(startStatus);
    byId("models-layout").hidden = false;
    announce(listStatus, roster.length ? "" : "Персонажи не найдены.");
    if (initial) {
      const id = new URLSearchParams(location.search).get("character");
      if (/^[1-9]\d{0,18}$/.test(id || "")) {
        await selectCharacter(roster.find((item) => item.id === id) ?? {id, name: "Персонаж"}, false);
      }
    }
  } catch (failure) {
    if (!signal.aborted) announce(initial ? startStatus : listStatus, failure.message, true);
  }
}

async function mutation(perform, success) {
  if (busy || !character) return;
  busy = true;
  for (const control of [search, file, save, toggle, preview]) control.disabled = true;
  renderRoster();
  announce(message, "Сохраняем…");
  try {
    const result = await perform();
    closePreview();
    model = result.model;
    uploadAttempt = null;
    upload.reset();
    renderSettings();
    announce(message, success);
  } catch (failure) {
    if (failure.status === 409) {
      uploadAttempt = null;
      try {
        model = (await (await apiRequest(api + "/" + character.id)).json()).model;
        closePreview();
        renderSettings();
      } catch {
        // Keep the original conflict message if the current state cannot be fetched.
      }
    }
    announce(message, failure.message, true);
    if (uploadAttempt && !failure.status) save.textContent = "Продолжить загрузку";
  } finally {
    busy = false;
    for (const control of [search, file, save, toggle, preview]) control.disabled = false;
    renderRoster();
  }
}

function retryable(failure) {
  return failure instanceof TypeError || failure.name === "AbortError" || failure.name === "SyntaxError"
    || failure.status === 408 || failure.status === 429 || failure.status >= 500;
}

async function uploadRequest(path, options) {
  for (let attempt = 0; attempt < 4; attempt++) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 65000);
    try {
      return await (await apiRequest(path, {...options, signal: controller.signal})).json();
    } catch (failure) {
      if (!retryable(failure)) throw failure;
      if (attempt === 3) {
        throw new Error("Связь прервалась. Нажми «Продолжить загрузку», чтобы передать оставшиеся части.");
      }
    } finally {
      clearTimeout(timer);
    }
    announce(message, "Связь прервалась. Повторяем запрос…");
    await new Promise((resolve) => setTimeout(resolve, 750 * 2 ** attempt));
  }
}

async function sendModel(selected) {
  const revision = model?.revision ?? 0;
  if (!uploadAttempt || uploadAttempt.revision !== revision) {
    uploadAttempt = {revision, id: crypto.randomUUID()};
  }
  const base = api + "/" + character.id + "/uploads";
  const {id} = uploadAttempt;
  let {next_part: index, part_bytes: partSize} = await uploadRequest(base, {
    method: "POST",
    body: JSON.stringify({upload_id: id, filename: selected.name, byte_size: selected.size, revision}),
  });
  while (index * partSize < selected.size) {
    announce(message, "Загружаем модель… " + Math.floor(index * partSize / selected.size * 100) + "%");
    const part = selected.slice(index * partSize, (index + 1) * partSize, "application/octet-stream");
    const result = await uploadRequest(base + "/" + id + "/parts/" + index, {method: "PUT", body: part});
    if (result.next_part !== index + 1) throw new Error("Загрузка изменилась. Нажми «Продолжить загрузку».");
    index = result.next_part;
  }
  announce(message, "Файл передан. Проверяем модель…");
  return uploadRequest(base + "/" + id + "/finish", {method: "POST"});
}

search.addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchRequest?.abort();
  searchTimer = setTimeout(() => listCharacters(), 260);
});

preview.addEventListener("click", () => {
  if (destroyPreview) {
    closePreview();
    return;
  }
  if (!model || !character) return;
  const path = api + "/" + character.id + "/content?revision=" + model.revision;
  previewPanel.hidden = false;
  preview.setAttribute("aria-expanded", "true");
  preview.textContent = "Закрыть предпросмотр";
  destroyPreview = showCharacterModel(previewPanel, {
    name: character.name,
    request: (signal) => apiRequest(path, {signal}),
  });
});

upload.addEventListener("submit", (event) => {
  event.preventDefault();
  const selected = file.files[0];
  if (!selected) return;
  if (!selected.name.toLowerCase().endsWith(".glb") || selected.size <= 0 || selected.size > maxModelBytes) {
    announce(message, `Выбери файл .glb до ${maxModelBytes / 1024 ** 2} МиБ.`, true);
    file.focus();
    return;
  }
  mutation(() => sendModel(selected), "Модель загружена.");
});

file.addEventListener("change", () => {
  uploadAttempt = null;
  save.textContent = model ? "Заменить модель" : "Загрузить модель";
});

toggle.addEventListener("click", () => {
  if (!model) return;
  const enabled = !model.enabled;
  mutation(async () => (await apiRequest(api + "/" + character.id, {
    method: "PATCH", body: JSON.stringify({enabled, revision: model.revision}),
  })).json(),
    enabled ? "Модель доступна игроку." : "Модель скрыта от игрока.");
});

if (startTelegram()) {
  if (selectedId) openSelectedCharacter();
  else listCharacters(true);
}
else announce(startStatus, "Открой панель управления из бота в Telegram.", true);
