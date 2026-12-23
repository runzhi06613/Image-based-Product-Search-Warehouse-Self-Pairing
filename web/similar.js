import { api, closeOnBackdrop, esc, one, option, send, setButtonProgress, updateSourcing, zoomable } from "./shared.js";

const view = one('[data-workspace-view="/similar"]');
const entryURL = new URL(view.dataset.workspaceUrl || location.href);
const get = selector => one(selector, view);
const endpoint = "/api/workbench/similar/batches";
const idPattern = /^[0-9a-f]{32}$/;
const maxPhotos = 6;
const form = get("#similar-form");
const input = get("#similar-file");
const dropzone = get("#similar-dropzone");
const preview = get("#similar-reference");
const frame = get("#similar-image-frame");
const border = get("#similar-box");
const markers = get("#similar-markers");
const cropButton = get("#similar-crop");
const focusButton = get("#similar-focus");
const regionNote = get("#similar-region-note");
const warehouse = get("#similar-warehouse");
const material = get("#similar-material");
const category = get("#similar-category");
const submit = get("#similar-submit");
const status = get("#similar-status");
const errorText = get("#similar-error");
const results = get("#similar-results");
const grid = get("#similar-grid");
const details = get("#similar-details");
const refinementDialog = get("#similar-refinement");
const refinementForm = get("#similar-refinement-form");
const refinementError = get("#similar-refinement-error");
const refinementSubmit = one('button[type="submit"]', refinementForm);
const historyDialog = get("#similar-history");
const photoStrip = get("#similar-photos");
const imageTypes = new Set(["image/jpeg", "image/png", "image/webp"]);
const imageExtensions = { jpg: "image/jpeg", jpeg: "image/jpeg", png: "image/png", webp: "image/webp" };
const statusNames = {
  draft: "待查询", waiting: "待上传", uploading: "上传中", uploadError: "上传失败",
  queued: "排队中", searching: "识别并搜款中", sourcing: "查询 1688 中", ready: "已完成", failed: "查询失败",
};

let photos = [];
let selected = 0;
let batchId = "";
let batchFilters;
let timer;
let pollingEpoch;
let loading = false;
let epoch = 0;
let settings;
let drawing;
let cropFrame = 0;
let rendered;
let historyCursor;
let refinementContext;

const active = () => photos[selected];
const filters = () => ({ warehouse: warehouse.value, category: category.value, material_group: material.value });
const photoUrl = (id, index, thumb = false) => `${endpoint}/${id}/${index}/image${thumb ? "?size=thumb" : ""}`;
const pendingRefinements = photo => Object.values(photo?.refinements || {}).filter(job => job.status === "pending").length;
const pending = photo => ["queued", "searching", "sourcing"].includes(photo.status) || pendingRefinements(photo) > 0;
const refinementLabel = (field, value) => field === "color" && value !== "透明" ? value + "色" : value;

function message(element, text = "") {
  if (element.textContent !== text) element.textContent = text;
  element.hidden = !text;
}

function sync() {
  const photo = active();
  const count = photos.length;
  submit.disabled = !settings?.available || !count || loading || Boolean(drawing)
    || photos.some(item => !item.file && !item.source);
  get("#similar-new").hidden = !count;
  get("#similar-new").disabled = loading;
  get("#similar-add").disabled = loading || count >= maxPhotos;
  get("#similar-remove").disabled = loading;
  get("#similar-remove").hidden = !photo;
  get("#similar-history-open").disabled = loading;
  get("#similar-retry").hidden = !photo || !["failed", "uploadError"].includes(photo.status);
  get("#similar-retry").disabled = loading;
  get("#similar-recheck").hidden = photo?.status !== "ready";
  get("#similar-recheck").disabled = loading || pendingRefinements(photo) > 0;
  cropButton.disabled = loading || !photo?.url;
  get("#similar-reset").disabled = loading;
  get("#similar-photo-picker").hidden = !count;
  get("#similar-upload").hidden = Boolean(count);
  get("#similar-preview").hidden = !count;
  get("#similar-photo-count").textContent = `${count} / ${maxPhotos} 张`;
  if (batchId) {
    const finished = photos.filter(item => item.status === "ready").length;
    const external = photos.reduce((sum, item) => sum + (item.sourcingPending || 0), 0);
    const refining = photos.reduce((sum, item) => sum + pendingRefinements(item), 0);
    const analyzing = photos.filter(item => item.status === "searching").length;
    const uploading = photos.filter(item => item.status === "uploading").length;
    const progress = external
      ? `仓库已查 ${finished + photos.filter(item => item.status === "sourcing").length} / ${count} 张`
      : `已完成 ${finished} / ${count} 张`;
    message(status, [progress, uploading && `${uploading} 张上传中`, analyzing && `${analyzing} 张分析中`,
      external && `${external} 件查询 1688 中`, refining && `${refining} 件正在重搜`].filter(Boolean).join(" · "));
  }
  message(get("#similar-photo-status"), photo && ["queued", "searching", "sourcing", "uploading"].includes(photo.status) ?
    `第 ${selected + 1} 张 · ${statusNames[photo.status]}` : "");
}

