const sections = ["overview", "equipment", "combat", "social", "stats", "statistics", "features", "genomes"];
const kinds = ["item", "combat", "social", "clan", "element", "features"];
const click = (selector, wait) => ({click: selector, wait});
const confirmation = ".app-confirmation[open]";
const confirm = click(confirmation + " [value=confirm]");
const cancel = click(confirmation + " [value=cancel]", "body:not(:has(" + confirmation + "))");
const fileInput = ".app-file-picker-action input[type=file]";
const fileName = ".app-file-picker-name";
const clickText = (selector, text, wait) => ({
  run: `[...document.querySelectorAll(${JSON.stringify(selector)})].find(
    node => node.checkVisibility() && node.textContent.includes(${JSON.stringify(text)})).click()`, wait,
});
const expand = {run: "document.querySelectorAll('main details').forEach(node => { node.open = true; })"};
const input = (selector, expression) => ({run: `{
  const control = document.querySelector(${JSON.stringify(selector)});
  control.value = ${expression};
  control.dispatchEvent(new Event("input", {bubbles: true}));
}`});
const changeAgeInRawDossier = input(".dossier-raw-text", 'control.value.replace("Возраст: 21", "Возраст: 22")');
const checkRaw = click(".dossier-proposal .player-primary", ".dossier-proposal-change");
const draftTwoSections = [
  input("#dossier-editor-stats input", '"61"'),
  click('[aria-controls="dossier-editor-overview"]', '#dossier-editor-overview input[name="age"]'),
  input('#dossier-editor-overview input[name="age"]', '"22"'),
];
const openCombined = [
  ...draftTwoSections,
  click(".dossier-draft-bar a", ".dossier-draft-sections li:nth-child(2)"),
  click(".dossier-proposal .player-primary", ".dossier-proposal-group:nth-child(2)"),
];
const submitDossier = click(".dossier-proposal .player-primary:nth-child(2)", ".player-request-details");
const player = (name, route, ready, steps, role) => ({name: "player-" + name, path: "/app/player#" + route, ready, steps, role});
const admin = (name, route, ready, steps, role = "admin") => ({
  name: "admin-" + name, path: "/app/admin#" + route, ready, steps, role,
});
const tool = (name, path, ready, steps, role = "admin") => ({name, path, ready, steps, role});
const zoomAtlas = (canvas) => ({run: `(async () => {
  const viewport = document.querySelector("#map-viewport");
  for (let step = 0; step < 7; step++) {
    viewport.dispatchEvent(new KeyboardEvent("keydown", {key: "+"}));
    await new Promise(requestAnimationFrame);
  }
  const canvas = document.querySelector(${JSON.stringify(canvas)});
  if (!canvas.checkVisibility() || canvas.width < canvas.clientWidth)
    throw new Error("The zoomed map renderer has an undersized drawing buffer");
})()`});
const villageManagement = (section, ready = "", steps = [], suffix = "", role = "admin") => admin(
  "village-manage-" + [section, suffix].filter(Boolean).join("-"),
  "villages/1/manage/" + [section, suffix].filter(Boolean).join("/"),
  '.vmanage[data-section="' + (section || "overview") + '"]' + (ready ? " " + ready : ""), steps, role,
);

