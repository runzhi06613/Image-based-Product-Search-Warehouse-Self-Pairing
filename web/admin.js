import { api, closeOnBackdrop, esc, media, number, one, many, option, pagination, send, setButtonProgress, toast, zoomable } from "/shared.js";

const view = one('[data-workspace-view="/warehouse"]');
const entryURL = new URL(view.dataset.workspaceUrl || location.href);
const views = {
  products: { title: "商品与库存", copy: "查看图册款式、展示状态和各规格库存。", panel: "图册商品" },
  review: { title: "图册资料待核对", copy: "按缺项分组，在同一窗口比对原图册、货号和规格。", panel: "图册核对队列" },
};
const blank = { q: "", category: "", status: "visible", series: "", page: 1, issue: "" };
const params = entryURL.searchParams;
const state = { ...blank, warehouse: params.get("warehouse") || "", series: params.get("series") || "",
  material_group: params.get("material_group") || "",
  tab: Object.hasOwn(views, entryURL.hash.slice(1)) ? entryURL.hash.slice(1) : "products" };
const dialog = one("#manage-dialog");
let metadata;
let item;
let listRequest;
let summaryRead;
let detailToken = 0;
let pageItems = [];
closeOnBackdrop(dialog);

const category = id => metadata?.categories.find(group => group.id === id);
const countStock = value => value === null || value === undefined ? "未登记" : `${number(value)} 件`;

function header() {
  const view = views[state.tab];
  one("#page-heading").textContent = view.title;
  one("#page-description").textContent = view.copy;
  one("#panel-heading").textContent = view.panel;
  for (const button of many(".manage-nav [data-tab]")) {
    if (button.dataset.tab === state.tab) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  }
  const controls = one("#admin-controls");
  controls.innerHTML = `<form class="admin-search" id="admin-search" role="search"><label class="sr-only" for="admin-q">搜索款式、标签或货号</label>
      <input type="search" class="field" name="q" id="admin-q" placeholder="搜索款式、标签或货号" value="${esc(state.q)}" maxlength="120"><button class="button compact primary with-progress" type="submit">搜索</button></form>
      <select class="select" data-filter="warehouse" aria-label="选择仓库">${option("", "全部仓库", state.warehouse)}
      ${(metadata.warehouses || []).map(w => option(w.label, `${w.label}（${number(w.count)} 款）`, state.warehouse)).join("")}</select>
      <select class="select" data-filter="material_group" aria-label="筛选材质分类">${option("", "全部材质分类", state.material_group)}
      ${metadata.materialGroups.map(value => option(value, value, state.material_group)).join("")}</select>
      <select class="select" data-filter="category" aria-label="筛选品类">${option("", "全部品类", state.category)}
      ${metadata.categories.map(c => option(c.id, c.label, state.category)).join("")}</select>
      ${state.tab === "products" ? `<select class="select" data-filter="status" aria-label="筛选状态">${option("", "全部状态", state.status)}
        ${option("visible", "搭配可选", state.status)}${option("hidden", "仅归档", state.status)}${option("stocked", "已有库存记录", state.status)}</select>` : ""}
      ${state.series ? `<a class="button compact tinted" href="${warehouseURL()}" aria-label="清除系列筛选">${esc(state.series)} <span aria-hidden="true">×</span></a>` : ""}`;
  const facets = metadata.tagFacets || [];
  const more = new Set(["finish", "function", "commercial", "form"]);
  const selects = entries => entries.map(({ id, label, values }) => {
    const key = "tag_" + id;
    return `<select class="select" data-filter="${key}" aria-label="筛选${esc(label)}">${option("", label, state[key])}
      ${values.map(value => option(value, value, state[key])).join("")}</select>`;
  }).join("");
  one("#tag-controls").innerHTML = facets.length ? `<div class="tag-filter-row">${selects(facets.filter(x => !more.has(x.id)))}</div>
    <details ${facets.some(facet => more.has(facet.id) && state["tag_" + facet.id]) ? "open" : ""}>
      <summary>更多标签</summary><div class="tag-filter-row">${selects(facets.filter(x => more.has(x.id)))}</div></details>` : "";
}

function warehouseURL(warehouse = state.warehouse, series = "") {
  const query = new URLSearchParams();
  if (warehouse) query.set("warehouse", warehouse);
  if (series) query.set("series", series);
  if (state.material_group) query.set("material_group", state.material_group);
  return `/warehouse${query.size ? `?${query}` : ""}${state.tab === "products" ? "" : `#${state.tab}`}`;
}