function positionBox(element, box) {
  const [left, top, right, bottom] = box;
  Object.assign(element.style, { left: `${left / 10}%`, top: `${top / 10}%`,
    width: `${(right - left) / 10}%`, height: `${(bottom - top) / 10}%` });
}

function showSelection(box = active()?.box) {
  border.hidden = !box;
  get("#similar-reset").hidden = !active()?.box;
  if (box) positionBox(border, box);
}

function cropping(enabled) {
  cropButton.setAttribute("aria-pressed", String(enabled));
  frame.toggleAttribute("data-cropping", enabled);
  get("#similar-crop-hint").hidden = !enabled;
  regionNote.hidden = enabled || markers.hidden;
}

function clearResult() {
  if (!results.hidden) grid.replaceChildren();
  rendered = undefined;
  results.hidden = true;
  markers.hidden = true;
  markers.replaceChildren();
  frame.removeAttribute("data-selectable");
  message(regionNote);
  focusButton.hidden = true;
}

function paintStrip() {
  while (photoStrip.children.length > photos.length) photoStrip.lastElementChild.remove();
  photos.forEach((photo, index) => {
    let tile = photoStrip.children[index];
    if (!tile) {
      tile = document.createElement("button");
      tile.type = "button";
      tile.className = "similar-photo-tab";
      tile.dataset.photoIndex = index;
      tile.innerHTML = '<img alt="" loading="lazy"><span><strong></strong><small></small></span>';
      photoStrip.append(tile);
    }
    const thumbnail = one("img", tile);
    const url = photo.thumb || photo.url;
    thumbnail.hidden = !url;
    if (url && thumbnail.getAttribute("src") !== url) thumbnail.src = url;
    tile.setAttribute("aria-pressed", String(index === selected));
    tile.title = photo.name;
    one("strong", tile).textContent = `照片 ${index + 1}`;
    one("small", tile).textContent = photo.groupCount || photo.status === "ready"
      ? `${photo.groupCount} 件${photo.status === "sourcing" ? " · 查 1688 中" : ""}` : statusNames[photo.status];
  });
}

function paint() {
  paintStrip();
  const photo = active();
  preview.hidden = !photo?.url;
  if (photo?.url && preview.getAttribute("src") !== photo.url) preview.src = photo.url;
  if (!photo?.url) preview.removeAttribute("src");
  get("#similar-filename").textContent = photo ? `照片 ${selected + 1} · ${photo.name}` : "";
  showSelection();
  sync();
  if (!photo || !["ready", "sourcing"].includes(photo.status)) clearResult();
}

function selectPhoto(index) {
  if (!photos[index] || index === selected) return;
  drawing = undefined;
  cropping(false);
  clearResult();
  selected = index;
  message(errorText, active().error);
  paint();
  if (active().result) showResult(active());
  void fetchResult();
}

function stopPolling() {
  clearTimeout(timer);
  epoch += 1;
}

function draft(keep = true) {
  stopPolling();
  if (!keep) {
    for (const photo of photos) if (photo.local) URL.revokeObjectURL(photo.local);
    photos = [];
    selected = 0;
  } else {
    const current = active();
    photos = photos.filter(photo => photo.file || photo.source).map(photo =>
      ({ ...photo, status: "draft", error: "", groupCount: 0, sourcingPending: 0, revision: 0,
        result: undefined, resultRevision: undefined, fetching: false, focusedGroup: undefined, refinements: undefined }));
    selected = Math.max(0, photos.findIndex(photo => photo.url === current?.url));
  }
  batchId = "";
  batchFilters = undefined;
  clearResult();
  message(status);
  message(errorText);
}

