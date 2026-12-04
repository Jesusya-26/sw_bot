import {landColor, waterColor} from "./world-map-geometry.js";
import {buildingIcon, buildingKinds} from "./world-map-buildings.js";

const groups = [
  {id: "meadow", title: "Луга", effects: [
    "Фермы обеспечивают продовольствием на одного игрока больше.",
    "Строительство дорог стоит вдвое дешевле.",
    "Содержание защитных зданий бесплатно.",
  ]},
  {id: "mountains", title: "Горы", effects: [
    "Шахты увеличивают лимит производства ещё на 1 000 рё.",
    "Миссии зданий снабжения сокращают сроки производства в оружейной и строительства ещё на один день.",
    "Строительство занимает 10 дней вместо 7 и стоит 7 000 рё вместо 10 000.",
    "Перемещение по клеткам вдвое медленнее.",
  ]},
  {id: "upland", title: "Плато и холмы", effects: [
    "Защитные здания видят на одну клетку дальше и получают +1 к стойкости и очкам прочности (ОП).",
    "Отрицательные эффекты, которые защитные здания накладывают на противников, на 50% сильнее.",
  ]},
  {id: "forest", title: "Леса и джунгли", effects: [
    "Здание в лесу или джунглях можно обнаружить только при входе на его клетку. Другие здания видны с соседних клеток или с вышек.",
    "Строительство занимает 10 дней вместо 7 и стоит 7 000 рё вместо 10 000.",
  ]},
  {id: "farmland", title: "Поля и сады", effects: [
    "Организации и деревни, основанные на этих клетках, получают два дополнительных слота для зданий.",
  ]},
  {id: "waterfront", title: "Побережья, реки и озёра", effects: [
    "Миссии и пассивный доход развлекательных зданий приносят на 10% больше рё.",
    "Можно строить порты и корабли.",
  ]},
  {id: "open", title: "Тундра, каменистая земля и степь", effects: [
    "Здания снабжения дают на 50% больше миссий.",
    "Если развлекательное здание уменьшает число постов для крафта или изучения техник, требуется ещё на один пост меньше.",
    "Строительство занимает 4 дня вместо 7 и стоит 15 000 рё вместо 10 000.",
  ]},
  {id: "harsh", title: "Неблагоприятный ландшафт", effects: [
    "В болотах, пустынях, заснеженных и других неблагоприятных местах здания строятся вдвое дольше и стоят вдвое дороже.",
    "Развлекательные здания приносят на 50% меньше дохода, но дают на 50% больше характеристик.",
    "В бою накладывается случайный отрицательный эффект, снижающий характеристики. Например, жара, холод или болотная вонь.",
    "Перемещение по клеткам вдвое медленнее.",
  ]},
  {id: "city", title: "Города", effects: [
    "Город занимает всю клетку. Строить здания на ней нельзя.",
    "Развлекательные здания и здания снабжения на соседних клетках получают по одной дополнительной миссии в общий пул.",
    "Город можно ограбить. После грабежа соседние развлекательные здания и здания снабжения теряют 50% дохода и пула миссий до восстановления города.",
    "Восстановление города стоит 20 000 рё.",
  ]},
];
const biomeRules = {
  plains: "meadow", forest: "forest", jungle: "forest", coniferous: "forest", farmland: "farmland",
  steppe: "open", tundra: "open", rocky: "open", desert: "harsh", snow: "harsh", swamp: "harsh",
};
const reliefRules = {mountains: "mountains", hills: "upland", plateau: "upland"};
const waterfront = new Set(["ocean", "sea", "lake"]);
const biomes = [
  ["plains", "Луга и равнины"], ["farmland", "Поля и сады"], ["forest", "Лес"],
  ["coniferous", "Хвойный лес"], ["jungle", "Джунгли"], ["steppe", "Степь"],
  ["savanna", "Саванна"], ["rocky", "Каменистая местность"], ["tundra", "Тундра"],
  ["desert", "Пустыня"], ["swamp", "Болото"], ["snow", "Снега"],
];

function node(tag, text = "", className) {
  const result = document.createElement(tag);
  if (text) result.textContent = text;
  if (className) result.className = className;
  return result;
}

function rules(items, heading) {
  const section = node("section", "", "atlas-rules");
  if (heading) section.append(node("h3", heading));
  for (const {title, effects} of items) {
    const entry = node("details");
    const list = node("ul");
    list.append(...effects.map((effect) => node("li", effect)));
    entry.append(node("summary", title), list);
    section.append(entry);
  }
  return section;
}

export function renderCellBonuses(cell, neighbors = []) {
  if (cell.surface !== "land") return null;
  const ids = new Set([biomeRules[cell.biome], reliefRules[cell.relief]]);
  if (cell.feature === "settlement") ids.add("city");
  if (cell.rivers?.some(Boolean) || neighbors.some((entry) => entry?.surface === "water" && waterfront.has(entry.water))) {
    ids.add("waterfront");
  }
  const selected = groups.filter(({id}) => ids.has(id));
  return selected.length ? rules(selected, "Свойства клетки") : null;
}

function swatchEntries() {
  return [
    ...biomes.map(([biome, title]) => [landColor({biome, relief: "lowland", elevation: 0}), title]),
    [waterColor({water: "sea", depth: 30}), "Море"], [waterColor({water: "lake", depth: 10}), "Озеро"],
  ];
}

function mountLegend() {
  const trigger = document.getElementById("map-guide-open");
  const dialog = document.getElementById("map-guide");
  if (!trigger || !dialog) return;
  const content = dialog.querySelector(".atlas-guide-content");
  for (const [color, title] of swatchEntries()) {
    const item = node("li");
    const swatch = node("span", "", "atlas-swatch");
    const ns = "http://www.w3.org/2000/svg";
    const icon = document.createElementNS(ns, "svg");
    icon.setAttribute("viewBox", "0 0 16 16");
    icon.setAttribute("aria-hidden", "true");
    const chip = document.createElementNS(ns, "path");
    chip.setAttribute("d", "M8 0 15 4v8l-7 4-7-4V4z");
    chip.setAttribute("fill", color);
    icon.append(chip);
    swatch.append(icon);
    item.append(swatch, node("span", title));
    dialog.querySelector(".atlas-guide-swatches").append(item);
  }
  const icons = node("ul", "", "atlas-guide-swatches");
  for (const [code, [label]] of Object.entries(buildingKinds)) {
    const item = node("li");
    const swatch = node("span", "", "atlas-swatch");
    swatch.append(buildingIcon(code));
    item.append(swatch, node("span", label));
    icons.append(item);
  }
  content.append(node("h3", "Значки сооружений"), icons);
  content.append(rules(groups, "Игровые свойства ландшафта"));
  trigger.addEventListener("click", () => dialog.showModal());
  dialog.querySelector(".atlas-guide-close").addEventListener("click", () => dialog.close());
}

mountLegend();