function syncAddress() {
  view.dataset.workspaceUrl = new URL(warehouseURL(), location.origin).href;
  if (!view.hidden) history.replaceState(history.state, "", view.dataset.workspaceUrl);
}

function readSummary(warehouse) {
  if (summaryRead?.warehouse === warehouse && summaryRead.until > Date.now()) return summaryRead.promise;
  const read = { warehouse, until: Date.now() + 15_000 };
  read.promise = api(`/api/admin/summary?${new URLSearchParams({ warehouse })}`).catch(error => {
    if (summaryRead === read) summaryRead = null;
    throw error;
  });
  summaryRead = read;
  return read.promise;
}

function stats(summary) {
  one("#nav-review").textContent = number(summary.review);
  one("#stats").innerHTML = [
    ["products", "", "▤", "图册款式", summary.products],
    ["products", "visible", "↗", "搭配可选款式", summary.visible],
    ["review", "review", "◇", "图册资料待核对", summary.review],
    ["products", "stocked", "▧", "已登记库存规格", summary.stocked],
  ].map(([tab, status, symbol, name, value]) => `<button class="stat control" type="button" data-tab="${tab}" data-status="${status}" aria-pressed="${state.tab === tab && (tab === "review" || state.status === status)}">
    <span class="stat-mark" aria-hidden="true">${symbol}</span><span><small>${name}</small><strong class="numeric">${number(value)}</strong></span></button>`).join("");
  const reviewScope = one("#review-scope");
  reviewScope.hidden = state.tab !== "review" || !summary.reviewBreakdown;
  if (reviewScope.hidden) return;
  const buckets = summary.reviewBreakdown;
  const fields = [["", "全部待核对", summary.review], ...Object.entries(metadata.reviewLabels || {}).map(([id, label]) => [id, label, buckets[id]])];
  reviewScope.innerHTML = `<p class="small muted">每款可能有多个待核字段。图源说明和已归档的低质资料可单独查看。</p>
    <div class="review-filters">${fields.map(([id, label, count]) => `<button type="button" class="button compact ${state.issue === id ? "tinted" : ""}"
      data-review-issue="${esc(id)}" aria-pressed="${state.issue === id}">${esc(label)} <span class="numeric">${number(count || 0)}</span></button>`).join("")}</div>`;
}