function addFiles(files) {
  if (!files.length || loading) return;
  const limit = settings?.maxBytes ?? 10 * 1024 * 1024;
  const available = maxPhotos - photos.length;
  const received = [];
  let invalid = false;
  for (const file of files) {
    const type = file.type || imageExtensions[file.name.split(".").pop()?.toLowerCase()];
    if (!imageTypes.has(type) || !file.size || file.size > limit) {
      invalid = true;
      continue;
    }
    received.push({ file, type, name: file.name || "餐具照片" });
  }
  const added = received.slice(0, available);
  if (added.length) {
    draft();
    selected = photos.length;
    for (const photo of added) {
      photo.url = photo.local = URL.createObjectURL(photo.file);
      photos.push({ ...photo, status: "draft" });
    }
    cropping(false);
    paint();
  }
  message(errorText, invalid ? "有照片未添加。请选择 10 MB 以内的 JPG、PNG 或 WebP。"
    : received.length > available ? "一批最多添加 6 张照片。" : "");
}

get("#similar-pick").addEventListener("click", () => input.click());
get("#similar-add").addEventListener("click", () => input.click());
get("#similar-new").addEventListener("click", () => {
  draft(false);
  cropping(false);
  paint();
  get("#similar-pick").focus();
});
get("#similar-remove").addEventListener("click", () => {
  if (!active()) return;
  draft();
  const [removed] = photos.splice(selected, 1);
  if (removed?.local) URL.revokeObjectURL(removed.local);
  selected = Math.max(0, Math.min(selected, photos.length - 1));
  cropping(false);
  paint();
});
photoStrip.addEventListener("click", event => {
  const button = event.target.closest("[data-photo-index]");
  if (button) selectPhoto(Number(button.dataset.photoIndex));
});
input.addEventListener("change", () => {
  addFiles([...input.files]);
  input.value = "";
});
dropzone.addEventListener("dragover", event => {
  if (!event.dataTransfer?.types.includes("Files")) return;
  event.preventDefault();
  dropzone.setAttribute("data-dragging", "");
});
dropzone.addEventListener("dragleave", event => {
  if (!dropzone.contains(event.relatedTarget)) dropzone.removeAttribute("data-dragging");
});
dropzone.addEventListener("drop", event => {
  event.preventDefault();
  dropzone.removeAttribute("data-dragging");
  addFiles([...(event.dataTransfer?.files || [])]);
});
document.addEventListener("paste", event => {
  if (!view.isConnected || view.hidden || details.open || historyDialog.open) return;
  const files = [...(event.clipboardData?.files || [])].filter(item => imageTypes.has(item.type));
  if (files.length) {
    event.preventDefault();
    addFiles(files);
  }
});
preview.addEventListener("error", () => message(errorText, "照片暂时无法预览，可重新选择。"));

cropButton.addEventListener("click", () => cropping(!frame.hasAttribute("data-cropping")));
get("#similar-reset").addEventListener("click", () => {
  draft();
  if (active()) active().box = null;
  cropping(false);
  paint();
});

function position(event, area = drawing.area) {
  const scale = value => Math.round(Math.min(1000, Math.max(0, 1000 * value)));
  return [scale((event.clientX - area.left) / area.width), scale((event.clientY - area.top) / area.height)];
}

function drawBox(event) {
  const [left, top] = drawing.start;
  const [right, bottom] = position(event);
  return [Math.min(left, right), Math.min(top, bottom), Math.max(left, right), Math.max(top, bottom)];
}

