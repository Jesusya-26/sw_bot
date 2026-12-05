// From the repo root: node tests/ui/mini_app_layout.mjs
// Optional: UI_PYTHON, UI_BROWSER, UI_WIDTHS, UI_CASES, UI_ARTIFACTS, UI_CAPTURE, UI_RELOAD=1, UI_WAIT_MS, UI_DPR
// UI_FIXTURE_PORT reuses a local fixture started with python -m tests.ui.mini_app_fixture <port>.
import {spawn} from "node:child_process";
import {once} from "node:events";
import {existsSync} from "node:fs";
import {mkdir, mkdtemp, readFile, rm, writeFile} from "node:fs/promises";
import {createServer} from "node:net";
import {tmpdir} from "node:os";
import {delimiter, join, resolve} from "node:path";
import {setTimeout as delay} from "node:timers/promises";
import {inspectLayout} from "./layout_geometry.mjs";
import {scenarios} from "./mini_app_scenarios.mjs";

const widths = (process.env.UI_WIDTHS || "320,390,701,768,1440").split(",").map(Number);
const artifacts = process.env.UI_ARTIFACTS;
const waitLimit = Number(process.env.UI_WAIT_MS || 15000);
const python = process.env.UI_PYTHON || (process.platform === "win32" && existsSync(".venv/Scripts/python.exe")
  ? resolve(".venv/Scripts/python.exe") : existsSync(".venv/bin/python") ? resolve(".venv/bin/python") : "python");
const browser = process.env.UI_BROWSER || [
  process.env["ProgramFiles(x86)"] && join(process.env["ProgramFiles(x86)"], "Microsoft/Edge/Application/msedge.exe"),
  process.env.ProgramFiles && join(process.env.ProgramFiles, "Google/Chrome/Application/chrome.exe"),
  "/usr/bin/chromium", "/usr/bin/google-chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
].find((candidate) => candidate && existsSync(candidate));

async function until(probe, description, milliseconds = waitLimit) {
  const deadline = Date.now() + milliseconds;
  while (Date.now() < deadline) {
    const result = await probe();
    if (result) return result;
    await delay(50);
  }
  throw new Error(description);
}

async function availablePort() {
  const socket = createServer();
  await new Promise((ready, reject) => {
    socket.once("error", reject);
    socket.listen(0, "127.0.0.1", ready);
  });
  const {port} = socket.address();
  await new Promise((ready) => socket.close(ready));
  return port;
}

async function connect(url) {
  const websocket = new WebSocket(url);
  await new Promise((ready, reject) => {
    websocket.addEventListener("open", ready, {once: true});
    websocket.addEventListener("error", reject, {once: true});
  });
  const pending = new Map();
  const events = {};
  let id = 0;
  websocket.addEventListener("message", ({data}) => {
    const message = JSON.parse(data);
    if (message.method) events[message.method]?.(message.params);
    const task = pending.get(message.id);
    if (!task) return;
    pending.delete(message.id);
    clearTimeout(task.timeout);
    if (message.error) task.reject(new Error(message.error.message));
    else task.accept(message.result);
  });
  const call = (method, params = {}) => new Promise((accept, reject) => {
    if (websocket.readyState !== WebSocket.OPEN) return reject(new Error("Chromium DevTools connection closed"));
    const requestId = ++id;
    const timeout = setTimeout(() => {
      pending.delete(requestId);
      reject(new Error(`Chromium did not answer ${method}`));
    }, 30000);
    pending.set(requestId, {accept, reject, timeout});
    websocket.send(JSON.stringify({id: requestId, method, params}));
  });
  websocket.addEventListener("close", () => {
    for (const task of pending.values()) {
      clearTimeout(task.timeout);
      task.reject(new Error("Chromium DevTools connection closed"));
    }
    pending.clear();
  });
  const evaluate = async (expression) => {
    const reply = await call("Runtime.evaluate", {expression, awaitPromise: true, returnByValue: true});
    if (reply.exceptionDetails) throw new Error(reply.exceptionDetails.exception?.description || expression);
    return reply.result.value;
  };
  return {call, evaluate, events, close: () => websocket.close()};
}

