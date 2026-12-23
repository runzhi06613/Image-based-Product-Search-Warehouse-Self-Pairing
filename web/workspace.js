const modules = new Map([["/", "/workbench.js"], ["/similar", "/similar.js"], ["/warehouse", "/admin.js"]]);
const assets = new Set(["/shared.css", "/workbench.css", "/similar.css", "/admin.css"]);
const release = document.querySelector('meta[name="workspace-version"]')?.content;
const suffix = new URL(import.meta.url).search;
const header = document.querySelector(".workbar");
const notice = document.querySelector(".workspace-navigation-status");
const initial = document.querySelector("[data-workspace-view]");

if (initial && header && notice && release) startWorkspace();

function startWorkspace() {
  const routeFor = url => url.pathname.replace(/\/$/, "") || "/";
  let active = { element: initial, route: initial.dataset.workspaceView, title: document.title, scroll: 0 };
  const views = new Map([[active.route, active]]);
  const pages = new Map();
  const styles = new Map();
  const preloaded = new Set();
  let visit;
  let lastPush = -Infinity;

  initial.dataset.workspaceUrl = location.href;
  history.scrollRestoration = "manual";
  const greeting = header.querySelector("[data-time-greeting]");
  function greet() {
    const hour = new Date().getHours();
    const word = hour < 5 || hour >= 18 ? "晚上好" : hour < 11 ? "早上好" : "中午好";
    if (greeting.textContent !== word) greeting.textContent = word;
  }
  greet();
  setInterval(greet, 60_000);
  document.addEventListener("visibilitychange", greet);

  function status(message = "") {
    notice.textContent = message;
    notice.hidden = !message;
  }

  function stylesheet(href) {
    if (styles.has(href)) return styles.get(href);
    if ([...document.querySelectorAll('link[rel="stylesheet"]')].some(link => link.href === href)) return Promise.resolve();
    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.href = href;
    const loaded = new Promise((resolve, reject) => {
      link.addEventListener("load", resolve, { once: true });
      link.addEventListener("error", () => {
        styles.delete(href);
        link.remove();
        reject(new Error("样式读取失败"));
      }, { once: true });
      document.head.append(link);
    });
    styles.set(href, loaded);
    return loaded;
  }

  function readPage(route) {
    if (pages.has(route)) return pages.get(route);
    const controller = new AbortController();
    const entry = { controller };
    entry.promise = fetch(route, { signal: controller.signal }).then(async response => {
      if (!response.ok || response.redirected) throw new Error("页面读取失败");
      const html = new DOMParser().parseFromString(await response.text(), "text/html");
      const element = html.querySelector(`[data-workspace-view="${route}"]`);
      if (html.querySelector('meta[name="workspace-version"]')?.content !== release || !element) {
        return { changed: true };
      }
      const hrefs = [...html.querySelectorAll('link[rel="stylesheet"][href]')]
        .map(link => new URL(link.getAttribute("href"), location.origin))
        .filter(url => url.origin === location.origin && assets.has(url.pathname)).map(url => url.href);
      return { element, hrefs, title: html.title };
    }).catch(error => {
      if (pages.get(route) === entry) pages.delete(route);
      throw error;
    });
    pages.set(route, entry);
    return entry;
  }

  function cancel(keepRoute) {
    if (!visit) return;
    clearTimeout(visit.timer);
    if (visit.route !== keepRoute && pages.has(visit.route)) {
      pages.get(visit.route).controller.abort();
      pages.delete(visit.route);
    }
    visit = null;
  }

  async function loadView(route, url, ticket) {
    const page = await readPage(route).promise;
    if (ticket !== visit || page.changed) return page;
    await Promise.all(page.hrefs.map(stylesheet));
    if (ticket !== visit) return null;
    const element = document.importNode(page.element, true);
    element.hidden = true;
    element.dataset.workspaceUrl = url.href;
    document.body.insertBefore(element, document.querySelector("#toast"));
    const view = { element, route, title: page.title, scroll: 0 };
    views.set(route, view);
    void import(modules.get(route) + suffix).catch(() => {
      views.delete(route);
      element.remove();
      if (view === active) location.assign(url.href);
    });
    return view;
  }

  function show(view, url, restore) {
    if (!restore) {
      history.pushState(null, "", url);
      lastPush = performance.now();
    }
    if (view !== active) {
      for (const dialog of document.querySelectorAll("dialog[open]")) dialog.close();
      active.scroll = window.scrollY;
      active.element.hidden = true;
    }
    view.element.hidden = false;
    active = view;
    document.title = view.title;
    for (const link of header.querySelectorAll("[data-workspace-nav] a")) {
      if (routeFor(new URL(link.href)) === view.route) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    }
    window.scrollTo(0, view.scroll);
    if (!restore) {
      const heading = view.element.querySelector("main h1");
      if (heading) {
        heading.setAttribute("tabindex", "-1");
        heading.focus({ preventScroll: true });
      }
    }
    status();
  }

  async function go(url, restore = false) {
    const route = routeFor(url);
    if (!restore && route === "/similar" && !url.search && active.route === "/" && active.element.dataset.referenceSearch) {
      cancel(route);
      location.assign(new URL(active.element.dataset.referenceSearch, location.origin).href);
      return;
    }
    if (visit?.route === route && !restore) return;
    cancel(route);
    if (!restore) active.element.dataset.workspaceUrl = location.href;
    if (route === active.route && !restore) { status(); return; }
    const existing = views.get(route);
    if (!restore && existing) url = new URL(existing.element.dataset.workspaceUrl);
    if (!modules.has(route) || (restore && (url.search || url.hash) && url.href !== existing?.element.dataset.workspaceUrl)) {
      location.replace(url.href);
      return;
    }
    const ticket = { route, timer: setTimeout(() => status("正在打开页面…"), 180) };
    visit = ticket;
    try {
      const view = existing || await loadView(route, url, ticket);
      if (ticket !== visit) return;
      if (view.changed) { location.assign(url.href); return; }
      const delay = 105 - (performance.now() - lastPush);
      if (!restore && delay > 0) await new Promise(resolve => setTimeout(resolve, delay));
      if (ticket !== visit) return;
      show(view, url, restore);
    } catch {
      if (ticket === visit) {
        if (restore) location.replace(url.href);
        else status("暂时无法打开，请重新点击导航。");
      }
    } finally {
      if (ticket === visit) cancel(route);
    }
  }

  function navLink(target) {
    return target.closest?.("[data-workspace-nav] a, a[data-workspace-link]");
  }

  header.addEventListener("click", event => {
    const link = navLink(event.target);
    if (!link || event.defaultPrevented || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    void go(new URL(link.href));
  });
  const prefetch = event => {
    const link = navLink(event.target);
    if (!link || navigator.connection?.saveData || navigator.connection?.effectiveType?.endsWith("2g")) return;
    const route = routeFor(new URL(link.href));
    if (!modules.has(route) || views.has(route)) return;
    if (!preloaded.has(route)) {
      const module = document.createElement("link");
      module.rel = "modulepreload";
      module.href = modules.get(route) + suffix;
      document.head.append(module);
      preloaded.add(route);
    }
    void readPage(route).promise.catch(() => {});
  };
  header.addEventListener("mouseover", prefetch);
  header.addEventListener("focusin", prefetch);
  window.addEventListener("popstate", () => { void go(new URL(location.href), true); });
}