frame.addEventListener("pointerdown", event => {
  if (loading || !frame.hasAttribute("data-cropping") || !event.isPrimary || event.button !== 0 || !preview.naturalWidth) return;
  frame.setPointerCapture(event.pointerId);
  drawing = { area: preview.getBoundingClientRect(), pointer: event.pointerId };
  drawing.start = position(event);
  showSelection([...drawing.start, ...drawing.start]);
  sync();
});
frame.addEventListener("pointermove", event => {
  if (drawing?.pointer !== event.pointerId) return;
  drawing.box = drawBox(event);
  if (!cropFrame) cropFrame = requestAnimationFrame(() => {
    cropFrame = 0;
    if (drawing?.box) showSelection(drawing.box);
  });
});
frame.addEventListener("pointerup", event => {
  if (drawing?.pointer !== event.pointerId) return;
  const box = drawBox(event);
  drawing = undefined;
  const width = box[2] - box[0];
  const height = box[3] - box[1];
  if (Math.min(width, height) >= 14 && Math.max(width, height) >= 38) {
    draft();
    active().box = box;
    cropping(false);
    message(status, `第 ${selected + 1} 张已框选。下次查询这张照片时，按框内的餐具搜款。`);
  } else {
    message(errorText, "框选范围太小，请重新框选餐具。");
  }
  paint();
});
frame.addEventListener("lostpointercapture", () => {
  if (!drawing) return;
  drawing = undefined;
  showSelection();
  sync();
});

function specificationNumber(spec) {
  return spec?.sku || (spec?.internal_code ? `自编编号 ${spec.internal_code}` : "货号待核");
}

function quickSpec(item) {
  const spec = item.variants[0];
  return `<p class="similar-card-spec small muted"><strong>${esc(specificationNumber(spec))}</strong>
    ${spec?.dimensions ? `<span>${esc(spec.dimensions)}</span>` : '<span>尺寸待核</span>'}
    ${spec?.sku && spec.dimensions && !spec.verified ? '<span class="tag gray">资料待核</span>' : ""}</p>`;
}

function productCard(item, index, groupIndex) {
  return `<article class="work-panel similar-card">
    ${zoomable(item.photo, `${item.warehouse} ${item.title}`, "", groupIndex > 0 || index >= 4)}
    <div class="similar-card-body">
      <span class="tag${item.match === "original" ? "" : " gray"}">${item.match === "original" ? "同图匹配" : item.match === "approximate" ? "外观参考 · 需核对" : "近似款"}</span>
      <h3>${esc(item.title)}</h3><p class="small muted">${esc([item.material_group, item.warehouse, item.series].filter(Boolean).join(" · "))}</p>
      ${quickSpec(item)}
      ${item.matchedDetails?.length ? `<p class="small muted">${esc(item.matchedDetails.join(" · "))}</p>` : ""}
      ${!item.strongMatch && item.differences?.length ? `<p class="small muted">${esc(item.differences.join("、"))}有差异</p>` : ""}
      <button type="button" class="text-button" data-similar-detail="${index}" aria-label="查看规格 ${esc(item.title)}">查看规格</button>
    </div></article>`;
}

function groupContent(group, index) {
  const applied = Object.entries(group.refinement || {}).map(([field, value]) => refinementLabel(field, value));
  return `${group.evidence ? `<p class="small muted">${applied.length ? "原图识别 · " : ""}${esc(group.evidence)}</p>` : ""}
    ${applied.length ? `<p class="small" data-refinement-criteria>补充条件 · ${esc(applied.join(" · "))}</p>` : ""}
    ${group.items.length ? `<div class="similar-grid">${group.items.map((item, i) => productCard(item, i, index)).join("")}</div>`
      : `<div class="work-panel empty">${applied.length ? "仓库暂无符合补充条件的近似款。" : "所选仓库范围暂无相近款式。"}</div>`}
    ${group.sourcingKey ? `<section class="sourcing-panel glass-surface"><h4>1688 外观近似款</h4>
      <div data-sourcing-result="${esc(group.sourcingKey)}"></div></section>` : ""}`;
}

function groupCount(data) {
  const count = data.candidateCount ?? data.items?.length ?? 0;
  const searched = data.groups.length === 1 && !hasRegion(data.groups[0]) ? "整图查询" : `${data.groups.length} 件参考餐具`;
  get("#similar-count").textContent = `${searched} · ${count} 款仓库候选`;
}

function syncRefinements(photo) {
  for (const [index, group] of photo.result.groups.entries()) {
    const section = get(`#similar-group-${index}`);
    const version = group.refinementVersion || "";
    if (section.dataset.refinementVersion !== version) {
      one("[data-group-content]", section).innerHTML = groupContent(group, index);
      section.dataset.refinementVersion = version;
    }
    const job = photo.refinements?.[group.groupIndex];
    const button = one("[data-refine-group]", section);
    const running = job?.status === "pending";
    button.disabled = running || !settings?.available;
    button.textContent = running ? "重搜中…" : "单件重搜";
    const notice = one("[data-refinement-status]", section);
    notice.classList.toggle("similar-refinement-error", job?.status === "failed");
    message(notice, running ? "正在重新比对仓库款式…" : job?.error);
  }
  groupCount(photo.result);
}

