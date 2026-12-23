export const one = (selector, root = document) => root.querySelector(selector);
export const many = (selector, root = document) => [...root.querySelectorAll(selector)];
export const esc = (value = "") => String(value ?? "").replace(/[&<>"']/g, character => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
})[character]);
export const number = value => Number(value || 0).toLocaleString("zh-CN");

export async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: options.headers ?? (options.body ? { "Content-Type": "application/json" } : {}),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) throw Object.assign(new Error(data?.error || "请求失败，请重试。"), { status: response.status });
  return data;
}

export function send(path, method, value) {
  return api(path, { method, body: JSON.stringify(value) });
}

export function sourcingLinks(entry) {
  if (!entry) return "";
  const links = (entry.items || []).filter(item => /^https:\/\/detail\.1688\.com\/offer\/\d+\.html$/.test(item.url));
  if (links.length) return `<ul class="sourcing-links">${links.map(item => {
    const preview = /^data:image\/webp;base64,[A-Za-z0-9+/=]+$/.test(item.preview || "");
    return `<li class="${preview ? "sourcing-link-photo" : ""}">
      ${preview ? `<img src="${esc(item.preview)}" alt="1688 商品图" width="76" height="76" loading="lazy" decoding="async">` : ""}
      <div><a href="${esc(item.url)}" target="_blank" rel="noopener noreferrer">${esc(item.title)} ↗</a>
      ${item.verification ? `<small>${esc(item.verification)}</small>` : ""}
      <small>${esc([item.supplier, ...(item.variants || [])].filter(Boolean).join(" · "))}</small></div></li>`;
  }).join("")}</ul>`;
  const status = {pending: entry.visual ? "正在比对 1688 商品图…" : "正在查找 1688 候选…",
    empty: entry.visual ? "暂无通过图片核对的 1688 商品候选。" : "1688 暂无可核对的候选。",
    unavailable: "1688 自动搜品暂不可用。", busy: "1688 搜品任务较多，可稍后重试。",
    expired: "本次外部查询已结束，可重新查询。"}[entry.status] || "";
  const manual = (!entry.visual || entry.allowManual) && /^https:\/\/s\.1688\.com\/selloffer\/offer_search\.htm\?keywords=/.test(entry.searchUrl || "");
  return `<p class="small sourcing-status" role="status">${esc(status)}${manual && entry.status !== "pending" ?
    ` <a href="${esc(entry.searchUrl)}" target="_blank" rel="noopener noreferrer">去 1688 搜索 ↗</a>` : ""}</p>`;
}

export function updateSourcing(root, job) {
  for (const panel of many("[data-sourcing-result]", root)) {
    const entry = job?.entries[panel.dataset.sourcingResult];
    const markup = sourcingLinks(entry);
    const state = JSON.stringify(entry || null);
    if (panel.dataset.sourcingState !== state) {
      panel.dataset.sourcingState = state;
      panel.innerHTML = markup;
    }
  }
}

export async function followSourcing(job, current, update) {
  if (!job?.id) return;
  const deadline = Date.now() + Math.min(580_000, Math.max(150_000, Object.keys(job.entries || {}).length * 55_000));
  let failures = 0;
  while (current() && Object.values(job.entries).some(entry => entry.status === "pending")) {
    await new Promise(resolve => setTimeout(resolve, 2100));
    if (!current()) return;
    try {
      if (Date.now() > deadline) throw Object.assign(new Error(), {status: 404});
      job = await api(`/api/workbench/sourcing/${job.id}`);
      failures = 0;
    } catch (error) {
      if (error.status !== 404 && ++failures < 3) continue;
      for (const entry of Object.values(job.entries)) {
        if (entry.status === "pending") entry.status = error.status === 404 ? "expired" : "unavailable";
      }
    }
    if (current()) update(job);
  }
}

export function media(name) {
  return /^(item|spec)-[0-9a-f]{24}\.(jpe?g|png|webp)$/.test(name || "") ? `/media/${name}` : "";
}

const sourceOnly = new Set();

export function photoURL(name) {
  const path = sourceOnly.has(name) ? "" : media(name);
  return path.replace("/media/item-", "/photo/item-");
}

export function photo(name, alt = "", lazy = true) {
  const path = photoURL(name);
  return path ? `<img ${lazy ? 'loading="lazy"' : ""} decoding="async" src="${path}" alt="${esc(alt)}">`
    : '<span class="image-unavailable">图片待补</span>';
}

export function zoomable(name, label, classes = "", lazy = false) {
  if (!photoURL(name)) return `<div class="photo ${classes}">${photo(name, label)}</div>`;
  return `<button type="button" class="photo photo-zoom control ${classes}" data-view-photo="${esc(name)}" data-photo-label="${esc(label)}" aria-label="放大查看 ${esc(label)}">${photo(name, label, lazy)}<span aria-hidden="true" class="photo-zoom-label"><span class="icon-search"></span>放大</span></button>`;
}

export const option = (value, label, selected) => `<option value="${esc(value)}"${value === selected ? " selected" : ""}>${esc(label)}</option>`;

