import {apiRequest} from "./telegram.js";
import {confirmDraftDiscard} from "./app-confirmation.js";

const endpoint = "/app/admin/catalog/features";
const $ = (id) => document.getElementById(id);

function node(tag, copy, className) {
  const element = document.createElement(tag);
  if (copy) element.textContent = copy;
  if (className) element.className = className;
  return element;
}

function button(copy, action, className) {
  const control = node("button", copy, className);
  control.type = "button";
  control.addEventListener("click", action);
  return control;
}

function message(id, copy = "", error = false) {
  const element = $(id);
  element.textContent = copy;
  element.hidden = !copy;
  element.classList.toggle("catalog-error", error);
}

const json = async (path, options) => (await apiRequest(endpoint + path, options)).json();
const suffix = (row) => [row.village, row.username ? "@" + row.username : ""].filter(Boolean).join(" · ");

/** Manage the feature directory, its editor, and character assignments. */
export function featureCatalog({showDetail}) {
  const form = $("feature-form");
  const controls = {
    name: form.elements.namedItem("name"),
    feature_type: form.elements.namedItem("feature_type"),
    description: form.elements.namedItem("description"),
  };
  const list = $("feature-entries");
  const characterSearch = $("feature-character-search");
  const characterResults = $("feature-character-results");
  const members = new Map();
  let base = null;
  let initial = "";
  let active = false;
  let busy = false;
  let stale = false;
  let offset = 0;
  let pageSize = 12;
  let listVersion = 0;
  let searchVersion = 0;
  let listTimer;
  let searchTimer;

  function payload() {
    return {
      definition_id: base?.definition_id ?? null,
      revision: base?.revision ?? null,
      ...Object.fromEntries(Object.entries(controls).map(([field, input]) => [field, input.value.trim()])),
      character_ids: [...members.keys()].sort(),
    };
  }

  const isDirty = () => active && !form.hidden && JSON.stringify(payload()) !== initial;
  const canLeave = () => !busy && (!isDirty() || confirmDraftDiscard());

  function setControls() {
    const disabled = busy || stale;
    $("feature-save").disabled = disabled || !isDirty();
    $("feature-delete").disabled = disabled;
    $("feature-new").disabled = busy;
    $("feature-back").disabled = busy;
    $("feature-reload").hidden = !stale;
    $("feature-reload").disabled = busy;
    for (const control of Object.values(controls)) control.disabled = disabled;
    $("feature-members").inert = disabled;
    characterResults.inert = disabled;
    characterSearch.disabled = disabled;
    form.setAttribute("aria-busy", String(busy));
  }

  async function perform(action) {
    if (busy) return;
    busy = true;
    setControls();
    try {
      await action();
    } catch (failure) {
      if (!active) return;
      stale = failure.status === 409;
      message("feature-editor-status", failure.message, true);
    } finally {
      busy = false;
      if (active) setControls();
    }
  }

  function markSelected() {
    for (const entry of list.querySelectorAll("button")) {
      entry.setAttribute("aria-pressed", String(entry.dataset.id === base?.definition_id));
    }
  }

  function memberList() {
    const rows = [...members.values()].map((row) => {
      const line = node("li");
      const identity = node("span");
      identity.append(node("strong", row.name));
      if (suffix(row)) identity.append(node("small", suffix(row), "catalog-note"));
      const remove = button("Снять", () => {
        members.delete(row.character_id);
        memberList();
        setControls();
        ($("feature-members").querySelector("button") ?? characterSearch).focus();
      });
      remove.setAttribute("aria-label", "Снять назначение · " + row.name);
      line.append(identity, remove);
      return line;
    });
    $("feature-members").replaceChildren(...rows);
    $("feature-no-members").hidden = Boolean(rows.length);
  }

  function clearCharacterSearch() {
    clearTimeout(searchTimer);
    searchVersion += 1;
    characterSearch.value = "";
    characterResults.replaceChildren();
    message("feature-character-status");
  }

  function open(row, focus = true) {
    base = row?.definition_id ? row : null;
    stale = false;
    form.hidden = !row;
    $("feature-editor-empty").hidden = Boolean(row);
    $("feature-delete").hidden = !base;
    $("feature-title").textContent = row?.name || (row ? "Новая особенность" : "Выбери особенность");
    for (const [field, input] of Object.entries(controls)) input.value = row?.[field] ?? "";
    members.clear();
    for (const item of row?.characters ?? []) members.set(item.character_id, item);
    memberList();
    clearCharacterSearch();
    message("feature-editor-status");
    initial = JSON.stringify(payload());
    setControls();
    markSelected();
    showDetail(Boolean(row), false);
    if (focus) $(row ? "feature-title" : "feature-list-heading").focus();
  }

  async function show(id) {
    if (await canLeave()) perform(async () => open(await json("/" + id)));
  }

  function populateTypes(types) {
    if (controls.feature_type.options.length) return;
    const choices = () => Object.entries(types).map(([value, name]) => new Option(name, value));
    controls.feature_type.append(new Option("Выбери вид", ""), ...choices());
    $("feature-filter").append(new Option("Все виды", ""), ...choices());
  }

  async function loadList() {
    const version = ++listVersion;
    const params = new URLSearchParams({query: $("feature-search").value.trim(), offset: String(offset)});
    const type = $("feature-filter").value;
    if (type) params.set("feature_type", type);
    $("feature-list-retry").hidden = true;
    list.setAttribute("aria-busy", "true");
    $("feature-prev").disabled = $("feature-next").disabled = true;
    message("feature-list-status", "Загружаем особенности…");
    try {
      const data = await json("?" + params);
      if (!active || version !== listVersion) return;
      populateTypes(data.types);
      if (!data.entries.length && offset > 0) {
        offset = Math.max(0, offset - pageSize);
        await loadList();
        return;
      }
      list.replaceChildren(...data.entries.map((row) => {
        const entry = node("li");
        const control = button("", () => show(row.definition_id), "catalog-record");
        control.dataset.id = row.definition_id;
        control.append(node("strong", row.name, "catalog-record-name"));
        const usage = row.usage_count ? `Назначено: ${row.usage_count}` : "Без назначений";
        control.append(node("small", `${data.types[row.feature_type]} · ${usage}`, "catalog-record-meta"));
        entry.append(control);
        return entry;
      }));
      markSelected();
      pageSize = data.page_size;
      $("feature-prev").disabled = offset === 0;
      $("feature-next").disabled = !data.has_more;
      $("feature-pages").hidden = !offset && !data.has_more;
      $("feature-page").textContent = "Страница " + (1 + Math.floor(offset / pageSize));
      message("feature-list-status", data.entries.length ? "" : "Подходящих особенностей нет.");
    } catch (failure) {
      if (!active || version !== listVersion) return;
      list.replaceChildren();
      message("feature-list-status", failure.message, true);
      $("feature-list-retry").hidden = false;
    } finally {
      if (active && version === listVersion) list.setAttribute("aria-busy", "false");
    }
  }

  async function searchCharacters(query, version) {
    try {
      const data = await json("/characters?" + new URLSearchParams({query}));
      if (!active || version !== searchVersion) return;
      const found = data.characters.filter((row) => !members.has(row.character_id));
      characterResults.replaceChildren(...found.map((row) => {
        const control = button("", () => {
          members.set(row.character_id, row);
          memberList();
          clearCharacterSearch();
          setControls();
          characterSearch.focus();
        });
        control.append(node("strong", row.name));
        if (suffix(row)) control.append(node("small", suffix(row), "catalog-note"));
        return control;
      }));
      message("feature-character-status", found.length ? "" : "Нет подходящих персонажей для назначения.");
    } catch (failure) {
      if (active && version === searchVersion) message("feature-character-status", failure.message, true);
    }
  }

  $("feature-new").addEventListener("click", async () => {
    if (await canLeave()) open({});
  });
  $("feature-back").addEventListener("click", async () => {
    if (await canLeave()) open(null);
  });
  $("feature-reload").addEventListener("click", () => show(base.definition_id));
  $("feature-list-retry").addEventListener("click", loadList);
  for (const [name, step] of [["feature-prev", -1], ["feature-next", 1]]) {
    $(name).addEventListener("click", () => {
      offset = Math.max(0, offset + step * pageSize);
      loadList();
    });
  }
  $("feature-search").addEventListener("input", () => {
    clearTimeout(listTimer);
    listVersion += 1;
    offset = 0;
    listTimer = setTimeout(loadList, 200);
  });
  $("feature-filter").addEventListener("change", () => {
    clearTimeout(listTimer);
    offset = 0;
    loadList();
  });
  characterSearch.addEventListener("keydown", (event) => {
    if (event.key === "Enter") event.preventDefault();
  });
  characterSearch.addEventListener("input", () => {
    clearTimeout(searchTimer);
    const version = ++searchVersion;
    const query = characterSearch.value.trim();
    characterResults.replaceChildren();
    message("feature-character-status", query ? "Ищем персонажей…" : "");
    if (query) searchTimer = setTimeout(() => searchCharacters(query, version), 200);
  });
  form.addEventListener("input", setControls);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (stale || !isDirty()) return;
    perform(async () => {
      const data = await json("", {method: "POST", body: JSON.stringify(payload())});
      open(data, false);
      message("feature-editor-status", "Изменения сохранены.");
      await loadList();
    });
  });
  const deletion = $("feature-delete-dialog");
  $("feature-delete").addEventListener("click", async () => {
    if (!base || !await canLeave()) return;
    deletion.returnValue = "";
    $("feature-delete-message").textContent = `«${base.name}» исчезнет из справочника и из досье всех назначенных персонажей.`;
    deletion.showModal();
  });
  deletion.addEventListener("close", () => {
    if (deletion.returnValue !== "delete") return;
    perform(async () => {
      await apiRequest(`${endpoint}/${base.definition_id}?revision=${base.revision}`, {method: "DELETE"});
      open(null);
      await loadList();
      message("feature-list-status", "Особенность удалена.");
    });
  });

  return {
    isDirty,
    async activate() {
      active = true;
      open(null, false);
      await loadList();
    },
    deactivate() {
      clearTimeout(listTimer);
      clearCharacterSearch();
      listVersion += 1;
      active = false;
    },
    get busy() { return busy; },
  };
}