function render(photo) {
  const data = photo.result;
  const groups = data.groups || [];
  const exact = groups.some(group => group.items.some(item => item.match === "original"));
  focusButton.hidden = !groups[0]?.primary;
  focusButton.textContent = "查看主体结果";
  message(get("#similar-match-note"), data.message || (exact ? "同图匹配已排在前面。" : ""));
  markers.replaceChildren();
  groups.forEach((group, index) => {
    if (!hasRegion(group)) return;
    const outline = document.createElement("div");
    outline.className = "similar-marker" + (group.primary ? " similar-marker-primary" : "");
    positionBox(outline, group.box);
    const number = document.createElement("button");
    number.type = "button";
    number.className = "similar-marker-number";
    number.dataset.similarGroup = index;
    number.setAttribute("aria-label", `查看${group.primary ? "画面主体" : "餐具"} ${index + 1} ${group.label}`);
    number.setAttribute("aria-controls", `similar-group-${index}`);
    number.setAttribute("aria-pressed", "false");
    number.textContent = index + 1;
    outline.append(number);
    markers.append(outline);
  });
  markers.hidden = !markers.childElementCount;
  frame.toggleAttribute("data-selectable", !markers.hidden);
  message(regionNote, markers.hidden ? "" : "点击图中餐具或编号，将结果显示在下方第一组。");
  grid.innerHTML = groups.length ? groups.map((group,index) => `<section class="similar-group${group.primary ? " similar-primary" : ""}" id="similar-group-${index}" data-result-group="${index}" data-refinement-version="${esc(group.refinementVersion || "")}" tabindex="-1">
    <div class="similar-group-heading"><span class="similar-group-index" aria-hidden="true">${index+1}</span>
    <h3>${esc(group.label)}</h3>${group.primary ? '<span class="similar-primary-label">画面主体</span>'
      : group.supplemental ? '<span class="tag gray">补查识别</span>' : ""}
      <button type="button" class="button compact similar-refinement-open" data-refine-group="${index}">单件重搜</button></div>
    <p class="small muted" role="status" data-refinement-status hidden></p>
    <div data-group-content>${groupContent(group, index)}</div></section>`).join("")
    : '<div class="work-panel empty">可以框选单件餐具、调整查询范围或换一张照片。</div>';
  results.hidden = false;
  syncRefinements(photo);
  updateSourcing(grid, data.sourcing);
  if (photo.focusedGroup !== undefined) prioritizeGroup(photo, photo.focusedGroup);
  if (frame.hasAttribute("data-cropping")) regionNote.hidden = true;
}

function hasRegion(group) {
  return group.box?.length === 4 && (group.role || group.box.join(",") !== "0,0,1000,1000");
}

function prioritizeGroup(photo, index) {
  const target = get(`#similar-group-${index}`);
  const group = photo.result.groups[index];
  if (!target || !group) return;
  const previous = one("[data-inspecting]", grid);
  if (previous && previous !== target) {
    previous.removeAttribute("data-inspecting");
    const next = get(`#similar-group-${Number(previous.dataset.resultGroup) + 1}`);
    grid.insertBefore(previous, next);
  }
  if (target !== grid.firstElementChild) grid.prepend(target);
  target.setAttribute("data-inspecting", "");
  photo.focusedGroup = index;
  for (const button of markers.querySelectorAll("[data-similar-group]")) {
    button.setAttribute("aria-pressed", String(Number(button.dataset.similarGroup) === index));
  }
  message(regionNote, `当前查看 ${index + 1} 号 · ${group.label}`);
  focusButton.hidden = false;
  focusButton.textContent = group.primary ? "查看主体结果" : "查看当前结果";
  return target;
}

function groupAtPoint(event, groups) {
  const [x, y] = position(event, preview.getBoundingClientRect());
  let smallest = Infinity;
  let selectedGroup;
  groups.forEach((group, index) => {
    if (!hasRegion(group)) return;
    const [left, top, right, bottom] = group.box;
    const area = (right - left) * (bottom - top);
    if (x >= left && x <= right && y >= top && y <= bottom && area < smallest) {
      selectedGroup = index;
      smallest = area;
    }
  });
  return selectedGroup;
}