export function pagination(container, page, limit, total) {
  const last = Math.ceil(total / limit);
  if (last <= 1) { container.innerHTML = ""; return; }
  const pages = [...new Set([1, page - 1, page, page + 1, last].filter(index => index >= 1 && index <= last))].sort((a, b) => a - b);
  let previous = 0;
  const list = pages.map(index => {
    const gap = index - previous > 1 ? '<span aria-hidden="true">…</span>' : "";
    previous = index;
    return `${gap}<button class="page-button numeric" data-page="${index}" ${index === page ? 'aria-current="page"' : ""}>${index}</button>`;
  });
  container.innerHTML = `<button class="page-button" data-page="${page - 1}" ${page <= 1 ? "disabled" : ""} aria-label="上一页">‹</button>
    ${list.join("")}<button class="page-button" data-page="${page + 1}" ${page >= last ? "disabled" : ""} aria-label="下一页">›</button>`;
}

export function setButtonProgress(button, label = "") {
  const idle = one(".button-idle", button);
  if (!label) {
    if (idle) button.replaceChildren(...idle.childNodes);
    button.removeAttribute("aria-busy");
    return;
  }
  if (idle) {
    one(".button-progress", button).textContent = label;
    return;
  }
  const content = document.createElement("span");
  content.className = "button-idle";
  content.setAttribute("aria-hidden", "true");
  content.append(...button.childNodes);
  const progress = document.createElement("span");
  progress.className = "button-progress";
  progress.textContent = label;
  button.append(content, progress);
  button.setAttribute("aria-busy", "true");
}

let toastTimer;
export function toast(message, tone = "success") {
  const slot = one("#toast");
  slot.dataset.tone = tone;
  slot.textContent = message;
  window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => { slot.textContent = ""; }, 3500);
}

export function closeOnBackdrop(dialog) {
  dialog.addEventListener("click", event => {
    if (event.target === dialog) {
      const position = dialog.getBoundingClientRect();
      if (event.clientX < position.left || event.clientX >= position.right || event.clientY < position.top || event.clientY >= position.bottom) {
        dialog.close();
      }
    }
  });
}

document.addEventListener("error", event => {
  const image = event.target;
  if (!image.matches?.(".photo img")) return;
  const fallback = document.createElement("span");
  fallback.className = "image-unavailable";
  fallback.textContent = "图片待补";
  image.replaceWith(fallback);
}, true);

let viewer;

export function openPhoto(name, label) {
  const path = photoURL(name);
  if (!path) return;
  if (!viewer) {
    viewer = document.createElement("dialog");
    viewer.className = "dialog photo-viewer";
    viewer.setAttribute("aria-labelledby", "photo-viewer-heading");
    viewer.innerHTML = `<header class="dialog-header"><div><h2 id="photo-viewer-heading"></h2><p class="numeric" data-resolution></p></div>
      <button type="button" class="close" data-photo-close aria-label="关闭大图">×</button></header>
      <div class="viewer-stage" data-level="1" aria-label="图片区域" tabindex="0"><img alt=""></div>
      <div class="viewer-tools" aria-label="图片缩放">
        <button type="button" class="button" data-zoom-step="-1" aria-label="缩小">−</button>
        <button type="button" class="button numeric" data-zoom-reset aria-label="重置缩放">100%</button>
        <button type="button" class="button" data-zoom-step="1" aria-label="放大">+</button></div>`;
    document.body.append(viewer);
    closeOnBackdrop(viewer);
    const stage = one(".viewer-stage", viewer);
    viewer.addEventListener("click", event => {
      const button = event.target.closest("button");
      if (button?.hasAttribute("data-photo-close")) viewer.close();
      if (button?.hasAttribute("data-zoom-reset")) viewerZoom(1);
      if (button?.dataset.zoomStep) viewerZoom(Number(stage.dataset.level) + Number(button.dataset.zoomStep));
      if (event.target.matches(".viewer-stage img")) viewerZoom(Number(stage.dataset.level) === 1 ? 2 : 1);
    });
    stage.addEventListener("keydown", event => {
      if (event.key === "+" || event.key === "=") viewerZoom(Number(stage.dataset.level) + 1);
      if (event.key === "-") viewerZoom(Number(stage.dataset.level) - 1);
    });
  }
  const image = one("img", viewer);
  const resolution = one("[data-resolution]", viewer);
  one("h2", viewer).textContent = label;
  resolution.textContent = "正在读取图册图片";
  image.onload = () => { resolution.textContent = `${number(image.naturalWidth)} × ${number(image.naturalHeight)} 像素`; };
  image.onerror = () => { resolution.textContent = "图册图片暂时无法读取"; };
  image.alt = label;
  image.src = path;
  viewerZoom(1);
  if (!viewer.open) viewer.showModal();
}

function viewerZoom(requested) {
  const stage = one(".viewer-stage", viewer);
  const level = Math.min(4, Math.max(1, requested));
  stage.dataset.level = String(level);
  one("[data-zoom-reset]", viewer).textContent = `${100 * level}%`;
  one('[data-zoom-step="-1"]', viewer).disabled = level === 1;
  one('[data-zoom-step="1"]', viewer).disabled = level === 4;
  if (level === 1) stage.scrollTo(0, 0);
}

document.addEventListener("click", event => {
  const button = event.target.closest?.("[data-view-photo]");
  if (button) openPhoto(button.dataset.viewPhoto, button.dataset.photoLabel || "图册大图");
});