async function startBrowser(profile) {
  const chromium = spawn(browser, [
    "--headless=new", "--disable-background-networking", "--no-first-run",
    "--disable-sync", "--no-default-browser-check", "--disable-background-timer-throttling",
    "--disable-renderer-backgrounding", "--disable-backgrounding-occluded-windows",
    "--use-angle=swiftshader", "--enable-unsafe-swiftshader",
    "--remote-debugging-port=0", "--user-data-dir=" + profile, "about:blank",
  ], {windowsHide: true, stdio: "ignore"});
  try {
    const debugPort = await until(async () => {
      try {
        return (await readFile(join(profile, "DevToolsActivePort"), "utf8")).split("\n")[0];
      } catch {
        if (chromium.exitCode !== null) throw new Error("Chromium exited during startup");
        return null;
      }
    }, "Chromium took too long to start", 20000);
    const pages = await (await fetch(`http://127.0.0.1:${debugPort}/json/list`, {signal: AbortSignal.timeout(6000)})).json();
    const target = pages.find((page) => page.type === "page" && page.url === "about:blank");
    if (!target) throw new Error("Missing test tab");
    const client = await connect(target.webSocketDebuggerUrl);
    await client.call("Page.bringToFront");
    return {chromium, client};
  } catch (error) {
    chromium.kill();
    throw error;
  }
}

async function browse(client, origin, fixture) {
  const {call, evaluate, events} = client;
  let exceptions = [];
  let failedRequests = [];
  events["Runtime.exceptionThrown"] = ({exceptionDetails: detail}) => {
    exceptions.push(detail.exception?.description || detail.text);
  };
  events["Network.responseReceived"] = ({response}) => {
    if (!response.url.startsWith(origin + "/app/")) return;
    const path = new URL(response.url).pathname;
    if (response.status >= 500 || (path.startsWith("/app/assets/") && response.status >= 400)) {
      failedRequests.push(`${response.status} ${path}`);
    }
  };
  events["Page.javascriptDialogOpening"] = ({type}) => {
    if (type !== "beforeunload") exceptions.push(`Unexpected browser dialog: ${type}`);
    // Continue navigation between cases even when the previous case changed a form.
    void call("Page.handleJavaScriptDialog", {accept: type === "beforeunload"}).catch(() => {});
  };
  await call("Page.enable");
  await call("Runtime.enable");
  await call("Network.enable");
  await call("Network.setBlockedURLs", {urls: ["https://telegram.org/*", "https://t.me/*", "https://fonts.googleapis.com/*", "https://fonts.gstatic.com/*"]});
  await call("Page.addScriptToEvaluateOnNewDocument", {source: `(() => {
    if (location.origin !== ${JSON.stringify(origin)}) return;
    const token = ${JSON.stringify(fixture.tokens)}[new URLSearchParams(location.search).get("__role")];
    if (token) sessionStorage.setItem("shinobi-way.web-session", token);
    else sessionStorage.removeItem("shinobi-way.web-session");
  })()`});

  const results = [];
  let navigation = 0;
  const selected = process.env.UI_CASES ? new RegExp(process.env.UI_CASES) : /./;
  const capture = process.env.UI_CAPTURE ? new RegExp(process.env.UI_CAPTURE) : null;
  const sizeGroups = process.env.UI_RELOAD === "1" ? widths.map((width) => [width]) : [widths];
  const resize = (width) => call("Emulation.setDeviceMetricsOverride", {
    width, height: width <= 768 ? 844 : 960, deviceScaleFactor: Number(process.env.UI_DPR || 1), mobile: width < 680,
  });
  for (const sizes of sizeGroups) {
    console.log(`Checking ${sizes.join(", ")}px`);
    for (const scenario of scenarios(fixture).filter(({name}) => selected.test(name))) {
      const {name, path, ready, role = "player", steps = []} = scenario;
      const url = new URL(path, origin);
      url.searchParams.set("__role", role);
      url.searchParams.set("__case", String(++navigation));
      let setupError;
      exceptions = [];
      failedRequests = [];
      const visible = (selector, enabled = false) => evaluate(`[...document.querySelectorAll(${JSON.stringify(selector)})].some(
        node => node.checkVisibility() && node.getBoundingClientRect().width > 0 && (!${enabled} || !node.disabled))`);
      try {
        await resize(sizes[0]);
        await call("Page.navigate", {url: url.href});
        await until(() => evaluate(`new URLSearchParams(location.search).get("__case") === "${navigation}"`),
          `Missing location ${path}`);
        await until(() => visible(ready), `Missing view ${ready}`);
        for (const step of steps) {
          if (step.click) {
            await until(() => visible(step.click, true), `Missing control ${step.click}`);
            await evaluate(`[...document.querySelectorAll(${JSON.stringify(step.click)})].find(
              node => node.checkVisibility() && !node.disabled).click()`);
          }
          if (step.key) {
            const key = {key: step.key, code: step.key, windowsVirtualKeyCode: step.key === "Escape" ? 27 : 0};
            await call("Input.dispatchKeyEvent", {type: "keyDown", ...key});
            await call("Input.dispatchKeyEvent", {type: "keyUp", ...key});
          }
          if (step.run) await evaluate(step.run);
          if (step.wait) await until(() => visible(step.wait), `Missing view ${step.wait}`);
          if (artifacts && step.capture && capture?.test(`${name}-${step.capture}`)) {
            await evaluate("document.fonts.ready.then(() => true)");
            const screenshot = await call("Page.captureScreenshot", {format: "png"});
            await writeFile(join(artifacts, `${sizes[0]}-${name}-${step.capture}.png`), Buffer.from(screenshot.data, "base64"));
          }
        }
        await evaluate("Promise.race([document.fonts.ready, new Promise(ready => setTimeout(ready, 2000))])");
      } catch (error) {
        setupError = error.message;
      }
      for (const width of sizes) {
        let controls = 0;
        const errors = [];
        try {
          if (setupError) throw new Error(setupError);
          await resize(width);
          await until(() => evaluate(`window.innerWidth === ${width}`), "Viewport did not resize");
          // Map markers are projected on the animation frame following ResizeObserver.
          await evaluate("new Promise(ready => requestAnimationFrame(() => requestAnimationFrame(ready)))");
          const layout = await evaluate(`(${inspectLayout})()`);
          controls = layout.controls;
          errors.push(...layout.errors);
        } catch (error) {
          errors.push(error.message);
        }
        errors.push(...exceptions, ...failedRequests);
        results.push({name, width, controls, errors});
        if (errors.length) {
          console.log(`FAIL ${width} ${name}\n  ${errors.join("\n  ")}`);
        }
        if (artifacts && (errors.length || capture?.test(name)) && (!setupError || width === sizes[0])) {
          const screenshot = await call("Page.captureScreenshot", {format: "png"});
          await writeFile(join(artifacts, `${width}-${name}.png`), Buffer.from(screenshot.data, "base64"));
        }
      }
    }
  }
  for (const width of widths) {
    const current = results.filter((result) => result.width === width);
    console.log(`${width}px: ${current.filter((result) => !result.errors.length).length}/${current.length} passed`);
  }
  return results;
}