function scrollToGroup(index) {
  const target = get(`#similar-group-${index}`);
  target?.focus({preventScroll:true});
  target?.scrollIntoView({block:"start"});
}

focusButton.addEventListener("click", () => scrollToGroup(active()?.focusedGroup ?? 0));
frame.addEventListener("click", event => {
  const photo = active();
  if (results.hidden || frame.hasAttribute("data-cropping") || !photo?.result) return;
  const marker = event.target.closest("[data-similar-group]");
  const index = marker ? Number(marker.dataset.similarGroup) : groupAtPoint(event, photo.result.groups);
  if (index === undefined) return;
  const target = prioritizeGroup(photo, index);
  if (marker) scrollToGroup(index);
  else target?.firstElementChild?.scrollIntoView({block:"nearest"});
});
grid.addEventListener("click", event => {
  const refine = event.target.closest("[data-refine-group]");
  if (refine) {
    openRefinement(Number(refine.dataset.refineGroup));
    return;
  }
  const button = event.target.closest("[data-similar-detail]");
  if (!button) return;
  const index = Number(button.closest("[data-result-group]").dataset.resultGroup);
  const item = active()?.result?.groups[index]?.items[Number(button.dataset.similarDetail)];
  if (!item) return;
  get("#similar-details-title").textContent = item.title;
  get("#similar-details-meta").textContent = [item.material_group, item.warehouse, item.series, item.subtype || item.categoryLabel].filter(Boolean).join(" · ");
  get("#similar-details-body").innerHTML = `${zoomable(item.photo, item.title, "similar-details-photo")}
    ${item.variants.length ? `<ul class="similar-variants" aria-label="仓库货号和尺寸">${item.variants.map(spec => `<li>
      <div><strong>${esc(specificationNumber(spec))}</strong><small>${esc(spec.dimensions || "尺寸待核")}</small></div>
      <span class="tag${spec.verified ? "" : " gray"}">${spec.verified ? "货号尺寸明确" : "资料待核"}</span></li>`).join("")}</ul>`
      : '<p class="muted small">这款餐具暂无规格记录。</p>'}`;
  details.showModal();
});
closeOnBackdrop(details);

function openRefinement(index) {
  const photo = active();
  const group = photo?.result?.groups[index];
  if (!batchId || !group || photo.refinements?.[group.groupIndex]?.status === "pending") return;
  refinementContext = { photo, group, batchId, slot: selected };
  const values = photo.refinements?.[group.groupIndex]?.criteria || group.refinement || {};
  for (const select of refinementForm.querySelectorAll("select")) select.value = values[select.name] || "";
  get("#similar-refinement-item").textContent = `第 ${selected + 1} 张 · ${index + 1} 号 ${group.label}`;
  message(refinementError);
  refinementDialog.showModal();
}

refinementForm.addEventListener("submit", async event => {
  event.preventDefault();
  const context = refinementContext;
  if (!context || refinementSubmit.disabled) return;
  const { photo, group, slot } = context;
  const criteria = Object.fromEntries(new FormData(refinementForm));
  message(refinementError);
  refinementSubmit.disabled = true;
  setButtonProgress(refinementSubmit, "提交中…");
  try {
    const data = await send(`${endpoint}/${context.batchId}/${slot}`, "POST",
      { refine: { group: group.groupIndex, box: group.box, criteria } });
    if (context === refinementContext && refinementDialog.open) refinementDialog.close();
    if (context.batchId === batchId) {
      if (data.revision >= photo.revision) {
        photo.refinements ||= {};
        photo.refinements[group.groupIndex] = data.job;
        photo.revision = data.revision;
        if (rendered === photo) showResult(photo);
      }
      sync();
      void poll();
    }
  } catch (error) {
    if (context === refinementContext) message(refinementDialog.open ? refinementError : errorText, error.message);
  } finally {
    setButtonProgress(refinementSubmit);
    refinementSubmit.disabled = false;
  }
});
closeOnBackdrop(refinementDialog);

function showResult(photo) {
  if (rendered === photo) {
    syncRefinements(photo);
    updateSourcing(grid, photo.result.sourcing);
  } else {
    render(photo);
    rendered = photo;
  }
}

