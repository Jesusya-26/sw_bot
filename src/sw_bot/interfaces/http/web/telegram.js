/** Authenticate the Mini App with Telegram and share its session across requests. */
const host = window.Telegram?.WebApp;
const sessionKey = "shinobi-way.web-session";
let session;

function cachedSession() {
  try {
    const token = sessionStorage.getItem(sessionKey);
    if (!token) return null;
    const [account, expires] = token.split(".");
    const launchUser = new URLSearchParams(host?.initData).get("user");
    if (launchUser && String(JSON.parse(launchUser).id) !== account) return null;
    return Number(expires) > Date.now() / 1000 ? token : null;
  } catch {
    return null;
  }
}

function rememberSession(token) {
  try {
    if (token) sessionStorage.setItem(sessionKey, token);
    else sessionStorage.removeItem(sessionKey);
  } catch {
    // Some Telegram WebViews restrict storage, but in-page requests still work.
  }
}

/** Tell the WebView that the screen is ready and report whether it can authenticate. */
export function startTelegram() {
  host?.ready?.();
  host?.expand?.();
  return Boolean(host?.initData || cachedSession());
}

/** Send an authenticated request and expose status and field errors to the active editor. */
export async function apiRequest(path, options = {}) {
  const headers = new Headers(options.headers);
  session ??= Promise.resolve(cachedSession()).then((cached) => cached || openSession()).catch((failure) => {
    session = null;
    throw failure;
  });
  const pendingSession = session;
  headers.set("Authorization", "Bearer " + await pendingSession);
  if (typeof options.body === "string" && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const response = await request(path, {...options, headers, cache: "no-store"});
  if (!response.ok) {
    if (response.status === 401 && session === pendingSession) {
      session = null;
      rememberSession(null);
    }
    const error = await response.json().catch(() => ({}));
    const detail = error.detail;
    const message = (typeof detail === "string" ? detail : detail?.message) || (
      response.status === 401 ? "Срок сеанса истёк. Открой приложение из бота в Telegram ещё раз."
        : "Не удалось выполнить действие. Повтори попытку."
    );
    throw Object.assign(new Error(message), {status: response.status, fields: detail?.fields});
  }
  return response;
}

/** Read an expected JSON body with actionable copy if the server response is unreadable. */
export async function readJson(response) {
  try {
    return await response.json();
  } catch (failure) {
    if (failure.name === "AbortError") throw failure;
    throw new Error("Не удалось прочитать ответ сервера. Повтори попытку.", {cause: failure});
  }
}

async function openSession() {
  if (!host?.initData) throw new Error("Открой приложение из бота в Telegram ещё раз.");
  const response = await request("/app/session", {
    method: "POST",
    headers: {"X-Telegram-Init-Data": host.initData},
    cache: "no-store",
  });
  if (!response.ok) throw new Error("Открой приложение из бота в Telegram ещё раз.");
  const data = await readJson(response);
  const token = data?.token;
  if (typeof token !== "string" || !token.trim()) {
    throw new Error("Не удалось подтвердить вход. Открой приложение из бота в Telegram ещё раз.");
  }
  rememberSession(token);
  return token;
}

/** Translate network failures while preserving intentional request cancellation. */
async function request(path, options) {
  try {
    return await fetch(path, options);
  } catch (failure) {
    if (failure.name === "AbortError" || options.signal?.aborted) throw failure;
    throw new Error("Не удалось связаться с сервером. Проверь подключение к интернету и повтори попытку.", {cause: failure});
  }
}