async function run() {
  if (!browser) throw new Error("Set UI_BROWSER to the path to Chromium, Chrome or Edge.");
  if (artifacts) await mkdir(artifacts, {recursive: true});
  const externalPort = process.env.UI_FIXTURE_PORT;
  const port = externalPort === undefined ? await availablePort() : Number(externalPort);
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error("UI_FIXTURE_PORT must be a TCP port.");
  const origin = `http://127.0.0.1:${port}`;
  const profile = await mkdtemp(join(tmpdir(), "sw-mini-app-"));
  const fixture = externalPort === undefined ? spawn(python, ["-m", "tests.ui.mini_app_fixture", String(port)], {
    env: {
      ...process.env,
      PYTHONPATH: [resolve("src"), process.env.PYTHONPATH].filter(Boolean).join(delimiter),
      PYTHONUNBUFFERED: "1",
      PYTHONIOENCODING: "utf-8",
    },
    windowsHide: true, stdio: ["ignore", "pipe", "pipe"],
  }) : null;
  let logs = "";
  let launchError;
  fixture?.on("error", (error) => { launchError = error; });
  for (const stream of [fixture?.stdout, fixture?.stderr]) {
    stream?.on("data", (chunk) => { logs = (logs + chunk).slice(-6000); });
  }
  let browserSession;
  try {
    const data = await until(async () => {
      if (launchError) throw launchError;
      if (fixture && fixture.exitCode !== null) throw new Error("Fixture exited during startup");
      try {
        const response = await fetch(origin + "/__ui/fixture", {signal: AbortSignal.timeout(6000)});
        return response.ok ? response.json() : null;
      } catch {
        return null;
      }
    }, "Fixture took too long to start", 120000);
    browserSession = await startBrowser(profile);
    const results = await browse(browserSession.client, origin, data);
    if (artifacts) await writeFile(join(artifacts, "results.json"), JSON.stringify(results, null, 2));
    const failures = results.filter((result) => result.errors.length).length;
    console.log(`${results.length - failures}/${results.length} passed, ${results.reduce((total, result) => total + result.controls, 0)} rendered control checks`);
    if (failures && artifacts) await writeFile(join(artifacts, "fixture-tail.log"), logs);
    process.exitCode = results.length && !failures ? 0 : 1;
  } catch (error) {
    console.error(logs);
    throw error;
  } finally {
    if (browserSession) {
      const {client, chromium} = browserSession;
      const exited = chromium.exitCode === null ? once(chromium, "exit") : Promise.resolve();
      await Promise.race([client.call("Browser.close").catch(() => {}), delay(1000)]);
      client.close();
      await Promise.race([exited, delay(3000)]);
      if (chromium.exitCode === null) chromium.kill();
      await Promise.race([exited, delay(2000)]);
    }
    if (fixture?.exitCode === null) fixture.kill();
    await rm(profile, {recursive: true, force: true, maxRetries: 12, retryDelay: 250});
  }
}

await run();