async function fetchResult() {
  const photo = active();
  const ticket = epoch;
  if (!batchId || !photo || !["ready", "sourcing"].includes(photo.status)) return;
  if (photo.resultRevision >= photo.revision && photo.result) {
    if (photo === active()) showResult(photo);
    return;
  }
  if (photo.fetching) return;
  photo.fetching = true;
  try {
    const payload = await api(`${endpoint}/${batchId}/${selected}`);
    if (ticket !== epoch || payload.revision < photo.resultRevision) return;
    photo.result = payload.result;
    photo.resultRevision = payload.revision;
    if (photo === active()) showResult(photo);
  } catch (error) {
    if (ticket === epoch && photo === active()) message(errorText, error.message);
  } finally {
    photo.fetching = false;
  }
}

function merge(batch) {
  batchFilters = batch.filters;
  batch.photos.forEach((data, index) => {
    const photo = photos[index];
    if ((photo.revision ?? -1) > data.revision) return;
    if (!data.uploaded && ["uploading", "uploadError", "queued"].includes(photo.status)) return;
    if (photo.local && data.uploaded) {
      URL.revokeObjectURL(photo.local);
      photo.local = undefined;
    }
    Object.assign(photo, { refinements: {}, ...data });
    if (data.uploaded) {
      photo.source ||= { batch: batch.id, slot: index };
      photo.url = photoUrl(batch.id, index);
      photo.thumb = photoUrl(batch.id, index, true);
    }
  });
  message(errorText, active()?.error);
  paint();
}

async function poll() {
  const ticket = epoch;
  if (!batchId || pollingEpoch === ticket) return;
  pollingEpoch = ticket;
  clearTimeout(timer);
  let again = true;
  try {
    const batch = await api(`${endpoint}/${batchId}`);
    if (ticket !== epoch) return;
    merge(batch);
    await fetchResult();
    const photo = active();
    again = loading || photos.some(pending) || Boolean(photo?.result && photo.resultRevision < photo.revision);
  } catch (error) {
    if (ticket === epoch) message(errorText, error.message);
  } finally {
    if (pollingEpoch === ticket) pollingEpoch = undefined;
    if (ticket === epoch && again) timer = setTimeout(poll, view.isConnected && !view.hidden ? 2200 : 5000);
  }
}

async function uploadPhoto(index) {
  const photo = photos[index];
  photo.status = "uploading";
  photo.error = "";
  paint();
  try {
    const path = `${endpoint}/${batchId}/${index}`;
    if (photo.file) await api(path, { method: "POST", body: photo.file, headers: { "Content-Type": photo.type } });
    else await send(path, "POST", photo.source);
    if (photo.status === "uploading") photo.status = "queued";
  } catch (error) {
    if (photo.status === "uploading") {
      photo.status = "uploadError";
      photo.error = error.message;
    }
  }
  if (photo === active()) message(errorText, photo.error);
  paint();
}

form.addEventListener("submit", async event => {
  event.preventDefault();
  if (submit.disabled) return;
  const currentFilters = filters();
  if (batchId && photos.some(pending) && JSON.stringify(currentFilters) === JSON.stringify(batchFilters)) {
    message(status, "本批还在查询，可切换照片查看已完成的结果。");
    return;
  }
  draft();
  cropping(false);
  loading = true;
  setButtonProgress(submit, "上传照片…");
  message(status, `正在提交 ${photos.length} 张照片…`);
  paint();
  try {
    const created = await send(endpoint, "POST", {
      ...currentFilters, photos: photos.map(photo => ({ name: photo.name, box: photo.box })),
    });
    batchId = created.id;
    void poll();
    const uploadLane = async start => {
      for (let index = start; index < photos.length; index += 2) await uploadPhoto(index);
    };
    await Promise.all([uploadLane(0), uploadLane(1)]);
  } catch (error) {
    message(errorText, error.message);
  } finally {
    loading = false;
    setButtonProgress(submit);
    if (!batchId) message(status);
    paint();
    void poll();
  }
});