function table(headings, records) {
  return `<table class="manage-table"><thead><tr>${headings.map(name => `<th scope="col">${name}</th>`).join("")}</tr></thead>
    <tbody>${records.map(row => `<tr>${row.map(cell => `<td>${cell}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
}

function productTable(items) {
  return table(["款式 / 系列", "分类与标签", "货号与规格", "已登记库存", "目录状态", "操作"], items.map((row, index) => [
    `<div class="table-product">${zoomable(row.photo, `${row.series} ${row.title}`, "", index >= 5)}<div><strong>${esc(row.title)}</strong><small>${esc([row.material_group, row.warehouse, row.series].filter(Boolean).join(" · "))}</small></div></div>`,
    `<strong>${esc(row.tags?.kind?.[0] || row.subtype)}</strong>
    <span class="subcell">${esc(row.tags?.area?.[0] || category(row.category)?.label || "")}</span>
    <div class="stacked-tags product-tags">${["shape", "color", "pattern", "form", "material"].flatMap(key => row.tags?.[key] || [])
      .slice(0, 5).map(label => `<span class="tag gray">${esc(label)}</span>`).join("")}</div>`,
    `<span class="numeric">${esc(row.first_sku || (row.first_internal_code ? "原图册未印货号" : "货号待核"))}</span>
      ${row.first_internal_code ? `<span class="subcell numeric">自编编号 ${esc(row.first_internal_code)}</span>` : ""}
      <span class="subcell">${number(row.variant_count)} 个规格 · PDF ${row.source_page} 页</span>`,
    `<span class="numeric">${esc(countStock(row.stock_total))}</span>${row.stock_recorded ? `<span class="subcell">${row.stock_recorded}/${row.variant_count} 个规格</span>` : ""}`,
    `<div class="stacked-tags"><span class="tag ${row.visible ? "" : "gray"}">${row.visible ? "可搭配" : "仅归档"}</span>
      ${row.reviewed ? '<span class="tag gray">资料已核对</span>' : row.review?.sourceOnly ? '<span class="tag gray">仅图源说明</span>'
        : row.review?.archived ? '<span class="tag gray">图片或文字不可用</span>'
        : (row.review?.issues || []).map(issue => `<span class="tag amber">${esc(metadata.reviewLabels?.[issue] || issue)}</span>`).join("")}</div>`,
    `<button type="button" class="button compact" data-item="${row.id}">${state.tab === "review" ? "核对资料" : "查看 / 编辑"}</button>`,
  ]));
}

async function renderList({ refreshControls = false } = {}) {
  if (!metadata) return;
  listRequest?.abort();
  const request = new AbortController();
  listRequest = request;
  const area = one("#table-area");
  const status = one("#admin-result-count");
  area.setAttribute("aria-busy", "true");
  status.textContent = "正在查询图册…";
  if (refreshControls) header();
  const { tab, ...parameters } = state;
  if (tab === "review") parameters.status = { source: "source", archived: "review-archive" }[state.issue] || "review";
  const query = new URLSearchParams({ ...parameters, limit: 15, sort: "catalog" });
  try {
    const [result, summary] = await Promise.all([api(`/api/admin/catalog?${query}`, { signal: request.signal }),
      readSummary(state.warehouse)]);
    if (request !== listRequest) return;
    state.page = result.page;
    pageItems = result.items;
    stats(summary);
    status.textContent = `共 ${number(result.total)} 条记录`;
    area.innerHTML = result.items.length ? productTable(result.items) : '<div class="empty">没有匹配的款式。</div>';
    pagination(one("#admin-pager"), result.page, result.limit, result.total);
  } catch (error) {
    if (request === listRequest) {
      status.innerHTML = `${esc(error.message)} <button class="text-button" data-retry type="button">重新查询</button>`;
      if (!area.querySelector(".manage-table")) area.innerHTML = '<div class="empty">图册查询暂未完成。</div>';
    }
  } finally {
    if (request === listRequest) area.setAttribute("aria-busy", "false");
  }
}

function changeTab(tab, status = blank.status) {
  if (!views[tab]) return;
  for (const key of Object.keys(state).filter(key => key.startsWith("tag_"))) delete state[key];
  Object.assign(state, blank, { tab, status });
  syncAddress();
  renderList({ refreshControls: true });
}

function subtypes(id, selected) {
  return (category(id)?.subtypes || []).map(name => option(name, name, selected)).join("");
}

function tagEditor(item) {
  const fields = metadata.tagFacets || [];
  if (!fields.length) return "";
  return `<details class="manage-sources tags-editor"><summary class="control">选品标签与依据</summary>
    <p class="muted">打开标签核对来源。修改时从词库选取。</p>
    <div class="tag-editor-grid">${fields.map(({ id, label, values, single }) => {
      const assigned = item.tags?.[id] || [];
      const current = new Map(assigned.map(tag => [tag.label, tag.source]));
      const prompt = assigned.map(tag => tag.label).join("、") || "待补资料";
      return `<details><summary>${esc(label)} <small>${esc(prompt)}</small></summary><div class="tag-editor-options">
        ${single ? `<select class="select" aria-label="${esc(label)}" name="tag_${id}">
          ${option("", "待补资料", assigned[0]?.label)}${values.map(value => option(value, value, assigned[0]?.label)).join("")}</select>
          ${assigned[0] ? `<small class="muted">${esc(assigned[0].source)}</small>` : ""}` :
          values.map(value => `<label><input type="checkbox" name="tag_${id}" value="${esc(value)}" ${current.has(value) ? "checked" : ""}>
            <span>${esc(value)}${current.has(value) ? `<small>${esc(current.get(value))}</small>` : ""}</span></label>`).join("")}</div></details>`;
    }).join("")}</div></details>`;
}

function editItem(value) {
  item = value;
  one("#manage-heading").textContent = item.title;
  one("#manage-subheading").textContent = [item.material_group, item.warehouse || "默认仓库", item.series,
    `PDF ${item.source_page} 页`, item.id.toUpperCase()].filter(Boolean).join(" / ");
  const data = item.source_specs;
  const original = media(item.spec_photo);
  const reviewing = state.tab === "review";
  const issues = item.review?.issues || [];
  const evidence = item.review?.evidence || [];
  const reviewLine = issues.length ? issues.map(issue => metadata.reviewLabels?.[issue] || issue).join("、") :
    item.review?.sourceOnly ? "仅图源说明" : item.reviewed ? "已核对原图册" : "";
  one("#manage-body").innerHTML = `<div class="manage-top">${zoomable(item.photo, `${item.series} ${item.title}`)}
    <form class="manage-form" id="product-form">
      <div class="form-row"><label class="form-field">款式名称<input class="field" name="title" maxlength="100" value="${esc(item.title)}" required></label>
        <label class="form-field">形状<select name="shape" class="select">${metadata.shapes.map(value => option(value, value, item.shape)).join("")}</select></label></div>
      <div class="form-row"><label class="form-field">品类<select name="category" class="select">${metadata.categories.map(x => option(x.id, x.label, item.category)).join("")}</select></label>
        <label class="form-field">用途<select name="subtype" class="select">${subtypes(item.category, item.subtype)}</select></label></div>
      <div class="checks"><label><input type="checkbox" name="visible" ${item.visible ? "checked" : ""}>纳入搭配候选</label>
        <label><input type="checkbox" name="reviewed" ${item.reviewed ? "checked" : ""}>标记图册资料已核对</label></div>
      ${tagEditor(item)}
      <p class="inline-error" id="product-error" role="alert" hidden></p><div class="checks">
        <button type="submit" class="button primary with-progress">保存款式</button>
        ${reviewing ? '<button type="submit" name="review-next" class="button with-progress">保存并下一条</button><button type="button" class="text-button" data-review-next>下一条</button>' : ""}
        <a class="text-button" href="${warehouseURL(item.warehouse, item.series)}">查看同系列产品 <span aria-hidden="true">↗</span></a></div>
    </form></div>
    <details class="manage-sources" ${reviewing ? "open" : ""}><summary class="control">图册来源与规格原值</summary>
      <p>${esc(item.source_tab)} 第 ${item.source_row} 行 · PDF ${item.source_page} 页 · ${esc(item.method)}${item.source_index ? ` · 索引「${esc(item.source_index)}」` : ""}</p>
      ${reviewLine ? `<p class="review-detail-state">${esc(reviewLine)}</p>` : ""}
      ${item.notes ? `<p class="muted">导入时备注 · ${esc(item.notes)}</p>` : ""}
      ${evidence.length ? `<ul class="review-evidence">${evidence.map(record => `<li>${esc(record.evidence)}</li>`).join("")}</ul>` : ""}
      ${original && reviewing ? `<a class="review-original" href="${original}" target="_blank" rel="noopener">
         <img src="${original}" alt="原图册的规格片段" loading="lazy"></a>` : ""}
      <div class="raw-grid">${[["codes", "原货号"], ["sizes", "原实际尺寸"], ["inches", "原标称英寸"], ["volume", "原容量 mL"]].map(([field, label]) =>
        `<div><strong>${label}</strong><pre>${esc(data[field] ?? "—")}</pre></div>`).join("")}</div>
      ${item.photo ? `<a class="text-button" href="${media(item.photo)}" target="_blank" rel="noopener">查看图册原图 ↗</a>` : ""}
      ${original ? `　<a class="text-button" href="${original}" target="_blank" rel="noopener">查看原规格图 ↗</a>` : ""}</details>
    <section class="variants-section"><h3>规格与库存</h3><div id="variant-editor"></div><div class="variants-scroll">
      ${table(["货号", "实际规格", "库存与库位", "操作"], item.variants.map(variant => [
        `<strong class="numeric">${esc(variant.sku || (variant.internal_code ? "原图册未印货号" : "货号待核"))}</strong>
        ${variant.internal_code ? `<span class="subcell numeric">自编编号 ${esc(variant.internal_code)}</span>` : ""}
        <span class="subcell">规格编号 ${esc(variant.id.toUpperCase())}</span>
        ${variant.skuCaution || (variant.skuIssue && (!variant.internal_code || variant.sku)) ? `<span class="subcell review-detail-state">${esc(variant.skuCaution || variant.skuIssue)}</span>` : ""}`,
        `<span class="numeric">${esc([variant.inches && `${variant.inches} 英寸`, variant.actual, variant.volume && `${variant.volume} mL`].filter(Boolean).join(" / ") || "规格待核")}</span>
         ${(!variant.actual_ok && variant.actual) || (!variant.volume_ok && variant.volume) || (!variant.inch_ok && variant.inches) ? '<span class="subcell">含原表待核规格</span>' : ""}`,
        `<span class="numeric">${esc(countStock(variant.stock))}</span><span class="subcell">${esc(variant.location || "库位待登记")}</span>`,
        `<span class="nowrap"><button type="button" class="button compact" data-variant="${variant.id}" data-type="spec">复核规格</button>
          <button type="button" class="button compact" data-variant="${variant.id}" data-type="stock">登记库存</button></span>`,
      ]))}</div></section>`;
  const form = one("#product-form");
  form.elements.category.addEventListener("change", event => { form.elements.subtype.innerHTML = subtypes(event.target.value); });
  form.addEventListener("submit", event => {
    event.preventDefault();
    const values = new FormData(form);
    const tags = {};
    for (const { id } of metadata.tagFacets || []) {
      const original = (item.tags?.[id] || []).map(entry => entry.label).sort();
      const next = values.getAll("tag_" + id).filter(Boolean).sort();
      if (JSON.stringify(next) !== JSON.stringify(original)) tags[id] = next;
    }
    const payload = { ...Object.fromEntries([...values].filter(([key]) => !key.startsWith("tag_"))),
      visible: values.has("visible"), reviewed: values.has("reviewed"), version: item.version, tags };
    saveForm(form, "/api/admin/item/" + item.id, payload, "款式已保存", editItem, "#product-error",
      event.submitter?.name === "review-next" ? item.id : "", event.submitter);
  });
}

async function saveForm(form, path, payload, message, render, errorSelector, nextFrom = "", submitter = null) {
  const button = submitter || one('button[type="submit"]', form);
  if (button.disabled) return;
  button.disabled = true;
  setButtonProgress(button, "保存中…");
  const alert = one(errorSelector, form);
  alert.hidden = true;
  const started = detailToken;
  try {
    const updated = await send(path, "PATCH", payload);
    summaryRead = null;
    if (nextFrom && started === detailToken && dialog.open) {
      await nextReview(nextFrom, true, updated);
      return;
    } else if (started === detailToken && dialog.open) { render(updated); one("#manage-subheading").append(` · ${message}`); }
    else toast(message);
    renderList();
  } catch (error) {
    if (alert.isConnected && dialog.open) {
      alert.textContent = error.message;
      alert.hidden = false;
    } else toast(error.message, "error");
  } finally {
    setButtonProgress(button);
    button.disabled = false;
  }
}

async function nextReview(id, refreshing = false, updated = null) {
  const token = detailToken;
  const index = pageItems.findIndex(entry => entry.id === id);
  let next = index < 0 ? null : pageItems[index + 1];
  if (refreshing) {
    await renderList();
    if (token !== detailToken || !dialog.open) return;
    if (!next) next = pageItems.find((entry, offset) => offset >= Math.max(0, index) && entry.id !== id);
  }
  if (next) {
    await openDetail("/api/admin/item/" + next.id, editItem, "图册资料核对");
    return;
  }
  const pager = one("#admin-pager");
  if (one(`[data-page="${state.page + 1}"]`, pager)) {
    state.page += 1;
    await renderList();
    if (token !== detailToken || !dialog.open) return;
    next = pageItems[0];
    if (next) {
      await openDetail("/api/admin/item/" + next.id, editItem, "图册资料核对");
      return;
    }
  }
  if (updated) editItem(updated);
  one("#manage-subheading").append(refreshing ? " · 已保存，当前筛选已到末条" : " · 当前筛选已到末条");
}

function editVariant(id, action) {
  const variant = item?.variants.find(entry => entry.id === id);
  if (!variant) return;
  const stock = action === "stock";
  const region = one("#variant-editor");
  region.innerHTML = `<form class="variant-editor" id="variant-form"><div class="variant-info"><h4>${stock ? "登记盘点后数量" : "确认后更新规格"}</h4>
    <span class="small muted numeric">${esc(variant.sku || "货号待核")}${stock ? ` / ${esc(countStock(variant.stock))}` : ""}</span></div>
    ${stock ? `<div class="form-row"><label class="form-field">库存数量（件）<input type="number" class="field numeric" name="stock" min="0" max="10000000" value="${variant.stock ?? ""}" required></label>
      <label class="form-field">库位<input class="field" name="location" maxlength="48" value="${esc(variant.location)}" placeholder="如 A-01-02"></label></div>
      <label class="form-field">变动原因<input class="field" name="reason" maxlength="100" placeholder="如 首次盘点、到货登记"></label>` :
      `<div class="form-row"><label class="form-field">货号<input class="field numeric" name="sku" maxlength="64" value="${esc(variant.sku || "")}"></label>
      <label class="form-field">实际尺寸<input class="field" name="actual" maxlength="100" value="${esc(variant.actual || "")}" placeholder="如 20.2×6.9 cm"></label></div>
      <div class="form-row"><label class="form-field">标称尺寸（英寸）<input type="number" class="field numeric" name="inches" min="0.01" max="120" step="any" value="${variant.inches ?? ""}"></label>
      <label class="form-field">容量（mL）<input type="number" class="field numeric" name="volume" min="0.01" max="500000" step="any" value="${variant.volume ?? ""}"></label></div>`}
    <p class="inline-error" id="variant-error" role="alert" hidden></p><div><button type="submit" class="button primary with-progress">${stock ? "保存库存" : "确认并保存规格"}</button></div></form>`;
  const form = one("#variant-form");
  form.addEventListener("submit", event => {
    event.preventDefault();
    const payload = { ...Object.fromEntries(new FormData(form)), action, version: variant.version };
    if (stock) payload.stock = Number(payload.stock);
    else for (const field of ["inches", "volume"]) payload[field] = payload[field] ? Number(payload[field]) : null;
    saveForm(form, "/api/admin/variant/" + id, payload, stock ? "库存已记录" : "规格已复核", editItem, "#variant-error");
  });
  one("input", form).focus();
}

async function openDetail(path, render, heading) {
  const token = ++detailToken;
  one("#manage-heading").textContent = heading;
  one("#manage-subheading").textContent = "";
  one("#manage-body").innerHTML = '<div class="empty">正在读取记录…</div>';
  if (!dialog.open) dialog.showModal();
  try {
    const value = await api(path);
    if (token === detailToken && dialog.open) render(value);
  } catch (error) {
    if (token === detailToken) one("#manage-body").innerHTML = `<div class="empty">${esc(error.message)}</div>`;
  }
}

dialog.addEventListener("close", () => { detailToken += 1; });
view.addEventListener("click", event => {
  const button = event.target.closest("button");
  if (!button || button.disabled) return;
  const action = button.dataset;
  if (action.tab) changeTab(action.tab, action.status);
  if ("reviewIssue" in action) {
    state.issue = action.reviewIssue;
    state.page = 1;
    renderList();
  }
  if ("close" in action) dialog.close();
  if (action.page) { state.page = Number(action.page); renderList(); }
  if (action.item) openDetail(`/api/admin/item/${action.item}`, editItem, "款式管理");
  if (action.variant) editVariant(action.variant, action.type);
  if ("reviewNext" in action && item) void nextReview(item.id);
  if ("retry" in action) renderList({ refreshControls: true });
});
view.addEventListener("change", event => {
  if (event.target.dataset.filter) {
    state[event.target.dataset.filter] = event.target.value;
    state.page = 1;
    const changedWarehouse = event.target.dataset.filter === "warehouse";
    if (changedWarehouse) state.series = "";
    if (changedWarehouse || event.target.dataset.filter === "material_group") syncAddress();
    renderList({ refreshControls: changedWarehouse });
  }
});
view.addEventListener("submit", async event => {
  if (event.target.id !== "admin-search") return;
  event.preventDefault();
  const button = one('button[type="submit"]', event.target);
  if (button.disabled) return;
  state.q = new FormData(event.target).get("q").trim();
  state.page = 1;
  button.disabled = true;
  setButtonProgress(button, "查询中…");
  try { await renderList(); }
  finally {
    setButtonProgress(button);
    button.disabled = false;
  }
});

try {
  metadata = await api("/api/admin/config");
  renderList({ refreshControls: true });
  const requestedItem = params.get("item");
  if (requestedItem && /^p\d{5}$/.test(requestedItem))
    void openDetail(`/api/admin/item/${requestedItem}`, editItem, "款式管理");
} catch (error) {
  one("#table-area").innerHTML = `<div class="empty">${esc(error.message)}</div>`;
  one("#table-area").setAttribute("aria-busy", "false");
}
