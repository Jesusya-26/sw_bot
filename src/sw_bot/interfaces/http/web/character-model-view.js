import {button, field, node, routeLink} from "./player-ui.js";
import {addPodium} from "./character-model-podium.js";

let renderer;
const initialOrbit = "0deg 83deg 114%";
const initialTarget = "auto auto auto";
const defaultBackground = "#252630";
const colorPattern = /^#[0-9a-f]{6}$/i;

function prepareRenderer() {
  if (!renderer) {
    renderer = import("./model-viewer-4.4.0.min.js").then((module) => {
      const viewer = customElements.get("model-viewer");
      viewer.modelCacheSize = 0;
      viewer.meshoptDecoderLocation = new URL("./meshopt-decoder-1.0.1.js", import.meta.url).href;
      return module;
    }).catch((failure) => {
      renderer = null;
      throw failure;
    });
  }
  return renderer;
}

function setOrbit(viewer, theta, phi, radius) {
  viewer.cameraOrbit = theta + "rad " + phi + "rad " + radius + "m";
}

function bindDragAndPinch(viewer, chooseFocus) {
  // Capture gestures on the host so they also work through the viewer's shadow canvas.
  const pointers = new Map();
  let initial;
  let tap;
  const point = (event) => ({x: event.clientX, y: event.clientY});
  const distance = (a, b) => b ? Math.hypot(a.x - b.x, a.y - b.y) : 0;

  function startGesture() {
    const [first, second] = pointers.values();
    const {theta, phi, radius} = viewer.getCameraOrbit();
    initial = first && {theta, phi, radius, first, distance: distance(first, second)};
    viewer.classList.toggle("model-dragging", Boolean(first));
  }

  viewer.addEventListener("pointerdown", (event) => {
    if (!viewer.loaded || event.button !== 0 || pointers.size >= 2) return;
    event.stopPropagation();
    pointers.set(event.pointerId, point(event));
    tap = pointers.size === 1 ? {id: event.pointerId, ...point(event)} : null;
    viewer.setPointerCapture(event.pointerId);
    startGesture();
  }, true);
  viewer.addEventListener("pointermove", (event) => {
    if (!pointers.has(event.pointerId) || !initial) return;
    event.stopPropagation();
    pointers.set(event.pointerId, point(event));
    if (tap && Math.hypot(event.clientX - tap.x, event.clientY - tap.y) > 6) tap = null;
    const [first, second] = pointers.values();
    if (second) {
      const spacing = distance(first, second);
      if (spacing && initial.distance) {
        setOrbit(viewer, initial.theta, initial.phi, initial.radius * initial.distance / spacing);
      }
    } else {
      setOrbit(
        viewer,
        initial.theta - (first.x - initial.first.x) * 0.009,
        initial.phi - (first.y - initial.first.y) * 0.009,
        initial.radius,
      );
    }
  }, true);
  for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) {
    viewer.addEventListener(type, (event) => {
      if (!pointers.delete(event.pointerId)) return;
      event.stopPropagation();
      if (type === "pointerup" && tap?.id === event.pointerId
          && Math.hypot(event.clientX - tap.x, event.clientY - tap.y) <= 6) chooseFocus(event);
      tap = null;
      startGesture();
    }, true);
  }
  viewer.addEventListener("wheel", (event) => {
    if (!viewer.loaded) return;
    event.preventDefault();
    event.stopPropagation();
    const {theta, phi, radius} = viewer.getCameraOrbit();
    const amount = event.deltaMode ? event.deltaY * 18 : event.deltaY;
    setOrbit(viewer, theta, phi, radius * Math.exp(Math.max(-.22, Math.min(.22, amount * .0015))));
  }, {capture: true, passive: false});
}

function configureViewer(name, loaded, failed, chooseFocus) {
  const viewer = node("model-viewer");
  viewer.setAttribute("alt", name ? "3D-модель персонажа «" + name + "»" : "3D-модель персонажа");
  viewer.setAttribute("camera-controls", "");
  viewer.setAttribute("disable-pan", "");
  viewer.setAttribute("disable-tap", "");
  viewer.setAttribute("interaction-prompt", "none");
  viewer.setAttribute("touch-action", "pan-y");
  viewer.setAttribute("loading", "eager");
  viewer.setAttribute("shadow-intensity", "0.65");
  viewer.setAttribute("camera-orbit", initialOrbit);
  bindDragAndPinch(viewer, chooseFocus);
  viewer.addEventListener("load", loaded, {once: true});
  viewer.addEventListener("error", failed, {once: true});
  return viewer;
}

function position({x, y, z}) {
  return `${x}m ${y}m ${z}m`;
}

function backgroundControl(stage, key) {
  const input = node("input");
  input.type = "color";
  const label = field("Фон", input);
  label.classList.add("character-model-color");
  const apply = (color) => {
    input.value = colorPattern.test(color) ? color : defaultBackground;
    stage.style.setProperty("--model-background", input.value);
  };
  try {
    apply(localStorage.getItem(key));
  } catch {
    apply(defaultBackground);
  }
  input.addEventListener("input", () => apply(input.value));
  input.addEventListener("change", () => {
    try {
      localStorage.setItem(key, input.value);
    } catch {
      // The selected color still applies for this view when browser storage is unavailable.
    }
  });
  return label;
}