async function retryPhoto(refresh = false) {
  const photo = active();
  if (!photo || !batchId || loading) return;
  loading = true;
  sync();
  try {
    if (photo.status === "uploadError") await uploadPhoto(selected);
    else {
      await send(`${endpoint}/${batchId}/${selected}`, "POST", { retry: true, refresh });
      photo.focusedGroup = undefined;
    }
  } catch (error) {
    message(errorText, error.message);
  } finally {
    loading = false;
    sync();
    void poll();
  }
}

get("#similar-retry").addEventListener("click", () => void retryPhoto());
get("#similar-recheck").addEventListener("click", () => void retryPhoto(true));

async function openBatch(id) {
  if (!idPattern.test(id || "")) return;
  const batch = await api(`${endpoint}/${id}`);
  draft(false);
  batchId = id;
  photos = batch.photos.map(() => ({}));
  selected = Math.max(0, batch.photos.findIndex(photo => photo.uploaded));
  for (const [name, field] of [["warehouse", warehouse], ["material_group", material], ["category", category]]) {
    field.value = [...field.options].some(option => option.value === batch.filters[name]) ? batch.filters[name] : "";
  }
  cropping(false);
  merge(batch);
  void poll();
}

async function loadHistory(more = false) {
  const button = get("#similar-history-more");
  const list = get("#similar-history-list");
  const info = get("#similar-history-status");
  button.disabled = true;
  if (!more) {
    list.replaceChildren();
    message(info, "正在读取记录…");
  }
  try {
    const data = await api(endpoint + (more ? `?before=${encodeURIComponent(historyCursor)}` : ""));
    historyCursor = data.next;
    message(info, data.batches.length || more ? "" : "还没有查询记录。");
    list.insertAdjacentHTML("beforeend", data.batches.map(batch => {
      const date = new Date(batch.createdAt).toLocaleString("zh-CN", { dateStyle: "short", timeStyle: "short" });
      return `<button type="button" class="button similar-history-item" data-batch="${esc(batch.id)}">
        <img src="${esc(photoUrl(batch.id, batch.cover, true))}" alt="" loading="lazy">
        <span><strong>${esc(batch.name)}</strong><small>${esc(date)} · ${batch.photoCount} 张照片 · ${batch.groupCount} 件餐具${batch.pending ? " · 搜索中" : ""}</small></span></button>`;
    }).join(""));
    button.hidden = !historyCursor;
  } catch (error) {
    message(info, error.message);
  } finally {
    button.disabled = false;
  }
}

get("#similar-history-open").addEventListener("click", () => {
  historyDialog.showModal();
  void loadHistory();
});
get("#similar-history-more").addEventListener("click", () => void loadHistory(true));
get("#similar-history-list").addEventListener("click", async event => {
  const button = event.target.closest("[data-batch]");
  if (!button) return;
  button.disabled = true;
  try {
    await openBatch(button.dataset.batch);
    historyDialog.close();
  } catch (error) {
    message(get("#similar-history-status"), error.message);
  } finally {
    button.disabled = false;
  }
});
closeOnBackdrop(historyDialog);

async function initialize() {
  try {
    settings = await api("/api/workbench/similar");
    warehouse.insertAdjacentHTML("beforeend", settings.warehouses.map(name => option(name, name)).join(""));
    material.insertAdjacentHTML("beforeend", settings.materialGroups.map(name => option(name, name)).join(""));
    category.insertAdjacentHTML("beforeend", settings.categories.map(item => option(item.id, item.label)).join(""));
    for (const select of refinementForm.querySelectorAll("select")) {
      const choices = settings.refinementChoices?.[select.name] || [];
      select.insertAdjacentHTML("beforeend", choices.map(value => option(value, refinementLabel(select.name, value))).join(""));
    }
    if (!settings.available) message(errorText, "仓库图片索引暂时不可用，请稍后重试。");
    const params = entryURL.searchParams;
    if (!photos.length && idPattern.test(params.get("history") || "")) await openBatch(params.get("history"));
    const source = { conversation: params.get("conversation"), photo: params.get("photo") };
    if (!photos.length && Object.values(source).every(value => idPattern.test(value || ""))) {
      const url = `/api/workbench/chat/${source.conversation}/reference/${source.photo}/image`;
      photos = [{ name: "搭配参考照片", url: url + "?preview=view", thumb: url + "?preview=thumb", source, status: "draft" }];
    }
  } catch (error) {
    message(errorText, error.message);
  }
  paint();
}

get("#similar-pick").disabled = false;
void initialize();