export function scenarios({mission, active_mission: activeMission, request}) {
  const catalogTab = (kind) => click(`[data-kind="${kind}"]`, `[data-kind="${kind}"][aria-pressed=true]`);
  const villageTab = (index) => click(`.village-tabs button:nth-child(${index + 1})`,
    ".village-directory:not(:has([aria-busy=true]))");
  return [
    player("decimals-profile", "dossier/overview", '#dossier-editor-overview input[name="weight_kg"]', [
      {run: `const weight = document.querySelector('input[name="weight_kg"]').value;
        if (weight !== "55,2") throw new Error("Unformatted profile weight: " + weight);`},
      input('#dossier-editor-overview input[name="age"]', '"22"'),
      {wait: "#dossier-editor-overview .player-diff article"},
      {run: `const changes = [...document.querySelectorAll("#dossier-editor-overview .player-diff article h3")];
        if (changes.length !== 1 || changes[0].textContent !== "Возраст")
          throw new Error("Unedited profile precision appeared in the patch");`},
    ]),
    player("decimals-stats", "dossier/stats", "#dossier-editor-stats input", [
      {run: `const bonus = document.querySelectorAll("#dossier-editor-stats input")[1].value;
        if (bonus !== "3,2") throw new Error("Unformatted stat bonus: " + bonus);`},
      input("#dossier-editor-stats input", '"61"'),
      {wait: "#dossier-editor-stats .player-diff article"},
      {run: `const changes = [...document.querySelectorAll("#dossier-editor-stats .player-diff article h4")];
        if (changes.length !== 1 || !changes[0].textContent.endsWith("Базовое значение"))
          throw new Error("Unedited stat precision appeared in the patch");`},
    ]),
    player("decimals-catalog", "catalog", ".player-reference-list button", [
      clickText(".player-reference-list button", "Аэродинамический кунай", ".player-reference-entry dd"),
      {run: `const values = [...document.querySelectorAll(".player-reference-entry dd")].map(node => node.textContent);
        if (!values.includes("1,2") || !values.includes("170"))
          throw new Error("Unformatted reference values: " + values.join(" | "));`},
    ]),
    player("decimals-dossier-card", "dossier", ".dossier-view-entries dd", [
      {run: `const values = [...document.querySelectorAll(".dossier-view-entries dd")].map(node => node.textContent);
        if (!values.includes("55,2") || values.includes("55.246")) throw new Error("Unformatted dossier weight");`},
    ]),
    player("decimals-equipment-removal", "dossier/equipment", "#dossier-editor-equipment .dossier-item-editor", [
      clickText("#dossier-editor-equipment .dossier-item-editor summary", "Нить с малым остатком", ".dossier-quantity-adjust button"),
      {run: `const quantity = document.querySelector(".dossier-quantity-adjust");
        if (quantity.querySelector("input").value !== "0" || quantity.querySelector("button").textContent !== "Убрать")
          throw new Error("A rounded quantity was treated as a removal");`},
      click('.dossier-quantity-adjust button[aria-label="Убрать: Нить с малым остатком"]'),
      {run: `new Promise((resolve, reject) => {
        const timeout = setTimeout(() => reject(new Error("No removal preview")), 4000);
        const editor = document.querySelector("#dossier-editor-equipment");
        const observer = new MutationObserver(() => {
          const error = editor.querySelector(".dossier-inline-error").textContent;
          const result = editor.querySelector(".player-diff");
          if (!error && !result) return;
          clearTimeout(timeout);
          observer.disconnect();
          if (result?.textContent.includes("Списан")) resolve();
          else reject(new Error(error || "The preview did not remove the item"));
        });
        observer.observe(editor, {childList: true, subtree: true});
      });`},
    ]),
    admin("decimals-request", "requests/" + request, ".request-review-values", [
      {run: `const values = document.querySelector(".request-review-values").textContent;
        if (!values.includes("61,2") || values.includes("61.246")) throw new Error("Unformatted request value: " + values);`},
    ]),
    tool("catalog-decimals-admin-edit", "/app/admin/catalog", "#entries button", [
      clickText("#entries button", "Аэродинамический кунай", '[data-field-path="fields.weight"] input'),
      {run: `const weight = document.querySelector('[data-field-path="fields.weight"] input');
        if (weight.value !== "1,2") throw new Error("Unformatted admin catalog weight: " + weight.value);`},
      input('[data-field-path="fields.weight"] input', '"1.2"'),
      {run: `if (!document.querySelector("#preview-entry").disabled) throw new Error("Changing the decimal separator marked a new weight");`},
      input('[data-field-path="fields.name"] input', '"Кунай разведчика"'),
      click("#preview-entry", "#review .catalog-diff > div"),
      {run: `const changes = [...document.querySelectorAll("#review .catalog-diff dt")];
        if (changes.length !== 1 || changes[0].textContent !== "Название")
          throw new Error("Unedited admin catalog precision appeared in the patch");`},
    ]),
    player("account", "account", "#player-content > *"),
    player("account-statistics", "account", ".player-statistics-category", [
      input(".player-statistics select", 'control.options[1].value'),
      {run: 'document.querySelector(".player-statistics select").dispatchEvent(new Event("change", {bubbles: true}));', wait: ".player-statistics-category"},
      click(".player-statistics-history summary", ".player-statistics-history[open] [role=status]"),
    ]),
    player("account-empty", "account", "#player-content > *", [], "empty"),
    player("access-denied", "account", "#player-error", [], "unsubscribed"),
    player("login-required", "account", "#player-error", [], "visitor"),
    player("dossier", "dossier", ".player-dossier-view"),
    player("dossier-spoilers", "dossier", ".player-dossier-view", [
      clickText("#player-actions button", "Скрыть игровые данные", ".dossier-spoiler-reveal"),
      {capture: "hidden"},
      {run: 'document.querySelector(\'[data-editor-section="stats"]\').scrollIntoView();'},
      {capture: "stats-hidden"},
      {run: `{
        const masks = [...document.querySelectorAll('[data-section="stats"] .dossier-spoiler-reveal')];
        if (masks.length < 2) throw Error("Expected independent spoilers");
        const first = masks[0].previousElementSibling;
        const second = masks[1].previousElementSibling;
        if (getComputedStyle(masks[0]).backgroundImage === "none") throw Error("Missing spoiler effect");
        if (!document.querySelector(".dossier-export")) throw Error("Export must remain available");
        if (!first.inert || getComputedStyle(first).visibility !== "hidden") throw Error("Unmasked value");
        masks[0].focus();
        masks[0].click();
        if (first.inert || getComputedStyle(first).visibility !== "visible" || !masks[1].isConnected || !second.inert) {
          throw Error("Revealing one spoiler must leave its neighbors hidden");
        }
      }`},
      {capture: "stats-revealed"},
      clickText("#player-actions button", "Отключить спойлеры", ".player-dossier-view:not(:has(.dossier-spoiler))"),
    ]),
    player("dossier-puppets", "dossier/equipment", 'a[href="#puppets"]', [
      click('a[href="#puppets"]', 'input[name="name"]'),
      input('input[name="name"]', JSON.stringify("Запасная марионетка")),
      click('#player-content button[type="submit"]', '.dossier-puppet h2'),
      {run: `if (![...document.querySelectorAll('#player-content section h2')]
        .some(heading => heading.textContent === "Запасная марионетка"))
        throw new Error("Personal puppet was not shown after saving");`},
    ]),
    player("dossier-export", "dossier", ".player-dossier-view", [
      {run: 'window.exportTop = document.querySelector(".player-dossier-view").offsetTop;'},
      click(".dossier-export > button", ".dossier-export-formats button"),
      {run: `if (window.exportTop !== document.querySelector(".player-dossier-view").offsetTop)
        throw new Error("Export displaced the dossier");`},
      click(".dossier-export-formats button:last-child", ".dossier-export-menu[data-sent=txt]"),
    ]),
    player("dossier-raw-section", "dossier/raw", ".dossier-raw-text:not(:disabled)", [{
      run: `const section = document.querySelector(".dossier-raw-toolbar select");
        section.value = "stats";
        section.dispatchEvent(new Event("change", {bubbles: true}));`,
      wait: ".dossier-raw-text:not(:disabled)",
    }]),
    player("dossier-raw-preview", "dossier/raw", ".dossier-raw-text:not(:disabled)", [
      changeAgeInRawDossier, checkRaw,
    ]),
    player("dossier-raw-submit", "dossier/raw", ".dossier-raw-text:not(:disabled)", [
      changeAgeInRawDossier, checkRaw, submitDossier,
    ]),
    player("dossier-raw-clear", "dossier/raw", ".dossier-raw-text:not(:disabled)", [
      changeAgeInRawDossier,
      click(".dossier-raw-toolbar button:last-child", confirmation),
      {key: "Escape", wait: "body:not(:has(.app-confirmation))"},
      {run: `if (!document.querySelector(".dossier-raw-text").value.includes("Возраст: 22"))
        throw new Error("Escape discarded the edits");`},
      click(".dossier-raw-toolbar button:last-child", confirmation),
      click(confirmation + " [value=confirm]", ".dossier-proposal .player-primary:disabled"),
      {run: `if (!document.querySelector(".dossier-raw-text").value.includes("Возраст: 21")
        || !document.querySelector(".dossier-proposal .player-primary").disabled) throw new Error("RAW edits remained");`},
    ]),
    player("dossier-raw-clear-dialog", "dossier/raw", ".dossier-raw-text:not(:disabled)", [
      changeAgeInRawDossier, click(".dossier-raw-toolbar button:last-child", confirmation),
      {run: `const dialog = document.querySelector("${confirmation}");
        for (const attr of ["aria-labelledby", "aria-describedby"]) {
          if (!document.getElementById(dialog.getAttribute(attr))?.textContent.trim())
            throw new Error("Missing confirmation copy for " + attr);
        }
        if (document.activeElement?.value !== "cancel") throw new Error("Cancel should receive initial focus");`},
    ]),
    player("dossier-combined-preview", "dossier/stats", "#dossier-editor-stats input", openCombined),
    player("dossier-combined-submit", "dossier/stats", "#dossier-editor-stats input", [...openCombined, submitDossier]),
    player("dossier-combined-clear", "dossier/stats", "#dossier-editor-stats input", [
      ...draftTwoSections,
      {run: `if (location.hash !== "#dossier/stats") throw new Error("Edits navigated away");`},
      click(".dossier-draft-bar .dossier-discard button", confirmation), cancel,
      click(".dossier-draft-bar .dossier-discard button", confirmation), confirm,
      {wait: ".dossier-draft-bar[hidden] + .player-dossier-view"},
    ]),
    ...sections.map((section) => player("edit-" + section, "dossier/" + section, `#dossier-editor-${section} form`,
      section === "equipment" || section === "stats" ? [expand] : [])),
    player("village", "village", ".village-directory .village-table"),
    player("village-wiki", "village/buildings/player", ".village-building-link", [
      click('.village-building-link[href$="/71"]', ".village-wiki-body p"),
      {wait: ".village-wiki-picture:not([hidden])"},
      click(".village-wiki-thumbnail:nth-child(2)", '.village-wiki-gallery[data-active="2"] .village-wiki-picture:not([hidden])'),
      {run: `if (getComputedStyle(document.querySelector('.village-wiki-picture img')).objectFit !== 'contain')
        throw new Error('Selected photo is being cropped');`},
      click(".village-wiki-picture", ".village-wiki-dialog[open] img"),
      {run: `document.querySelector('.village-wiki-dialog').dispatchEvent(new KeyboardEvent('keydown', {key: 'ArrowRight'}));`,
        wait: '.village-wiki-gallery[data-active="1"] .village-wiki-dialog[open] img:not([hidden])'},
      clickText(".village-wiki-dialog button", "Закрыть"),
      {run: `if (!location.hash.endsWith('/71') || document.querySelectorAll('.village-wiki-thumbnail').length !== 2
        || document.querySelector('.village-wiki-dialog').open) throw new Error('Expected a building page with both photos');`},
    ]),
    player("village-wiki-switch", "village/buildings/admin/72", ".village-wiki-body", [
      click(".village-view-switch a:first-child", ".player-empty"),
      {run: `if (document.querySelector('.village-wiki')) throw new Error('Private building rendered in player preview');`},
    ], "village-admin"),
    ...["shinobi", "buildings", "documents"].map((section, index) => player("village-" + section,
      "village", ".village-directory", [villageTab(index)])),
    ...["shinobi", "buildings", "documents", "teams", "organizations", "missions", "treasury", "awareness"]
      .map((section, index) => player("village-admin-" + section, "village", ".village-directory",
        [villageTab(index)], "village-admin")),
    ...["item", "combat", "social", "clan", "element"].map((kind, index) => player("catalog-" + kind, "catalog",
      `.player-reference-nav button:nth-child(${index + 1})`, [
        click(`.player-reference-nav button:nth-child(${index + 1})`),
        click(".player-reference-list button", ".player-reference-entry"),
      ])),
    player("requests", "requests", ".player-request-row"),
    player("request-detail", "requests/" + request, "#player-content > .player-card .player-badge"),
    player("new-request", "new-request", "#player-content a"),
    player("post", "post", "#player-content form"),
    player("post-batch", "post", "#player-content form", [
      input('#player-content textarea[name="urls"]', '`https://example.test/armory-${innerWidth}/one\\nhttps://example.test/armory-${innerWidth}/two`'),
      input('#player-content select[name="purpose"]', '"equipment"'),
      click("#player-content button[type=submit]", '#player-content a[href^="#requests/"]'),
      click('#player-content a[href^="#requests/"]', ".player-request-details .player-links li:nth-child(2) a"),
    ]),
    player("gallery", "gallery", ".player-gallery", [{wait: ".player-upload " + fileInput}]),
    player("gallery-no-model", "gallery", ".player-gallery-model", [], "village-admin"),
    player("model", "model", "model-viewer"),
    admin("overview", "overview", "#admin-overview", [{
      run: `if (!document.querySelector("#admin-file-form ${fileInput}[required]"))
        throw new Error("Missing required workspace file picker");`,
    }]),
    admin("denied", "overview", "#admin-error-panel", [], "player"),
    admin("requests", "requests", ".request-table tbody tr", [
      {run: `{const status = document.querySelector('.request-filters select[name="status"]');
        const sort = document.querySelector('.request-filters select[name="sort"]');
        if (status.value !== "auto" || sort.value !== "auto") throw new Error("Incorrect initial request filters");
        sort.value = "oldest";
        sort.dispatchEvent(new Event("change"));}`, wait: '.request-table-panel[aria-busy="false"] tbody tr'},
      {run: `{const status = document.querySelector('.request-filters select[name="status"]');
        status.value = "cancelled";
        status.dispatchEvent(new Event("change"));}`, wait: '.request-table-panel[aria-busy="false"]'},
      click(".request-reset", ".request-table tbody tr"),
      {run: `{const status = document.querySelector('.request-filters select[name="status"]');
        const sort = document.querySelector('.request-filters select[name="sort"]');
        if (status.value !== "auto" || sort.value !== "auto") throw new Error("Request filters were not reset");}`},
    ]),
    admin("request-detail", "requests/" + request, ".request-review", [
      {run: `const review = document.querySelector(".request-review");
        if (review.textContent.includes("Основание регистрации")
            || !review.querySelector(".request-review-tools .admin-control"))
          throw new Error("Review actions are missing or unrelated to the request");`},
    ]),
    admin("request-reject", "requests/" + request, ".request-decision-form", [
      {run: `[...document.querySelectorAll(".request-decision-option input")].find(
        input => input.closest("label")?.textContent.includes("Отклонить")).click()`},
      click(".request-decision-form button[type=submit]", ".request-rejection-input #admin-text"),
    ]),
    admin("characters", "characters", ".admin-roster-table"),
    admin("characters-filtered", "characters", ".admin-native-document:not([aria-busy]) .admin-roster-table", [
      {run: `const form = document.querySelector(".admin-directory-filters");
        form.elements.village_id.value = "1";
        form.elements.rank_id.value = "1";
        form.elements.clan_id.value = "1";`},
      click(".admin-directory-filters button[type=submit]", ".admin-native-document:not([aria-busy]) .admin-roster-table"),
      {run: `const rows = document.querySelectorAll(".admin-roster-table tbody tr");
        if (rows.length !== 1 || !rows[0].textContent.includes("Хаяси Мидори")) throw new Error("Combined roster filters");
        if (!rows[0].querySelector('a[href="#characters/41"]')) throw new Error("Roster cannot open filtered dossier");`},
      click('.admin-roster-table a[href="#characters/41"]', ".dossier-admin-view"),
      click('.admin-detail-header a[href="#characters"]', ".admin-native-document:not([aria-busy]) .admin-roster-table"),
      {run: `const restoredForm = document.querySelector(".admin-directory-filters");
        if (restoredForm.elements.rank_id.value !== "1" || document.querySelectorAll(".admin-roster-table tbody tr").length !== 1)
          throw new Error("Character filters lost when returning from dossier");`},
    ]),
    ...sections.map((section) => admin("character-" + section, "characters/41/" + section, ".dossier-admin-view")),
    ...sections.filter((section) => section !== "genomes").map((section) => admin(
      "character-edit-" + section, "characters/41/" + section, ".admin-dossier-editbar button",
      [click(".admin-dossier-editbar button", "#admin-dossier-section-editor form")])),
    admin("character-edit-raw", "characters/41", ".admin-dossier-editbar button", [
      click(".admin-dossier-editbar button", "#admin-dossier-section-editor form"),
      click('[data-dossier-editor="raw"]', ".dossier-raw-text:not(:disabled)"),
      changeAgeInRawDossier,
      click(".admin-dossier-text-editor .dossier-inline-primary", ".dossier-proposal-change"),
    ]),
    admin("character-edit-target", "characters/41/equipment", ".admin-dossier-editbar button", [
      click('[data-dossier-editor="target"]', ".dossier-target-text"),
      {run: `const files = new DataTransfer();
        files.items.add(new File(["[Профиль]\\nВозраст: 22"], "target.txt", {type: "text/plain"}));
        const upload = document.querySelector(".admin-dossier-text-editor input[type=file]");
        upload.files = files.files;
        upload.dispatchEvent(new Event("change", {bubbles: true}));`,
        wait: ".admin-dossier-text-editor .dossier-inline-primary:not(:disabled)"},
      click(".admin-dossier-text-editor .dossier-inline-primary", ".dossier-proposal-change"),
    ]),
    admin("character-submit-target", "characters/41", ".admin-dossier-editbar button", [
      click('[data-dossier-editor="target"]', ".dossier-target-text"),
      input(".dossier-target-text", JSON.stringify("[Профиль]\nВозраст: 22")),
      click(".admin-dossier-text-editor .dossier-inline-primary", ".dossier-proposal-change"),
      click(".admin-dossier-text-editor .dossier-inline-primary:nth-child(2)", ".admin-dossier-editbar [role=status]:not(:empty)"),
      {run: `if (!document.querySelector(".admin-dossier-editbar [role=status]").textContent.includes("рассмотрение"))
        throw new Error("Submission confirmation is missing");`},
    ]),
    admin("character-technique-access", "characters/41/combat", ".admin-dossier-editbar button", [
      click(".admin-dossier-editbar button", ".dossier-catalog input[type=search]"),
      input(".dossier-catalog input[type=search]", '"Закрытая техника"'),
      {wait: ".dossier-catalog-list button"},
      clickText(".dossier-catalog-list button", "Проверить доступ", ".dossier-access-actions"),
      {run: `const access = document.querySelector(".dossier-access-review");
        if (!access.textContent.includes("Подтвердить доступ и добавить") || !access.querySelector("dt"))
          throw new Error("Technique access review is missing its restrictions");`},
    ]),
    admin("character-actions", "characters/41", ".dossier-admin-view",
      [click(".admin-detail-header .admin-command-menu summary", ".admin-detail-header .admin-command-menu[open] ul")]),
    admin("character-status", "characters/41", ".dossier-admin-view", [
      click(".admin-detail-header .admin-command-menu summary", ".admin-detail-header .admin-command-menu[open] ul"),
      clickText(".admin-detail-header .admin-command-menu button", "Изменить статус", ".admin-character-status-form"),
      {run: `const status = document.querySelector(".admin-character-status-fields select");
        status.value = "archived";
        status.dispatchEvent(new Event("change", {bubbles: true}));`},
      {wait: ".admin-character-status-preview:not([hidden])"},
    ]),
    ...["class", "element"].map((kind) => admin("character-development-" + kind, "characters/41", ".dossier-admin-view", [
      click(".admin-detail-header .admin-command-menu summary", ".admin-detail-header .admin-command-menu[open] ul"),
      clickText(".admin-detail-header .admin-command-menu button",
        kind === "class" ? "Изменить классы" : "Изменить стихии", ".admin-character-development .admin-operation-form"),
    ])),
    admin("villages", "villages", ".admin-village-picker"),
    admin("villages-scoped-link", "villages/2", ".admin-village-picker", [
      {wait: "#admin-error-panel:not([hidden])"},
      {run: `const choices = document.querySelectorAll(".admin-village-card");
        if (choices.length !== 1 || !choices[0].textContent.includes("Конох") || location.hash !== "#villages")
          throw new Error("The denied village link did not return to the scoped list");`},
      click(".admin-village-card", ".admin-village-overview"),
    ], "village-admin"),
    admin("village", "villages/1", ".admin-village-overview"),
    admin("village-buildings", "villages/1", ".admin-village-overview",
      [clickText(".admin-village-sections button", "Сооружения", ".village-directory .village-record")]),
    villageManagement("", ".vmanage-area"),
    villageManagement("profile", ".vmanage-form", [
      input(".vmanage-form input", '"Коноха Северного Огня"'),
      input(".vmanage-form [name=reason]", '"Проверка формы"'),
      click(".vmanage-form button[type=submit]", ".vmanage-review:not([hidden])"),
    ]),
    ...["shinobi", "buildings", "teams", "organizations", "documents", "missions", "awareness"]
      .map((section) => villageManagement(section, ".vmanage-entry")),
    villageManagement("buildings", ".vmanage-form", [], "71"),
    villageManagement("buildings", ".vmanage-form", [], "new"),
    admin("village-building-file-picker", "villages/1/manage/buildings/71", ".vmanage-files " + fileInput, [{
      run: `const input = document.querySelector(".vmanage-files ${fileInput}");
        const label = input.closest(".app-file-picker").querySelector("${fileName}");
        const files = new DataTransfer();
        const name = "Фото внутренней отделки и инженерного оборудования сооружения в деревне Коноха.jpg";
        files.items.add(new File(["fixture"], name, {type: "image/jpeg"}));
        input.files = files.files;
        input.dispatchEvent(new Event("change", {bubbles: true}));
        input.focus();
        if (label.textContent !== name || document.activeElement !== input)
          throw new Error("File picker lost the filename or keyboard focus");
        if (label.scrollWidth > label.clientWidth + 1 || getComputedStyle(label).textOverflow === "ellipsis")
          throw new Error("Long filename is clipped");`,
    }]),
    admin("village-building-placement", "villages/1/manage/buildings/71", ".vmanage-location", [
      clickText(".vmanage-location > .vmanage-actions button", "Изменить точку", ".village-location-dialog[open] [data-location-cell='0,1']"),
      {run: `const dialog = document.querySelector(".village-location-dialog");
        if (dialog.querySelector('[data-location-cell="0,0"]')) throw new Error("Kage residence is selectable");
        dialog.querySelector('[data-location-cell="0,1"]').dispatchEvent(new MouseEvent("click"));`},
      clickText(".village-location-dialog button", "Подтвердить точку"),
      {run: `if (!document.querySelector(".vmanage-location > p").textContent.includes("0 / 1") ||
            document.querySelector(".village-location-dialog").open) throw new Error("Placement was not saved to the form");`},
      input(".vmanage-form [name=reason]", '"Проверка отметки"'),
      click(".vmanage-form button[type=submit]", ".vmanage-review:not([hidden])"),
    ]),
    admin("village-building-country-placement", "villages/1/manage/buildings/71", ".vmanage-location", [
      clickText(".vmanage-location > .vmanage-actions button", "Изменить точку", ".village-location-dialog[open] .village-location-map"),
      {run: `const scope = document.querySelector(".village-location-dialog > label select");
        scope.value = "world";
        scope.dispatchEvent(new Event("change"));`, wait: ".village-location-dialog[open] [data-location-cell]"},
      {run: `const body = document.querySelector(".village-location-body");
        if (!body.textContent.includes("Страна Огня")) throw new Error("Expected Konoha's country");
        body.querySelector("[data-location-cell]").dispatchEvent(new MouseEvent("click"));`},
      clickText(".village-location-dialog button", "Подтвердить точку"),
      {run: `if (!document.querySelector(".vmanage-location > p").textContent.includes("Страна")) {
        throw new Error("Country was not selected"); }`},
    ]),
    admin("village-building-placement-schematic", "villages/4/manage/buildings/new", ".vmanage-location", [
      clickText(".vmanage-location button", "Разместить на карте", ".village-location-dialog[open] .village-location-map"),
      {run: `if (!document.querySelector(".village-location-body").textContent.includes("Схема участков"))
        throw new Error("Missing schematic for village without a published plan");`},
    ]),
    admin("village-building-mini-map", "villages/1/buildings/admin/71", ".village-wiki-location .village-location-pin", [
      {run: `if (!document.querySelector('.village-wiki-header .village-wiki-edit')) throw new Error("Missing header edit link");`},
    ]),
    villageManagement("teams", ".vmanage-form", [], "9"),
    villageManagement("organizations", ".vmanage-form", [], "42"),
    villageManagement("organizations", ".vmanage-form", [], "new"),
    villageManagement("documents", ".vmanage-form", [], "new"),
    villageManagement("treasury", ".vmanage-form"),
    villageManagement("awareness", ".vmanage-form", [], "2"),
    villageManagement("export", "select"),
    admin("village-mission-count-edit", "villages/1/manage/missions", ".admin-mission-count-row", [
      input(".admin-mission-count-row input", '"16"'),
      click(".admin-mission-count-row button[type=submit]", ".admin-mission-count-row:first-child input:not(:disabled)"),
      {run: `if (document.querySelector('.admin-mission-count-row [role=status]').textContent !== "Сохранено.")
        throw new Error("Mission statistics were not saved.");`},
    ]),
    admin("village-wiki", "villages/1/buildings/admin/71", ".village-wiki-body", [
      click(".village-view-switch a:first-child", '.village-wiki-body, .village-wiki-content .village-feedback'),
      {wait: ".village-view-switch a:first-child[aria-current]"},
      {wait: ".village-wiki-picture:not([hidden])"},
      {run: `if (document.querySelector('.village-wiki-edit, .village-wiki-location')) throw new Error('Admin action or location appeared in player preview');`},
    ]),
    player("village-wiki-no-photo", "village/buildings/player/73", ".village-wiki-body", [
      {run: `const article = document.querySelector(".village-wiki");
        if (article.querySelector(".village-wiki-gallery") || !article.textContent.includes("Сад тишины")) {
          throw new Error("Building without photos must render without an empty gallery");
        }`},
    ]),
    admin("missions", "missions", "#admin-cards > *"),
    admin("mission-create", "missions/new", ".admin-mission-create"),
    admin("mission-create-for-village", "villages/1/manage/missions", ".admin-mission-count-row", [
      click('a[href="#missions/new/1"]', ".admin-mission-create"),
      {run: `const form = document.querySelector('.admin-mission-create');
        if (form.querySelector('select').value !== "1" || !form.querySelector('[name="notification_village_ids"][value="1"]'))
          throw new Error("Missing village or notification option in the mission form.");`},
    ]),
    admin("mission-edit", "missions/" + mission, ".admin-mission-overview",
      [click(".admin-mission-edit summary", ".admin-mission-edit form")]),
    admin("mission-actions", "missions/" + mission, ".admin-mission-overview",
      [click(".admin-mission-files-open", ".admin-attachments .admin-picker-line:not([hidden]) " + fileInput)]),
    admin("character-attachments", "characters/41", ".dossier-admin-view", [
      click(".admin-detail-header .admin-command-menu summary", ".admin-detail-header .admin-command-menu[open] ul"),
      clickText(".admin-detail-header .admin-command-menu button", "Галерея", ".admin-attachment-row"),
    ]),
    ...["assign", "replace", "publish", "start", "cancel"].map((action) => admin(
      "mission-operation-" + action, "missions/" + mission, ".admin-operation-panel",
      [click('[data-mission-operation="' + action + '"]', ".admin-operation-form")],
    )),
    admin("mission-operation-report", "missions/" + activeMission, ".admin-operation-panel",
      [click('[data-mission-operation="report"]', ".admin-operation-form")]),
    admin("users", "users", ".admin-users-directory [data-admin-user='804']", [
      {run: `if (!document.querySelector('[data-admin-user="804"] .admin-user-roles').textContent.includes("Администратор Конохи")) {
        throw new Error("Missing named village administrator role");
      }`},
    ]),
    admin("users-denied", "users", "#admin-error-panel", [], "village-admin"),
    admin("users-filtered", "users", ".admin-users-directory [data-admin-user='804']", [
      {run: `const form = document.querySelector(".admin-users-search");
        form.elements.role.value = "village_admin";
        form.elements.village_id.value = "1";
        form.elements.status.value = "active";
        form.elements.membership.value = "active";`},
      click(".admin-users-search button[type=submit]", ".admin-users-results:not([aria-busy]) [data-admin-user='804']"),
      {run: `if (document.querySelectorAll(".admin-users-list [data-admin-user]").length !== 1)
        throw new Error("Combined account filters did not narrow the list");`},
      clickText(".admin-users-search button", "Сбросить", ".admin-users-list [data-admin-user='801']"),
      {run: `if (document.querySelector('.admin-users-search [name="role"]').value)
        throw new Error("Could not clear account filters");`},
    ]),
    admin("user-detail", "users", "[data-admin-user='801']",
      [click("[data-admin-user='801']", ".admin-user-detail")]),
    admin("user-direct-and-confirm", "users/801", ".admin-user-detail",
      [click("[data-user-action='reviewer']", ".admin-user-confirm[open]")]),
    admin("publications", "publications", ".admin-pass-content [data-pass-publication]"),
    admin("publications-denied", "publications", "#admin-error-panel", [], "village-admin"),
    admin("publication-new", "publications", "[data-pass-create]",
      [click("[data-pass-create]", ".admin-pass-form")]),
    admin("publication-preview", "publications", "[data-pass-create]", [
      click("[data-pass-create]", ".admin-pass-form"),
      {run: `const kind = document.querySelector('.admin-pass-form [name=kind]');
        kind.value = "early_access";
        kind.dispatchEvent(new Event("change"));`},
      input(".admin-pass-form [name=title]", '"Предпросмотр расширенного журнала миссий"'),
      input(".admin-pass-form [name=body]", '"Проверка отображения многострочного текста.\\nПодробности будущего обновления."'),
      input(".admin-pass-form [name=feature_key]", '"mission_journal_test"'),
      input(".admin-pass-form [name=audience]", '"admins"'),
      input(".admin-pass-form [name=publish_at]", '"2099-12-17T15:00"'),
      {run: "document.querySelector('.admin-pass-form [name=body]').setSelectionRange(0,8)"},
      clickText(".admin-pass-toolbar button", "Жирный", ".admin-pass-sample strong"),
      click(".admin-pass-form [type=submit]", ".admin-pass-preview .admin-pass-body strong"),
      {run: `if (!document.querySelector('.admin-pass-preview').textContent.includes("15:00") ||
        !document.querySelector('.admin-pass-badge').textContent.includes("Администраторы")) throw Error("Wrong audience or timer");`},
    ]),
    admin("publication-detail", "publications", "[data-pass-publication]",
      [clickText("[data-pass-publication]", "Новый журнал миссий", ".admin-pass-detail")]),
    tool("catalog", "/app/admin/catalog", "#catalog"),
    ...kinds.map((kind) => {
      const feature = kind === "features";
      return tool("catalog-new-" + kind, "/app/admin/catalog", "#catalog", [
        catalogTab(kind),
        click(feature ? "#feature-new" : "#new-entry", feature ? "#feature-form" : "#catalog-form"),
        expand,
      ]);
    }),
    tool("catalog-edit", "/app/admin/catalog", "#catalog", [
      click("#entries button", "#catalog-form"),
      expand,
    ]),
    tool("catalog-delete-dialog", "/app/admin/catalog", "#catalog", [
      click("#entries button", "#catalog-form"),
      click("#delete-entry", "#delete-dialog[open] .catalog-dependencies a"),
      {run: `const confirm = document.querySelector("#confirm-delete-entry");
        if (confirm.disabled || confirm.textContent !== "Удалить со связями") throw new Error("Missing deletion confirmation");
        if (!document.querySelector('.catalog-dependencies a[href="/app/admin#characters/41"]'))
          throw new Error("Missing character link in deletion warning");`},
    ]),
    tool("catalog-import", "/app/admin/catalog/import", "#import-workspace " + fileInput),
    tool("catalog-import-preview", "/app/admin/catalog/import", "#import-workspace", [
      {run: `document.querySelector("#import-text").value = '[{"name":"Новая запись для проверки в справочнике","code":"layout-entry"}]'`},
      click("#import-preview", "#import-summary"),
    ]),
    tool("admin-models", "/app/admin/models", "#models-layout"),
    tool("admin-model-character", "/app/admin/characters/41/model", "#model-upload " + fileInput),
    tool("admin-model-preview", "/app/admin/characters/41/model", "#model-upload",
      [click("#preview-model", "#admin-model-preview model-viewer")]),
    tool("appearance", "/app/dossier?character=41&from=player", "#editor", [], "player"),
    tool("appearance-export", "/app/dossier?character=41&from=player", "#editor", [
      {run: `if (document.querySelector('#export') || document.querySelector('#send-pdf').textContent !== 'Отправить PDF в чат')
        throw new Error('Expected only the download-to-chat action');`},
      click("#send-pdf"),
      {wait: "#send-pdf:not(:disabled)", run: ""},
      {run: `if (!document.querySelector('#status').textContent.includes('отправлен')) throw new Error('No delivery confirmation');`},
    ], "player"),
    ...["style", "blocks"].map((panel) => tool("appearance-" + panel, "/app/dossier?character=41&from=player",
      "#editor", [click(`[data-panel="${panel}"]`), expand], "player")),
    tool("world-map-public", "/app/map", "#map-viewport", [], "visitor"),
    tool("world-map-rules", "/app/map", "#map-viewport", [
      click("#map-guide-open", "#map-guide[open] .atlas-rules"),
      {run: `const groups = [...document.querySelectorAll("#map-guide .atlas-rules details")];
        if (groups.length !== 9) throw new Error("Missing terrain or city rules");
        if (!groups.some(group => group.querySelector("summary").textContent === "Поля и сады"))
          throw new Error("Missing fields and gardens rules");
        const city = groups.find(group => group.querySelector("summary").textContent === "Города");
        if (!city?.textContent.includes("20 000 рё")) throw new Error("Missing city restoration cost");
        city.open = true;`},
    ], "visitor"),
    tool("world-map-countries", "/app/map", "#map-viewport", [click("#countries", "#country-legend")], "visitor"),
    tool("world-map-village-detail", "/app/map", "#map-viewport",
      [click("#directory-list button", "#map-detail")], "visitor"),
    tool("world-map-admin-placement", "/app/map?from=admin&world_cell=8,5", "#map-building-admin", [
      click("#map-building-admin", '#map-building-admin[aria-pressed="true"]'),
      click("#map-cell-building button", "#map-building-dialog[open] [name=building]"),
    ]),
    tool("world-map-admin-placement-village", "/app/map?from=admin&village=1&cell=1,0", "#world-back", [
      click("#map-building-admin", '#map-building-admin[aria-pressed="true"]'),
      click("#map-cell-building button", "#map-building-dialog[open] [name=building]"),
    ]),
    tool("world-map-admin-building-lifecycle", "/app/map?from=admin&world_cell=8,5", "#map-building-admin", [
      click("#map-building-admin", '#map-building-admin[aria-pressed="true"]'),
      click("#map-cell-building button", "#map-building-dialog[open] [name=building]"),
      input("#map-building-dialog [name=building]", '"73"'),
      click("#map-building-dialog form [type=submit]", ".map-building-marker[data-map-building='73']"),
      {wait: "#map-cell-building .atlas-building-actions"},
      clickText("#map-cell-building button", "Настроить видимость", "#map-building-dialog [name=village][value='2']"),
      {run: `const village = document.querySelector("#map-building-dialog [name=village][value='2']");
        if (!village.checked) village.click();`},
      click("#map-building-dialog form [type=submit]", 'body:not(:has(#map-building-dialog[open])) #map-cell-building button'),
      clickText("#map-cell-building button", "Настроить видимость", "#map-building-dialog [name=village][value='2']:checked"),
      click("#map-building-dialog header button"),
      clickText("#map-cell-building button", "Убрать с карты", "#map-building-dialog[open] .danger"),
      click("#map-building-dialog .danger", "body:not(:has(#map-building-dialog[open])) #map-cell-building button"),
      {run: `if (document.querySelector("[data-map-building='73']")) throw new Error("Building is still pinned");`},
    ]),
    tool("world-map-grid", "/app/map", "#map-viewport", [click("#map-grid")], "visitor"),
    tool("world-map-3d", "/app/map", "#map-viewport", [click("#map-terrain", "#map-camera")], "visitor"),
    tool("world-map-zoom-2d", "/app/map", "#map-viewport", [zoomAtlas("#map-2d")], "visitor"),
    tool("world-map-zoom-3d", "/app/map", "#map-viewport", [
      click("#map-terrain", "#map-camera"), zoomAtlas("#map-3d"),
    ], "visitor"),
    tool("world-map-village-interior", "/app/map?from=player", "#directory-list button", [
      clickText("#directory-list button", "Конох", "#enter-village"),
      click("#enter-village", "#world-back"),
    ], "player"),
    tool("world-map-village-buildings-3d", "/app/map?from=admin&village=1&cell=1,0", "#world-back", [
      click("#map-terrain", "#map-3d:not([hidden])"),
      click("#map-building-admin", '#map-building-admin[aria-pressed="true"]'),
      click("#map-cell-building button", "#map-building-dialog[open] [name=building]"),
      input("#map-building-dialog [name=building]", '"72"'),
      click("#map-building-dialog form [type=submit]", ".map-building-marker[data-building-type='operational']"),
      {run: `const filter = document.querySelector("#map-building-filter");
        filter.value = "residence";
        filter.dispatchEvent(new Event("change"));
        if (document.querySelector(".map-building-marker[data-building-type='operational']"))
          throw new Error("Building icon did not follow the filter");
        filter.value = "";
        filter.dispatchEvent(new Event("change"));`},
      clickText("#map-cell-building button", "Убрать с карты", "#map-building-dialog[open] .danger"),
      click("#map-building-dialog .danger", "body:not(:has(#map-building-dialog[open])) #map-cell-building button"),
      click("#world-back", "body:has(#world-back[hidden]) #map-3d:not([hidden])"),
    ]),
  ];
}
