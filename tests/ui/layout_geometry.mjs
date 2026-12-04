// Evaluated inside the browser so all distances come from the rendered layout.
export function inspectLayout() {
  const width = document.documentElement.clientWidth;
  const modal = document.querySelector("dialog[open]");
  const root = modal || document.body;
  const errors = [];
  const ignored = ".sr-only, .visually-hidden";
  const range = document.createRange();

  function bounds(element) {
    const rect = element.getBoundingClientRect();
    if (!rect.width || !rect.height || !element.checkVisibility() || element.closest(ignored)) return null;
    for (let ancestor = element.parentElement; ancestor; ancestor = ancestor.parentElement) {
      if (ancestor.matches("details:not([open])") &&
          ![...ancestor.children].find((child) => child.tagName === "SUMMARY")?.contains(element)) return null;
    }
    const style = getComputedStyle(element);
    if (rect.width <= 2 && rect.height <= 2 && style.clipPath !== "none") return null;
    if (style.visibility !== "visible" || style.opacity === "0") return null;
    return rect;
  }

  function label(element) {
    const text = element.getAttribute("aria-label") || element.innerText || element.labels?.[0]?.innerText ||
      element.id || element.placeholder || element.name || element.className || element.tagName;
    return String(text).replace(/\s+/g, " ").trim().slice(0, 70);
  }

  function horizontalBounds(element, rect) {
    let left = rect.left, right = rect.right;
    for (let parent = element.parentElement; parent && parent !== document.body; parent = parent.parentElement) {
      if (!["auto", "scroll"].includes(getComputedStyle(parent).overflowX)) continue;
      const region = parent.getBoundingClientRect();
      left = Math.max(left, region.left);
      right = Math.min(right, region.right);
    }
    return {left, right};
  }

  function textRects(element) {
    const rects = [];
    for (const child of element.childNodes) {
      if (child.nodeType !== Node.TEXT_NODE || !child.textContent.trim()) continue;
      range.selectNodeContents(child);
      rects.push(...range.getClientRects());
    }
    return rects;
  }

  function sameLayer(first, second) {
    const layer = (element) => {
      for (let parent = element; parent; parent = parent.parentElement) {
        const style = getComputedStyle(parent);
        if (["sticky", "fixed"].includes(style.position)) return parent;
        if (style.position === "absolute" && style.zIndex !== "auto") return parent;
      }
      return null;
    };
    return layer(first) === layer(second);
  }

  if (document.documentElement.scrollWidth > width + 2) {
    errors.push(`Страница шире окна на ${document.documentElement.scrollWidth - width} px`);
  }
  const workspaceSwitch = document.querySelector(".admin-sidebar .workspace-switch");
  if (workspaceSwitch && bounds(workspaceSwitch)?.height > 100) {
    errors.push("Переключатель кабинетов вытесняет меню администратора");
  }
  const dossierIndex = document.querySelector(".dossier-view-index");
  if (matchMedia("(max-width: 1099px)").matches && dossierIndex &&
      ["fixed", "absolute"].includes(getComputedStyle(dossierIndex).position)) {
    errors.push("Оглавление досье перекрывает область чтения");
  }
  const mapViewport = document.querySelector("#map-viewport");
  if (mapViewport && bounds(mapViewport)) {
    const frame = mapViewport.getBoundingClientRect();
    for (const marker of mapViewport.querySelectorAll(".map-marker, .map-marker-label")) {
      const rect = bounds(marker);
      if (rect && (rect.left < frame.left - 1 || rect.right > frame.right + 1 ||
          rect.top < frame.top - 1 || rect.bottom > frame.bottom + 1)) {
        errors.push(`Отметка обрезана краем карты: ${label(marker)}`);
      }
    }
  }

  const selector = "button, input:not([type=hidden]), textarea, select, a[href], summary, [role=button]";
  const controls = [...root.querySelectorAll(selector)].flatMap((element) => {
    if (element.matches("a[class$='-skip']") && document.activeElement !== element) return [];
    const rect = bounds(element);
    if (!rect) return [];
    const horizontal = horizontalBounds(element, rect);
    if (horizontal.right <= horizontal.left) return [];
    if (horizontal.left < -2 || horizontal.right > width + 2) {
      errors.push(`Элемент за пределами окна: ${label(element)}`);
    }
    return [{element, rect: {...horizontal, top: rect.top, bottom: rect.bottom}}];
  });

  const ordered = controls.sort((a, b) => a.rect.top - b.rect.top);
  for (const [index, first] of ordered.entries()) {
    for (let next = index + 1; next < ordered.length; next += 1) {
      const second = ordered[next];
      if (second.rect.top >= first.rect.bottom - 3) break;
      const overlapX = Math.min(first.rect.right, second.rect.right) - Math.max(first.rect.left, second.rect.left);
      if (overlapX <= 3 || first.element.contains(second.element) || second.element.contains(first.element)) continue;
      if (!sameLayer(first.element, second.element)) continue;
      errors.push(`Пересечение элементов: ${label(first.element)} × ${label(second.element)}`);
    }
  }
  if (modal?.matches(".app-confirmation")) {
    const buttons = [...modal.querySelectorAll("button")].map((button) => button.getBoundingClientRect());
    if (buttons.some((button) => button.height < 44)) {
      errors.push("Кнопка подтверждения ниже 44 px");
    }
    if (buttons.length === 2) {
      const [first, second] = buttons;
      const gap = Math.max(second.left - first.right, second.top - first.bottom);
      if (gap < 8) errors.push("Кнопки подтверждения расположены слишком близко");
    }
  }

  for (const field of root.querySelectorAll("label")) {
    if (!bounds(field)) continue;
    const control = field.control;
    if (!control || !bounds(control) || control.matches("input[type=checkbox], input[type=radio]")) continue;
    const rect = control.getBoundingClientRect();
    const caption = [field, ...field.querySelectorAll("span, small, strong")].filter(bounds);
    for (const line of caption.flatMap(textRects)) {
      const overlapX = Math.min(rect.right, line.right) - Math.max(rect.left, line.left);
      const overlapY = Math.min(rect.bottom, line.bottom) - Math.max(rect.top, line.top);
      if (overlapX > 2 && overlapY > 2) {
        errors.push(`Подпись пересекает поле: ${label(field)}`);
        break;
      }
    }
  }
  for (const grid of root.querySelectorAll(
    ".catalog-grid, .admin-mission-form, .vmanage-fields, .admin-pass-fields, .admin-user-membership-fields",
  )) {
    const fields = [...grid.children].flatMap((field) => {
      if (!field.matches(".catalog-aligned, label")) return [];
      const control = field.querySelector(":scope > .catalog-field-control > :first-child, :scope > input, :scope > select");
      const rect = bounds(field);
      if (!rect || !control || !bounds(control) || control.matches("textarea, [type=checkbox], [type=radio]")) return [];
      return [{field, control, rect}];
    });
    for (const [index, first] of fields.entries()) {
      for (const second of fields.slice(index + 1)) {
        if (first.rect.right > second.rect.left || Math.abs(first.rect.top - second.rect.top) > 2) continue;
        const firstTop = first.control.getBoundingClientRect().top;
        const secondTop = second.control.getBoundingClientRect().top;
        if (Math.abs(firstTop - secondTop) > 3) {
          errors.push(`Поля одной строки не выровнены: ${label(first.field)} × ${label(second.field)}`);
        }
      }
    }
  }
  for (const text of root.querySelectorAll(
    ":is(.vmanage, .admin-users, .admin-pass-content, .admin-operation-panel) :is(h2, h3, label, strong, small)",
  )) {
    if (!bounds(text)) continue;
    const region = horizontalBounds(text, text.getBoundingClientRect());
    if (textRects(text).some((line) => line.left < region.left - 2 || line.right > region.right + 2)) {
      errors.push(`Текст не помещается: ${label(text)}`);
    }
  }
  return {controls: controls.length, errors: [...new Set(errors)]};
}
