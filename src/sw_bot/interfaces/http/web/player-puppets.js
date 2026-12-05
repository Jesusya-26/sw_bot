/** Manage personal puppet storage without creating inventory or catalog entries. */
import {button, field, node, routeLink} from "./player-ui.js";

export async function mountPuppets(context) {
  const form = node("form", "", "player-card player-stack");
  const name = node("input");
  name.name = "name";
  name.required = true;
  name.maxLength = 256;
  const description = node("textarea");
  description.name = "description";
  description.maxLength = 2000;
  description.rows = 2;
  const create = button("Создать марионетку", "player-primary");
  create.type = "submit";
  form.append(field("Название", name), field("Описание", description), create);
  const error = node("p", "", "player-form-error");
  error.setAttribute("role", "alert");
  error.hidden = true;
  const area = node("div", "", "player-stack");
  context.content.append(routeLink("Снаряжение", "dossier/equipment"), form, error, area);
  let busy = false;

  function moduleRow(module, current, puppets) {
    const row = node("div", "", "player-stack");
    row.append(node("p", module.name + " ×" + module.quantity + " · слотов " + module.slots));
    if (!puppets.length) return row;
    const destination = node("select");
    destination.append(new Option("Вне марионетки", ""));
    for (const puppet of puppets) destination.append(new Option(puppet.name, puppet.id));
    destination.value = current;
    const move = button("Переместить");
    move.disabled = true;
    destination.addEventListener("change", () => { move.disabled = destination.value === current; });
    move.addEventListener("click", () => change({
      action: "move", item_id: module.id, puppet_id: destination.value || null,
    }));
    row.append(field("Хранилище для «" + module.name + "»", destination), move);
    return row;
  }

  async function load() {
    const {puppets, available} = await context.json("/dossier/puppets");
    if (!context.active()) return;
    area.replaceChildren();
    for (const puppet of puppets) {
      const card = node("section", "", "player-card player-stack dossier-puppet");
      card.append(node("h2", puppet.name), node("p", "Занято слотов: " + puppet.slots));
      if (puppet.description) card.append(node("p", puppet.description));
      for (const module of puppet.modules) card.append(moduleRow(module, String(puppet.id), puppets));
      area.append(card);
    }
    const loose = node("section", "", "player-card player-stack");
    loose.append(node("h2", "Свободные модули"));
    if (!available.length) loose.append(node("p", "Свободных модулей пока нет."));
    for (const module of available) loose.append(moduleRow(module, "", puppets));
    area.append(loose);
  }

  async function change(command) {
    if (busy) return;
    busy = create.disabled = true;
    area.inert = true;
    error.textContent = "";
    error.hidden = true;
    try {
      await context.json("/dossier/puppets", {method: "POST", body: JSON.stringify(command)});
      if (!context.active()) return;
      if (command.action === "create") form.reset();
      await load();
    } catch (failure) {
      if (context.active() && !context.handleAuth(failure)) {
        error.textContent = failure.message;
        error.hidden = false;
      }
    } finally {
      busy = create.disabled = area.inert = false;
    }
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    change({action: "create", name: name.value, description: description.value});
  });
  await load();
}