export function showCharacterModel(container, {name, request, onError, backgroundKey}) {
  const panel = node("section", "", "character-model");
  const stage = node("div", "", "character-model-stage");
  const feedback = node("div", "", "character-model-feedback");
  const status = node("p", "", "character-model-status");
  status.setAttribute("role", "status");
  const retry = button("Повторить загрузку");
  retry.hidden = true;
  const toolbar = node("div", "", "character-model-toolbar");
  const defaultHint = "Перетаскивай, чтобы вращать. Для масштаба используй колесо, щипок или кнопки.";
  const hint = node("p", defaultHint);
  hint.setAttribute("aria-live", "polite");
  const controls = node("div", "", "character-model-controls");
  const out = button("−");
  const closer = button("+");
  const reset = button("Сбросить вид");
  const focus = button("Выбрать точку");
  focus.setAttribute("aria-pressed", "false");
  out.setAttribute("aria-label", "Отдалить модель");
  closer.setAttribute("aria-label", "Приблизить модель");
  controls.append(out, closer, focus, reset);
  if (backgroundKey) controls.append(backgroundControl(stage, backgroundKey));
  toolbar.append(controls, hint);
  feedback.append(status, retry);
  stage.append(feedback);
  panel.append(stage, toolbar);
  container.replaceChildren(panel);
  let viewer;
  let source;
  let controller;
  let removePodium;
  let stopped = false;
  let choosingFocus = false;

  function zoom(factor) {
    const {theta, phi, radius} = viewer.getCameraOrbit();
    setOrbit(viewer, theta, phi, radius * factor);
  }
  out.addEventListener("click", () => zoom(1.24));
  closer.addEventListener("click", () => zoom(1 / 1.24));
  function setFocusMode(enabled, message = defaultHint) {
    choosingFocus = enabled;
    focus.setAttribute("aria-pressed", String(enabled));
    stage.classList.toggle("is-focusing", enabled);
    hint.textContent = message;
  }
  function chooseFocus(event) {
    if (!choosingFocus) return;
    const hit = viewer.positionAndNormalFromPoint(event.clientX, event.clientY);
    if (!hit) {
      hint.textContent = "Точка вне модели. Нажми на нужную часть персонажа.";
      return;
    }
    viewer.cameraTarget = position(hit.position);
    setFocusMode(false, "Точка выбрана. Приближай или вращай модель вокруг неё.");
  }
  focus.addEventListener("click", () => setFocusMode(
    !choosingFocus, choosingFocus ? defaultHint : "Нажми на часть модели, которую хочешь рассмотреть.",
  ));
  reset.addEventListener("click", () => {
    setFocusMode(false);
    viewer.cameraTarget = initialTarget;
    viewer.cameraOrbit = initialOrbit;
    viewer.fieldOfView = "auto";
    viewer.jumpCameraToGoal();
  });

  function release() {
    controller?.abort();
    removePodium?.();
    removePodium = null;
    viewer?.remove();
    if (source) URL.revokeObjectURL(source);
    viewer = source = null;
  }

  function fail(message) {
    release();
    toolbar.hidden = true;
    status.hidden = false;
    status.textContent = message;
    retry.hidden = false;
  }

  async function load() {
    release();
    setFocusMode(false);
    controller = new AbortController();
    const {signal} = controller;
    toolbar.hidden = retry.hidden = true;
    status.textContent = "Загружаем модель…";
    status.hidden = false;
    try {
      const modelRenderer = await prepareRenderer();
      if (stopped || signal.aborted) return;
      const response = await request(signal);
      const blob = await response.blob();
      if (stopped || signal.aborted) return;
      source = URL.createObjectURL(blob);
      viewer = configureViewer(name, () => {
        if (stopped || signal.aborted) return;
        const {x, y, z} = viewer.getDimensions();
        viewer.minCameraOrbit = `auto auto ${Math.max(x, y, z) * 0.055}m`;
        removePodium = addPodium(viewer, modelRenderer);
        viewer.dismissPoster();
        toolbar.hidden = false;
        status.hidden = true;
      }, () => {
        if (!stopped && !signal.aborted) fail("Не удалось отобразить модель. Проверь поддержку WebGL.");
      }, chooseFocus);
      stage.prepend(viewer);
      viewer.src = source;
    } catch (failure) {
      if (stopped || signal.aborted || onError?.(failure)) return;
      fail(failure.status === 404 ? "Модель больше недоступна." : "Не удалось загрузить модель.");
    }
  }
  retry.addEventListener("click", load);
  load();
  return () => {
    stopped = true;
    release();
    panel.remove();
  };
}

export async function mountPlayerModel(context) {
  context.actions.append(routeLink("К галерее", "gallery", "player-button"));
  let dispose;
  let key;
  let busy = false;
  async function refresh() {
    if (busy || !context.active()) return;
    busy = true;
    try {
      const {model} = await context.json("/model");
      if (!context.active()) return;
      const next = model ? model.character_id + "/" + model.revision : "";
      if (key === next) return;
      key = next;
      dispose?.();
      if (!model) {
        context.content.replaceChildren(node("p", "3D-модель персонажа сейчас недоступна.", "player-notice"));
        return;
      }
      dispose = showCharacterModel(context.content, {
        backgroundKey: "shinobi-way.model-background." + model.character_id,
        request: (signal) => context.request(
          "/model/" + encodeURIComponent(model.character_id) + "/content?revision=" + model.revision,
          {signal},
        ),
        onError: context.handleAuth,
      });
    } catch (failure) {
      if (context.handleAuth(failure)) return;
      if (key === undefined) throw failure;
    } finally {
      busy = false;
    }
  }
  await refresh();
  if (!context.active()) return;
  const check = () => {
    if (document.visibilityState === "visible") refresh();
  };
  const timer = setInterval(check, 15000);
  document.addEventListener("visibilitychange", check);
  context.onCleanup(() => {
    clearInterval(timer);
    document.removeEventListener("visibilitychange", check);
    dispose?.();
  });
}
