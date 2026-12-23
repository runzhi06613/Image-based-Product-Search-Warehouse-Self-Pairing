import { api, closeOnBackdrop, esc, followSourcing, number, one, pagination, photo, photoURL, send, setButtonProgress, toast, updateSourcing, zoomable } from "/shared.js";

const view = one('[data-workspace-view="/"]');
const entryURL = new URL(view.dataset.workspaceUrl || location.href);
const form = one("#demand-form");
const input = one("#requirements");
const photoInput = one("#reference-photo");
const photoButton = one("#pick-reference-photo");
const photoList = one("#reference-photos");
const rangeMode = one("#range-mode");
const seriesSelect = one("#series");
const warehouseSelect = one("#warehouse");
const materialSelect = one("#material-group");
const referenceSelect = one("#restaurant-reference");
const recommendButton = one("#recommend");
const lookupButton = one("#lookup-product");
const refilterButton = one("#refilter");
const generateButton = one("#generate");
const exportButton = one("#export-pieces");
const boardStage = one("#board-stage");
const stageStatus = one("#stage-status");
const workDialog = one("#work-dialog");
const downloadDialog = one("#download-dialog");
const referenceDialog = one("#reference-dialog");
const archiveButton = one("#archive-chat");
const chatHistory = one("#chat-history");
const pairingMode = one("#pairing-mode");
[workDialog, downloadDialog, referenceDialog].forEach(closeOnBackdrop);

const storageKey = "tableware-brief-v2";
let configuration;
let results;
let current;
let selectedIndex = -1;
let suggestionRequest = 0;
let generationRequest = 0;
let modalRequest = 0;
let edits = { locked: {}, added: {}, removed: [] };
let pending = false;
let exporting = false;
let referencePhotos = [];
let conversation = "";
let creatingChat;
let chatTurns = [];
let chatPoll;
let clearingChat = false;
let chatMarkup = "";
let assistantSettings = null;

function photoMode() {
  return configuration?.photoConsultant && pairingMode.value === "photo";
}

function showPairingMode() {
  if (!pending) recommendButton.innerHTML = photoMode() ? '找主方案和备选 <span aria-hidden="true">→</span>'
    : '配出三套方案 <span aria-hidden="true">→</span>';
}

function criteria() {
  const series = rangeMode.value === "single" ? seriesSelect.value : "";
  const warehouse = warehouseSelect.value || (series ? seriesSelect.selectedOptions[0]?.dataset.warehouse || "" : "");
  return { series, warehouse, material_group: materialSelect.value, reference: referenceSelect.value, ...edits };
}

function applyCriteria(options = {}) {
  rangeMode.value = options.series ? "single" : "all";
  warehouseSelect.value = options.warehouse || "";
  materialSelect.value = options.material_group || "";
  if (!warehouseSelect.value) warehouseSelect.value = "";
  populateSeries(options.series || "");
  referenceSelect.value = options.reference || "";
  if (!referenceSelect.value) referenceSelect.value = "";
  edits = { locked: options.locked || {}, added: options.added || {}, removed: options.removed || [] };
  showSeries();
}

function populateSeries(selected = "") {
  const warehouse = warehouseSelect.value;
  seriesSelect.innerHTML = '<option value="">请选择系列</option>' + configuration.series
    .filter(item => (!warehouse || item.warehouse === warehouse) && (!assistantSettings?.warehouses.length
      || assistantSettings.warehouses.includes(item.warehouse))
      && (!materialSelect.value || item.material_group === materialSelect.value)).map(item =>
      `<option value="${esc(item.label)}" data-warehouse="${esc(item.warehouse || "")}">${esc(item.label)}${!warehouse && item.warehouse ? ` · ${esc(item.warehouse)}` : ""}（${item.count} 款）</option>`).join("");
  seriesSelect.value = selected;
  if (!seriesSelect.value) seriesSelect.value = "";
}

function showSeries() {
  const enabled = rangeMode.value === "single";
  one("#series-setting").hidden = !enabled;
  seriesSelect.disabled = !enabled;
}

function dialog(title, subtitle, content) {
  one("#work-dialog-heading").textContent = title;
  one("#work-dialog-subheading").textContent = subtitle;
  one("#work-dialog-body").innerHTML = content;
  if (!workDialog.open) workDialog.showModal();
}

function message(selector, value = "") {
  const element = one(selector);
  if (!element) return;
  element.textContent = value;
  element.hidden = !value;
}

function remember() {
  try {
    sessionStorage.setItem(storageKey, JSON.stringify({ requirements: input.value, results, current, selectedIndex,
      criteria: criteria(), rangeMode: rangeMode.value, conversation, pairingMode: pairingMode.value,
      referencePhotos: referencePhotos.filter(photo => photo.analysis).map(({ name, analysis }) => ({ name, analysis })) }));
  } catch {}
}

function renderChat() {
  const contents = chatTurns.map(turn => `<li class="chat-message user"><strong>你</strong>${esc(turn.request || "按现有参考资料重新筛选")}</li>
    <li class="chat-message ${turn.status === "failed" ? "failed" : ""}"><strong>搭配助手</strong>${turn.lookup ? renderLookup(turn.lookup)
    : esc(turn.answer || "正在筛选…")}${turn.decision ? renderChatDecision(turn.decision) : ""}</li>`).join("");
  chatHistory.hidden = !chatTurns.length;
  if (chatMarkup !== contents) {
    chatMarkup = contents;
    chatHistory.innerHTML = contents;
    chatHistory.scrollTop = chatHistory.scrollHeight;
  }
  const followup = chatTurns.some(turn => turn.status === "ready");
  one("#requirement-label").textContent = followup ? "补充搭配需求" : "你的搭配需求";
  input.placeholder = followup ? "例如：保留锁定的盘子，汤碗换深一点，整体颜色再暖一些。"
    : "例如：参考店铺照片选色，按菜单从仓库配餐具，排除白色。";
  archiveButton.hidden = !(conversation || input.value.trim() || current || referencePhotos.length);
  archiveButton.disabled = clearingChat || pending || referencePhotos.some(photo => photo.uploading || photo.removing);
}

function renderChatDecision(decision) {
  const rows = (decision.rows || []).filter(row => ["需求来源", "设计要求", "仓库范围"].includes(row.label));
  if (!rows.length) return "";
  return `<div class="chat-decision"><strong>${decision.historical ? "原方案复核" : "本轮选款依据"}</strong>
    ${rows.map(row => `<p>${esc(row.detail)}</p>`).join("")}</div>`;
}

function renderLookup(result) {
  const fields = new Set(result.fields || []);
  return `<p>${esc(result.summary)}</p>${result.items?.length ? `<ul class="lookup-results">${result.items.map(item => {
    const warehouseQuery = new URLSearchParams();
    if (item.warehouse) warehouseQuery.set("warehouse", item.warehouse);
    const itemQuery = new URLSearchParams(warehouseQuery);
    itemQuery.set("item", item.product_id);
    const sources = [...new Set([...(item.sources || []), item.series]
      .filter(source => source && source !== item.warehouse))];
    const labels = [
      `货号 ${item.sku}`, item.internal_code && `自编编号 ${item.internal_code}`,
      fields.has("id") && `款式编号 ${item.product_id.toUpperCase()}`,
      fields.has("id") && `规格编号 ${item.id.toUpperCase()}`,
      fields.has("dimensions") && `规格 ${item.facts || "原图册待核"}`,
      fields.has("stock") && (item.stock === null ? "库存待登记" : `已登记 ${number(item.stock)} 件`),
      fields.has("source") && item.source_page && `图册第 ${item.source_page} 页`,
      !item.visible && "仅归档",
    ].filter(Boolean);
    return `<li><span class="photo">${photo(item.photo, item.title, false)}</span><div>
      <a class="text-button" href="/warehouse?${esc(itemQuery.toString())}">${esc(item.title)}</a>
      ${item.warehouse || sources.length ? `<div class="lookup-source">
        ${item.warehouse ? `<a class="lookup-warehouse" href="/warehouse?${esc(warehouseQuery.toString())}">查看${esc(item.warehouse)}仓库 <span aria-hidden="true">→</span></a>` : ""}
        ${sources.length ? `<small>${esc(sources.join(" · "))}</small>` : ""}
      </div>` : ""}
      <div class="lookup-fields">${labels.map(label => `<span>${esc(label)}</span>`).join("")}</div>
      ${item.skuCaution ? `<small class="lookup-caution">${esc(item.skuCaution)}</small>` : ""}</div></li>`;
  }).join("")}</ul>` : ""}`;
}

async function showAssistantRules() {
  const token = ++modalRequest;
  dialog("助手规则", "", '<div class="empty">正在读取现用规则…</div>');
  try {
    const info = await api("/api/workbench/assistant-rules");
    if (token !== modalRequest || !workDialog.open) return;
    assistantSettings = info.scope;
    const checks = (entries, included, name) => entries.map(entry => {
      const id = entry.id || entry.label;
      return `<label><input type="checkbox" name="${name}" value="${esc(id)}" ${included.includes(id) ? "checked" : ""}> ${esc(entry.label)}</label>`;
    }).join("");
    dialog("助手规则", "选品范围与搭配偏好保存后应用于下一次筛选。", `<form id="assistant-rule-form" class="assistant-rule-form">
      <fieldset><legend>可选仓库</legend><div class="rule-checks">${checks(info.warehouses, info.scope.warehouses, "warehouse")}</div></fieldset>
      <fieldset><legend>可选品类</legend><div class="rule-checks">${checks(info.categories, info.scope.categories, "category")}</div></fieldset>
      <p class="small muted">某一组留空时，使用该组全部选项。</p>
      <label class="setting">配色来源优先顺序<select class="field" name="priority">
        <option value="customer" ${info.scope.referencePriority === "customer" ? "selected" : ""}>客户参考图优先</option>
        <option value="restaurant" ${info.scope.referencePriority === "restaurant" ? "selected" : ""}>餐厅案例色系优先</option>
      </select></label>
      <label class="setting">补充搭配偏好<textarea class="field" name="preferences" rows="3" maxlength="450"
        placeholder="例如优先暖灰色系或朴素器型。客户明确要求优先。">${esc(info.scope.preferences)}</textarea></label>
      <p class="inline-error" id="assistant-rules-error" role="alert" hidden></p>
      <div><button class="button primary with-progress" type="submit">保存工作台范围</button></div>
    </form>
    <div class="assistant-knowledge">
      <details open><summary>现用限制词</summary><ul>${info.limits.map(line => `<li>${esc(line)}</li>`).join("")}</ul></details>
      ${Object.entries(info.prompts).map(([name, prompt]) => `<details><summary>${esc(name)}原始提示词</summary><pre>${esc(prompt)}</pre></details>`).join("")}
      <h3>搭配 Agent 的蒸馏方法</h3>
      ${info.skills.map(skill => `<details><summary>${esc(skill.name)}</summary><p>${esc(skill.use)}</p><pre>${esc(skill.skill)}</pre></details>`).join("")}
    </div>`);
    one("#assistant-rule-form").addEventListener("submit", async event => {
      event.preventDefault();
      const form = event.currentTarget;
      const button = one('[type="submit"]', form);
      const fields = new FormData(form);
      button.disabled = true;
      setButtonProgress(button, "保存中…");
      message("#assistant-rules-error");
      try {
        assistantSettings = await send("/api/workbench/assistant-rules", "PATCH", {
          version: assistantSettings.version, warehouses: fields.getAll("warehouse"), categories: fields.getAll("category"),
          referencePriority: fields.get("priority"), preferences: fields.get("preferences"),
        });
        if (token === modalRequest && workDialog.open) {
          one("#work-dialog-subheading").textContent = "助手选品范围已保存。";
          showAssistantScope();
        }
      } catch (error) {
        if (token === modalRequest) message("#assistant-rules-error", error.message);
      } finally {
        button.disabled = false;
        setButtonProgress(button);
      }
    });
  } catch (error) {
    if (token === modalRequest) dialog("助手规则", "", `<p class="inline-error">${esc(error.message)}</p>`);
  }
}

function showAssistantScope() {
  const button = one("#assistant-rules");
  const scope = assistantSettings;
  const custom = scope && (scope.warehouses.length || scope.categories.length || scope.preferences || scope.referencePriority !== "customer");
  button.textContent = custom ? "助手规则 · 已设范围" : "助手规则";
  const selected = warehouseSelect.value;
  const warehouses = (configuration.warehouses || []).filter(entry => !scope?.warehouses.length || scope.warehouses.includes(entry.label));
  one("#warehouse-setting").hidden = !warehouses.length;
  warehouseSelect.innerHTML = '<option value="">全部可选仓库</option>' + warehouses.map(entry =>
    `<option value="${esc(entry.label)}">${esc(entry.label)}（${entry.count} 款）</option>`).join("");
  if (warehouses.some(entry => entry.label === selected)) warehouseSelect.value = selected;
  populateSeries(seriesSelect.value);
}

function referenceBusy(photo) {
  return photo.uploading || photo.status === "queued" || photo.status === "reading";
}

function renderReferencePhotos() {
  const maxCount = configuration.referenceFiles?.maxCount ?? 10;
  const count = referencePhotos.length;
  photoButton.disabled = clearingChat || count >= maxCount;
  const counter = one("#reference-photo-count");
  const label = count ? `已选 ${count} / ${maxCount} 份` : `最多 ${maxCount} 份`;
  if (counter.textContent !== label) counter.textContent = label;
  const uploading = referencePhotos.filter(photo => photo.uploading).length;
  const queued = referencePhotos.filter(photo => photo.status === "queued" && !photo.uploading).length;
  const analyzing = referencePhotos.filter(photo => photo.status === "reading" && !photo.uploading).length;
  const ready = referencePhotos.filter(photo => photo.status === "ready" || photo.analysis).length;
  const progress = [uploading && `上传中 ${uploading} 份`, analyzing && `识别中 ${analyzing} 份`, queued && `排队 ${queued} 份`, ready && `已解析 ${ready} 份`];
  message("#reference-job-status", progress.filter(Boolean).join(" · "));
  photoList.hidden = !count;
  const open = new Set([...photoList.querySelectorAll("details[open]")].map(details => details.dataset.file));
  const isPhoto = item => item.media_type?.startsWith("image/") && item.scene !== "菜单"
    && item.id && item.status === "ready";
  const linkTo = photo => `/similar?${new URLSearchParams({conversation,photo:photo.id})}`;
  const startingPhoto = referencePhotos.find(item => isPhoto(item) && item.scene === "餐桌摆台") || referencePhotos.find(isPhoto);
  view.dataset.referenceSearch = conversation && startingPhoto ? linkTo(startingPhoto) : "";
  photoList.innerHTML = referencePhotos.map((photo, index) => {
    const palette = (photo.palette || photo.analysis?.palette || []).join("、");
    const summary = photo.summary || photo.analysis?.summary;
    const detail = photo.error || (photo.uploading ? "上传中…" : photo.status === "queued" ? "等待识别"
      : photo.status === "reading" ? photo.progress ? `已读取 ${photo.progress.done} / ${photo.progress.total} 页` : "识别中…"
      : [photo.scene, summary, palette && `参考色系 ${palette}`].filter(Boolean).join(" · "));
    const room = photo.room || {};
    const extracted = [
      ...(photo.objects || []).map(item => [configuration.roles[item.role], item.color, item.shape,
        ...item.pattern, ...item.form, item.evidence].filter(Boolean).join(" · ")),
      ...[room.observed, room.style?.join("、"), room.positioning && `风格定位推断 · ${room.positioning}`, room.basis].filter(Boolean),
      ...(photo.menuFormats || []).map(item => `${item.format} · ${item.basis.join("、")}`),
      photo.text || photo.menu?.join("\n"),
    ].filter(Boolean).join("\n");
    const key = photo.id || `legacy-${index}`;
    const searchLink = conversation && isPhoto(photo) ? linkTo(photo) : "";
    const thumbnail = photo.url || (conversation && photo.id && photo.media_type?.startsWith("image/")
      ? `/api/workbench/chat/${conversation}/reference/${photo.id}/image?preview=thumb` : "");
    return `<li class="reference-photo-preview">
      ${thumbnail ? `<img src="${esc(thumbnail)}" loading="lazy" decoding="async" alt="">` : `<span class="reference-photo-file" aria-hidden="true">${photo.media_type === "application/pdf" ? "PDF" : "图片"}</span>`}
      <div><strong title="${esc(photo.name)}">${esc(photo.name)}</strong>
      <p class="muted small${photo.error ? " photo-issue" : ""}" title="${esc(detail)}">${esc(detail)}</p>
      ${extracted ? `<details class="small" data-file="${esc(key)}"${open.has(key) ? " open" : ""}><summary>查看识别细节</summary><p class="reference-transcript">${esc(extracted)}</p></details>` : ""}</div>
      <div class="reference-controls">${photo.status === "failed" || photo.canRefresh ? `<button type="button" class="text-button" data-retry-photo="${index}">${photo.canRefresh ? "重新识别" : "重试"}</button>` : ""}
      ${searchLink ? `<a class="text-button control" href="${esc(searchLink)}">同款查询</a>` : ""}
      <button class="text-button" type="button" data-remove-photo="${index}" ${photo.uploading || photo.removing ? "disabled" : ""} aria-label="移除参考资料 ${index + 1} ${esc(photo.name)}">移除</button></div>
    </li>`;
  }).join("");
  renderChat();
}

function setReferencePhotos(photos) {
  for (const photo of referencePhotos) {
    if (photo.url && !photos.includes(photo)) URL.revokeObjectURL(photo.url);
  }
  referencePhotos = photos;
  message("#reference-photo-error");
  renderReferencePhotos();
}

function ensureConversation() {
  if (conversation) return Promise.resolve(conversation);
  if (!creatingChat) {
    creatingChat = send("/api/workbench/chat", "POST", {}).then(({ id }) => {
      conversation = id;
      remember();
      return id;
    }).finally(() => { creatingChat = null; });
  }
  return creatingChat;
}

async function refreshConversation(restore = false) {
  const id = conversation;
  if (!id) return;
  const state = await api(`/api/workbench/chat/${id}${restore ? "?selection=1" : ""}`);
  if (id !== conversation) return;
  chatTurns = state.turns;
  if (state.selection) restoreSelectionEvidence(state.selection);
  const known = new Map(referencePhotos.map(photo => [photo.id, photo]));
  for (const file of state.files) {
    const existing = known.get(file.id);
    if (existing) {
      Object.assign(existing, file, { persisted: true });
    } else if (restore) {
      referencePhotos.push({ ...file, persisted: true });
    }
  }
  renderReferencePhotos();
}

function matchesPicks(items, picks) {
  return items?.length === Object.keys(picks || {}).length && items.every(item => picks[item.role] === item.id);
}

function restoreSelectionEvidence(selection) {
  const turn = chatTurns.find(entry => entry.id === selection.turnId);
  if (turn && (!turn.decision || (turn.decision.version || 0) < (selection.decision.version || 0))) turn.decision = selection.decision;
  let matched = false;
  const restore = choice => {
    const saved = (selection.choices || []).find(entry => matchesPicks(choice.items, entry.picks));
    if (!saved) return;
    applySelectionEvidence(choice, saved);
    choice.contextChat = conversation;
    choice.contextTurn = selection.turnId;
    matched = true;
  };
  for (const choice of results?.choices || []) restore(choice);
  if (matched && results) {
    if (selection.shortages?.length) results.shortages = selection.shortages;
    if (selection.sourcing && (!results.sourcing || results.sourcing.id === selection.sourcing.id)) {
      const prior = results.sourcing?.entries || {};
      results.sourcing = { ...selection.sourcing, entries: Object.fromEntries(Object.entries(selection.sourcing.entries || {}).map(([key, entry]) =>
        [key, entry.status === "pending" && prior[key]?.status !== "pending" && prior[key] ? prior[key] : entry])) };
    }
  }
  if (matched && results && (!results.decision || (results.decision.version || 0) < (selection.decision.version || 0))) {
    results.decision = selection.decision;
    if (selection.decision?.historical) results.summary = "根据原需求和实际选中的仓库款式复核本套搭配。";
  }
  if (current && !current.draft) restore(current);
}

function applySelectionEvidence(choice, saved) {
  for (const item of choice.items) {
    const entry = saved.itemReasons?.[item.role];
    if (entry?.id === item.id && entry.reason) {
      item.selectionReason = entry.reason;
      item.pairingRelation = entry.relation || "";
      item.menuDishes = entry.menuDishes || [];
      if (entry.matchReview) item.matchReview = entry.matchReview;
    }
  }
  for (const field of ["rationale", "pairingSummary", "pairingNotes", "menuCoverage", "designIntent", "designPalette", "shortages", "contextChat", "contextTurn"]) {
    if (field in saved) choice[field] = saved[field];
  }
}

function watchReferences() {
  if (chatPoll || !referencePhotos.some(referenceBusy)) return;
  chatPoll = window.setTimeout(async () => {
    chatPoll = null;
    try { await refreshConversation(); }
    catch { /* The active upload and submit controls report connection errors. */ }
    watchReferences();
  }, 1500);
}

async function uploadReference(photo) {
  photo.uploading = true;
  photo.error = "";
  renderReferencePhotos();
  try {
    const id = await ensureConversation();
    const endpoint = `/api/workbench/chat/${id}/reference`;
    const saved = photo.persisted ? await send(`${endpoint}/${photo.id}/retry`, "POST", {}) : await api(endpoint, {
      method: "POST", headers: { "Content-Type": photo.media_type, "X-Reference-Id": photo.id,
                                "X-Reference-Name": encodeURIComponent(photo.name) }, body: photo.file,
    });
    Object.assign(photo, saved, { persisted: true });
    photo.file = null;
  } catch (error) {
    photo.status = "failed";
    photo.error = error.message;
  } finally {
    photo.uploading = false;
    renderReferencePhotos();
    watchReferences();
  }
}

function validImage(path) {
  return /^\/(?:renders|samples)\/[a-z0-9-]+\.png(?:\?v=\d+)?$/.test(path || "");
}

function renderChoices() {
  one("#choices").hidden = !results;
  if (!results) return;
  one("#choices-list").classList.add("consultant-choices");
  one("#choices-list").classList.toggle("three-choices", results.choices.length === 3);
  one("#choices-heading").textContent = `${results.choices.length} 套可选搭配`;
  one("#choices-summary").textContent = results.summary;
  const decision = results.decision;
  one("#selection-decision").hidden = !decision?.rows?.length;
  one("#decision-heading").textContent = decision?.historical ? "原方案选款复核" : "本轮选款依据";
  one("#decision-list").innerHTML = (decision?.rows || []).map(row =>
    `<div class="decision-row"><dt>${esc(row.label)}</dt><dd>${esc(row.detail)}</dd></div>`).join("");
  const analysis = results.consultant?.breakdown || [];
  one("#photo-breakdown").hidden = !analysis.length;
  one("#photo-breakdown-list").innerHTML = analysis.map(line => `<li>${esc(line)}</li>`).join("");
  const missing = results.consultant?.shortages || [];
  const empty = one("#consultant-empty");
  empty.hidden = !(missing.length && !results.choices.length);
  empty.innerHTML = empty.hidden ? "" : `<ul class="consultant-shortages">${missing.map(item =>
    `<li><strong>【缺货/建议补采】${esc(item.name)}</strong><span>${esc(item.detail)}</span></li>`).join("")}</ul>`;
  const references = results.references || [];
  const comparison = results.comparison;
  const review = comparison?.reviewed > 1 && !results.options?.reference ? `从 ${comparison.reviewed} 个案例筛选` : "";
  const referenceLabel = decision?.theme ? "器型与服务参考" : "采用";
  one("#choices-references").textContent = [review, references.length ? `${referenceLabel} ${references.map(item => item.name).join("、")}` : ""].filter(Boolean).join("，");
  renderComparison(comparison, references);
  renderImageMatches(results.imageMatches || []);
  one("#selection-status").textContent = results.choices.length ? selectedIndex === -1 ? "请先选一套"
    : `当前方案 ${selectedIndex + 1} / ${results.choices.length}` : "";
  one("#choices-notes").hidden = !results.notes.length;
  one("#choices-notes").innerHTML = results.notes.map(note => `<li>${esc(note)}</li>`).join("");
  one("#choices-list").innerHTML = results.choices.map(renderConsultantChoice).join("");
  renderPlanSourcing();
  updateSourcing(view, results?.sourcing);
}

function renderPlanSourcing() {
  const panel = one("#plan-sourcing");
  const displayed = selectedIndex === -1 ? results?.choices || [] : current ? [current] : [];
  const planGaps = displayed.flatMap(choice => (choice.shortages || []).filter(issue => !edits.removed.includes(issue.role)
      && !(current?.items || []).some(item => selectedIndex !== -1 && item.role === issue.role))
    .map(issue => ({...issue, plan: choice.name})));
  const weak = displayed.flatMap(choice => (choice.items || []).filter(item => item.sourcingIssue && !edits.locked[item.role])
    .map(item => ({...item.sourcingIssue, name: item.role_label, plan: choice.name})));
  const issues = [...(results?.shortages || []).filter(issue => !edits.removed.includes(issue.role)), ...planGaps, ...weak];
  const unique = [...new Map(issues.map(issue => [issue.sourcingKey ?? `${issue.plan || ""}-${issue.role || issue.name}`, issue])).values()];
  panel.hidden = !unique.length;
  one("#plan-sourcing-list").innerHTML = unique.map(issue => `<article class="sourcing-entry"><strong>${esc(issue.name)}${issue.plan ? ` · ${esc(issue.plan)}` : ""}</strong>
    <p class="small">${esc(issue.detail)}</p>${issue.sourcingKey !== undefined ? `<div data-sourcing-result="${esc(issue.sourcingKey)}"></div>` : ""}</article>`).join("");
  updateSourcing(panel, results?.sourcing);
}

function watchPlanSourcing() {
  const ticket = results?.sourcing?.id;
  void followSourcing(results?.sourcing, () => view.isConnected && results?.sourcing?.id === ticket, job => {
    results.sourcing = job;
    updateSourcing(view, job);
    remember();
  });
}

function renderConsultantChoice(choice, index) {
  const selected = index === selectedIndex;
  const categories = [
    { name: "核心主件", roles: ["plate", "share", "noodle", "soup", "tray"] },
    { name: "配套器皿", roles: ["bowl", "rice", "side", "cup", "water"] },
  ];
  const classify = role => categories.find(category => category.roles.includes(role))?.name || "细节补位";
  const sections = choice.sections || [...categories.map(category => category.name), "细节补位"].map(name => ({
    name, items: choice.items.filter(item => classify(item.role) === name).map(item => ({ ...item, name: item.role_label }))
  }));
  const coverage = choice.menuCoverage;
  const gaps = choice.shortages || [];
  return `<article class="work-panel consultant-choice${selected ? " active" : ""}">
    <header><p class="choice-reference">${esc(choice.label || `方案 ${index + 1}`)} · ${choice.items.length} 件${gaps.length ? ` · ${gaps.length} 项待补采` : ""}</p><h3>${esc(choice.name)}</h3>
      ${choice.priceLabel ? `<p class="muted small">${esc(choice.priceLabel)}</p>` : ""}
      ${choice.reference_detail ? `<p class="muted small">餐厅参考 ${esc(choice.reference_detail.name)}</p>` : ""}</header>
    ${choice.designIntent ? `<p class="pairing-intent"><strong>设计方向</strong> ${esc(choice.designIntent)}</p>` : ""}
    <p class="consultant-rationale">${esc(choice.rationale || choice.description)}</p>
    ${gaps.length ? `<section class="consultant-section"><h4>待补采款式</h4><ul>${gaps.map(issue => `<li class="consultant-missing"><strong>${esc(issue.name)}</strong><small>${esc(issue.detail)}</small>${issue.sourcingKey !== undefined ? `<div data-sourcing-result="${esc(issue.sourcingKey)}"></div>` : ""}</li>`).join("")}</ul></section>` : ""}
    ${coverage?.uncovered?.length ? `<p class="coverage-note"><strong>本轮未配对的菜单线索</strong> ${esc(coverage.uncovered.slice(0, 5).join("、"))}${coverage.uncovered.length > 5 ? ` 等 ${coverage.uncovered.length} 项` : ""}</p>` : ""}
    ${sections.filter(section => section.items.length).map(section => `<section class="consultant-section"><h4>${esc(section.name)}</h4>
      <ul>${section.items.map(item => {
        if (item.missing) return `<li class="consultant-missing"><strong>【缺货/建议补采】${esc(item.name)}</strong><small>${esc(item.detail)}</small></li>`;
        const selectedItem = choice.items.find(entry => entry.role === item.role) || item;
        return `<li><span class="photo">${photo(item.photo, item.title)}</span>
          <div class="consultant-item"><strong>${esc(item.name || item.role_label)} · ${esc(item.title)}</strong>
          <small>${esc(item.dimensions || item.facts || "规格待确认")} · ${esc(item.sku || "")}</small>
          <small class="consultant-item-reason"><strong>选款理由</strong> ${esc(selectedItem.selectionReason || item.detail || "按已登记仓库规格选用")}</small>
          ${selectedItem.pairingRelation ? `<small class="consultant-item-relation"><strong>方案关联</strong> ${esc(selectedItem.pairingRelation)}</small>` : ""}</div></li>`;
      }).join("")}</ul></section>`).join("")}
    <button class="button ${selected ? "tinted" : "primary"}" type="button" data-choice="${index}" aria-pressed="${selected}" ${choice.items.length ? "" : "disabled"}>
      ${selected ? "已选用" : choice.items.length ? "选用这套" : "等待补采"} <span aria-hidden="true">${selected ? "✓" : "→"}</span></button>
  </article>`;
}

function renderImageMatches(matches) {
  const container = one("#image-matches");
  container.hidden = !matches.length;
  if (!matches.length) return;
  one("#image-match-summary").textContent = `参考图选款依据 · ${matches.length} 处`;
  one("#image-match-list").innerHTML = matches.map(match => `<article class="image-match-row">
    <div><strong>${esc(configuration.roles[match.role])}${match.reference_number ? ` · 参考图 ${match.reference_number}` : ""}</strong><p class="muted small">${esc(match.evidence)}</p></div>
    <div class="image-match-products">${match.candidates.map(candidate => `<button type="button" class="replacement control"
      data-anchor-product="${esc(candidate.product)}" data-pick-role="${esc(match.role)}">
      <span class="photo">${photo(candidate.photo, candidate.name)}</span><strong>${esc(candidate.name)}</strong>
      <small>${esc([candidate.warehouse, candidate.series].join(" · "))}</small><small>查看规格并配套</small></button>`).join("")}</div>
  </article>`).join("");
}

function referenceSource(entry, label) {
  const url = entry?.source?.url || "";
  return /^https:\/\//.test(url) ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(label)} ↗</a>` : esc(label);
}

function renderComparison(comparison, used) {
  const details = one("#case-comparison");
  details.hidden = !comparison?.shortlist?.length;
  if (details.hidden) return;
  one("#comparison-summary").textContent = `查看本轮比对的 ${comparison.shortlist.length} 个案例`;
  const chosen = new Set(used.map(item => item.id));
  one("#comparison-cases").innerHTML = comparison.shortlist.map(match => {
    const entry = configuration.references.find(item => item.id === match.id);
    const title = referenceSource(entry, match.name);
    return `<article class="comparison-row"><p><strong>${title}</strong><small>${esc(match.place)}${chosen.has(match.id) ? "，已用于方案" : ""}</small></p>
      <p>${esc(match.basis.join("、"))}</p><p class="muted">${esc(entry?.selection || "")}</p></article>`;
  }).join("");
}

function renderPieces() {
  const items = current?.items || [];
  const count = Object.keys(edits.locked).length;
  const added = Object.keys(edits.added).length;
  const notes = [count ? `已锁定 ${count} 件` : "", added ? `已加选 ${added} 件` : ""].filter(Boolean);
  one("#pieces-heading").textContent = current && !current.draft ? "方案用到的仓库款式" : "预选仓库款式";
  one("#pieces-status").textContent = notes.length ? `${notes.join("，")}。重新筛选时保留这些规格。` :
    items.length ? "点图看细节。锁定后，重新筛选会保留同一款规格。" : "有指定款式时，可以先添加，再配方案。";
  one("#add-piece").disabled = items.length >= configuration.maxPieces;
  refilterButton.disabled = pending;
  const removed = one("#removed-pieces");
  removed.hidden = !edits.removed.length;
  removed.innerHTML = edits.removed.map(role => `<button class="button compact tinted" type="button" data-restore="${esc(role)}">恢复筛选 ${esc(configuration.roles[role])}</button>`).join("");
  one("#pieces-grid").innerHTML = items.length ? items.map(item => {
    const role = esc(item.role);
    const locked = edits.locked[item.role] === item.id;
    const measures = (item.facts || "").split(" / ");
    const capacity = /^\d+(?:\.\d+)?(?:e[+-]?\d+)? mL$/i.test(measures.at(-1)) ? measures.pop() : "";
    const dimensions = measures.join(" / ").trim();
    return `<article class="piece${locked ? " is-locked" : ""}">
    ${zoomable(item.photo, `${item.series} ${item.title}`)}
    <div class="piece-meta"><strong title="${esc(item.title)}">${esc(item.title)}</strong><small>${esc(item.role_label)}</small></div>
    <p class="piece-info">${esc([item.warehouse, item.series].filter(Boolean).join(" · "))} · <span class="numeric">${esc(item.sku || (item.internal_code ? `自编编号 ${item.internal_code}` : `货号待核 / PDF ${item.source_page} 页`))}</span></p>
    <p class="piece-dimensions">
      <span>${dimensions ? `尺寸 <strong class="numeric">${esc(dimensions)}</strong>` : "尺寸待核"}</span>
      ${capacity ? `<span>容量 <strong class="numeric">${esc(capacity)}</strong></span>` : ""}
    </p>
    ${item.sizeNote ? `<p class="piece-flags">${esc(item.sizeNote)}</p>` : ""}
    ${item.basis ? `<p class="piece-flags"><strong>${esc(item.basis)}</strong></p>` : ""}
    ${item.matchReview?.checks ? `<p class="piece-flags"><strong>${esc(Object.keys(item.matchReview.checks).join(" · "))}已通过</strong></p>` : ""}
    ${item.selectionReason ? `<p class="piece-reason"><strong>选款理由</strong>${esc(item.selectionReason)}</p>` : ""}
    ${item.pairingRelation ? `<p class="piece-relation"><strong>方案关联</strong>${esc(item.pairingRelation)}</p>` : ""}
    <p class="piece-flags">${esc(item.stockLabel)}${edits.added[item.role] ? "<strong>已加选</strong>" : ""}</p>
    <div class="piece-controls"><button class="text-button" type="button" data-piece="${role}">规格</button>
      <button class="text-button" type="button" data-replace="${role}" ${locked ? "disabled" : ""}>更换</button>
      <button class="text-button" type="button" data-lock="${role}" aria-pressed="${locked}">${locked ? "已锁定" : "锁定"}</button>
      <button class="text-button danger" type="button" data-remove="${role}" ${locked ? "disabled" : ""}>移除</button></div>
      <button class="button compact tinted piece-anchor" type="button" data-anchor-role="${role}">以此款配套</button>
      ${item.sourcingIssue?.sourcingKey && !locked ? `<section class="piece-sourcing"><strong>1688 替换候选</strong>
        <p class="small">${esc(item.sourcingIssue.detail)}</p><div data-sourcing-result="${esc(item.sourcingIssue.sourcingKey)}"></div></section>` : ""}</article>`;
  }).join("") : '';
  updateSourcing(one("#pieces-grid"), results?.sourcing);
}

function renderSelected() {
  renderPieces();
  renderPlanSourcing();
  setButtonProgress(generateButton);
  one("#composition").hidden = !current || current.draft;
  if (!current || current.draft) return;
  const art = validImage(current.art?.image) ? current.art : null;
  delete boardStage.dataset.progress;
  boardStage.setAttribute("aria-busy", "false");
  stageStatus.classList.remove("stage-error");
  one("#board-heading").textContent = current.name;
  one("#board-description").textContent = current.rationale || current.description || "";
  const switches = one("#board-switch");
  switches.hidden = selectedIndex < 0 || (results?.choices.length ?? 0) < 2;
  switches.innerHTML = switches.hidden ? "" : results.choices.map((choice,index) =>
    `<button type="button" class="button compact${selectedIndex === index ? " tinted" : ""}" data-choice="${index}"
      aria-pressed="${selectedIndex === index}" title="${esc(choice.name)}">方案 ${index+1}</button>`).join("");
  const reference = current.reference && configuration.references.find(item => item.id === current.reference);
  const source = one("#board-reference");
  source.hidden = !reference;
  source.innerHTML = reference ? `${current.theme ? "器型与服务参考" : "参考"} ${referenceSource(reference, reference.name)}。${current.theme ? esc(current.theme + "配色依据客户主题需求。") : esc(reference.selection)}` : "";
  one("#board-count").textContent = `${current.items.length} 件餐具 · ${new Set(current.items.map(item => item.series)).size} 个系列`;
  generateButton.disabled = !configuration.engine || !current.items.length;
  one("#save-look").disabled = !current.items.length;
  exportButton.hidden = !configuration.selectionExport;
  exportButton.disabled = exporting || !current.items.length;
  one("#generate-label").textContent = art?.source === "ai" ? "重新生成 AI 展开图" : "生成 AI 展开图";
  one("#open-art").hidden = !art;
  if (art) {
    boardStage.innerHTML = `<img src="${art.image}" alt="${esc(current.name)} AI 白底展开图">`;
    stageStatus.textContent = art.source === "ai" ? "导出 Excel 时会附上这张展开图。" : "AI 摆台效果 · 实物规格见仓库明细";
  } else {
    boardStage.innerHTML = `<div class="empty"><strong>已选定搭配</strong><span>${configuration.engine
      ? "确认下方款式后，可生成约 45° 视角的白底展开图。"
      : "已选款式可继续查看和保存，在线生图等待服务配置。"}</span></div>`;
    stageStatus.textContent = "";
  }
}

function pinMap() {
  return { ...edits.added, ...edits.locked };
}

function fixedItems() {
  const pinned = pinMap();
  return (current?.items || []).filter(item => pinned[item.role] === item.id);
}

function keepEdits(items) {
  const fixed = fixedItems();
  const productIds = new Set(fixed.map(item => item.product_id));
  const pinned = pinMap();
  const eligible = items.filter(item => !edits.removed.includes(item.role) && !pinned[item.role] && !productIds.has(item.product_id));
  const byRole = new Map([...eligible, ...fixed].map(item => [item.role, item]));
  return Object.keys(configuration.roles).map(role => byRole.get(role)).filter(Boolean);
}

function choose(index) {
  if (!results?.choices[index] || index === selectedIndex) return;
  generationRequest += 1;
  selectedIndex = index;
  const chosen = structuredClone(results.choices[index]);
  current = { ...chosen, items: keepEdits(chosen.items) };
  const adjusted = !matchesPicks(current.items, chosen.picks);
  if (adjusted) {
    current.rationale = "已结合锁定、加选及移除条件调整款式，逐件选择依据见下方。";
    for (const item of current.items) {
      if (chosen.picks?.[item.role] !== item.id) item.selectionReason = "按手动指定的规格保留，用作本套配套基准。";
      item.pairingRelation = "";
    }
  }
  renderChoices();
  renderSelected();
  remember();
  restoreBoard();
  if (adjusted) void refreshCurrentEvidence();
  one("#board-heading").focus({ preventScroll: true });
  one("#work-content").scrollIntoView({ block: "nearest" });
}

async function ask(event) {
  event.preventDefault();
  if (!configuration || pending || clearingChat) return;
  const refiltering = event.currentTarget === refilterButton;
  const lookup = event.submitter === lookupButton;
  const button = refiltering ? refilterButton : lookup ? lookupButton : recommendButton;
  const target = refiltering ? "#refilter-error" : "#demand-error";
  const requirements = input.value.trim();
  const likelyLookup = lookup || (!refiltering && /货号|编号|款号|SKU|多少钱|库存|产品资料|什么规格/i.test(requirements)
    && /多少|什么|哪些?|看|查|给我|告诉|发我|[？?]/.test(requirements));
  const photos = referencePhotos;
  const mode = photoMode();
  const continuing = chatTurns.some(turn => turn.status === "ready" && turn.kind !== "lookup");
  if (lookup && !requirements) {
    message(target, "请输入要查询的款名、货号或产品编号。");
    input.focus();
    return;
  }
  if (!likelyLookup && requirements.length < 2 && !photos.length && !continuing && !(mode && Object.keys(pinMap()).length)) {
    message(target, configuration.referenceFiles ? "请填写搭配需求，或添加参考图、菜单。" : "请在上方填写搭配需求，例如菜品、颜色或餐具种类。");
    input.focus();
    return;
  }
  const options = criteria();
  if (!likelyLookup && rangeMode.value === "single" && !options.series) {
    message(target, "请选择要筛选的单一系列。");
    seriesSelect.focus();
    return;
  }
  const previous = Object.fromEntries((current?.items || []).map(item => [item.role, item.id]));
  const token = ++suggestionRequest;
  const submitted = JSON.stringify(options);
  const changed = () => input.value.trim() !== requirements || referencePhotos !== photos || JSON.stringify(criteria()) !== submitted
    || photoMode() !== mode;
  message("#demand-error");
  message("#refilter-error");
  pending = true;
  recommendButton.disabled = true;
  lookupButton.disabled = true;
  refilterButton.disabled = true;
  renderChat();
  setButtonProgress(button, likelyLookup ? "查询中…" : "筛选中…");
  form.setAttribute("aria-busy", "true");
  one("#demand-status").textContent = "正在理解需求并核对仓库款式…";
  if (refiltering) one("#pieces-status").textContent = "正在按上方需求、锁定款和加选款重新筛选…";
  try {
    const id = await ensureConversation();
    while (!likelyLookup && !changed() && photos.some(referenceBusy)) {
      setButtonProgress(button, "等待参考资料…");
      one("#demand-status").textContent = "参考资料在后台并行识别，完成后继续选款。";
      await new Promise(resolve => window.setTimeout(resolve, 1400));
      await refreshConversation();
    }
    if (changed()) {
      one("#demand-status").textContent = "筛选条件已修改，可用当前条件重新筛选。";
      return;
    }
    setButtonProgress(button, likelyLookup ? "查询中…" : "筛选中…");
    const files = photos.filter(photo => photo.persisted && photo.status === "ready").map(photo => photo.id);
    const legacy = photos.filter(photo => photo.analysis && !photo.id).map(photo => photo.analysis);
    const ready = files.length + legacy.length;
    if (!likelyLookup && !ready && !continuing && requirements.length < 2 && !(mode && Object.keys(pinMap()).length))
      throw new Error("请重试参考资料，或先补充本轮文字需求。");
    if (ready) one("#demand-status").textContent = `正在结合 ${ready} 份参考资料从仓库选款。`;
    const requestId = crypto.randomUUID().replaceAll("-", "");
    let found;
    try {
      found = await send("/api/workbench/recommend", "POST", { requirements, options, previous, conversation: id,
        intent: lookup ? "lookup" : refiltering ? "pair" : "", references: files, visual_references: legacy,
        requestId, deferred: true, ...(mode ? { consultant: {} } : {}) });
    } catch (error) {
      if (likelyLookup || (error.status && ![502, 503, 504].includes(error.status))) throw error;
      found = { kind: "matching", turnId: requestId };
    }
    if (found.kind === "matching") {
      const turnId = found.turnId;
      const deadline = Date.now() + 480000;
      let missed = 0;
      while (Date.now() < deadline && token === suggestionRequest && !changed()) {
        await new Promise(resolve => window.setTimeout(resolve, 1500));
        let state;
        try {
          state = await api(`/api/workbench/chat/${id}?result=${turnId}`);
          missed = 0;
        } catch (error) {
          if (error.status === 404 && ++missed >= 5) throw error;
          if (error.status && ![404, 502, 503, 504].includes(error.status)) throw error;
          continue;
        }
        if (state.status === "failed") throw new Error(state.error || "本轮搭配未完成。");
        if (state.status === "ready" && state.result) {
          found = state.result;
          break;
        }
        one("#demand-status").textContent = "正在核验餐具的器型、颜色、纹路及搭配关系…";
      }
      if (token !== suggestionRequest || changed()) return;
      if (found.kind === "matching") throw new Error("本轮仍在服务器处理，可在本次对话中查看完成后的方案。");
    }
    if (token !== suggestionRequest) return;
    if (changed()) {
      one("#demand-status").textContent = "筛选条件已修改，可用当前条件重新筛选。";
      return;
    }
    if (found.kind === "lookup") {
      input.value = "";
      one("#demand-status").textContent = "仓库查询结果已加入本次对话。";
      await refreshConversation();
      remember();
      return;
    }
    if (found.options) applyCriteria(found.options);
    const kept = fixedItems();
    generationRequest += 1;
    results = { ...found, requirements };
    selectedIndex = -1;
    current = kept.length ? { profile: "restaurant-mix", draft: true, items: kept, options: criteria() } : null;
    input.value = "";
    const prefix = ready ? `已结合 ${ready} 份资料，` : "已";
    const failed = photos.filter(photo => photo.status === "failed").length;
    one("#demand-status").textContent = `${prefix}从仓库筛出 ${found.choices.length} 套可选搭配。${failed ? `另有 ${failed} 份资料可重试。` : ""}`;
    renderChoices();
    renderSelected();
    watchPlanSourcing();
    remember();
    if (refiltering) one("#choices").scrollIntoView({ block: "nearest" });
  } catch (error) {
    if (token === suggestionRequest && !changed()) {
      one("#demand-status").textContent = "可以调整需求后再匹配。";
      message(target, error.message);
    }
  } finally {
    if (token === suggestionRequest) {
      pending = false;
      setButtonProgress(button);
      recommendButton.disabled = false;
      lookupButton.disabled = false;
      showPairingMode();
      renderPieces();
      form.setAttribute("aria-busy", "false");
      renderChat();
      refreshConversation().catch(() => {});
    }
  }
}

function savedLooks() {
  if (!configuration) return;
  const entries = configuration.saved;
  dialog("已保存方案", "", entries.length ? `<div class="saved-list">${entries.map(item =>
    `<button class="saved-look control" type="button" data-saved="${esc(item.id)}"><strong>${esc(item.name)}</strong>
      <small>${esc(item.description || item.requirements || "仓库搭配")}</small><span aria-hidden="true">→</span></button>`).join("")}</div>`
    : '<div class="empty">选定一套后，点击「另存方案」即可留档。</div>');
}

function renderReferenceCatalog() {
  const search = one("#case-search").value.trim().toLocaleLowerCase();
  const rows = configuration.references.filter(item => !search || [item.name, item.place, item.region, item.scene, item.observation,
    ...Object.keys(item.matches)].some(value => value.toLocaleLowerCase().includes(search)));
  if (!rows.length) {
    one("#reference-cases").innerHTML = '<div class="empty">没有匹配的餐厅案例。</div>';
    return;
  }
  one("#reference-cases").innerHTML = `<table class="reference-table"><thead><tr><th scope="col">餐厅</th><th scope="col">摆台观察</th><th scope="col">仓库选品要点</th><th scope="col">操作</th></tr></thead>
    <tbody>${rows.map(item => `<tr><td><strong>${esc(item.name)}</strong><small>${esc(item.place)}</small></td>
      <td>${esc(item.observation)}<small>${referenceSource(item, item.source.label)}</small></td>
      <td>${esc(item.selection)}</td><td><button class="button compact" type="button" data-reference="${esc(item.id)}" aria-pressed="${item.id === referenceSelect.value}">${item.id === referenceSelect.value ? "已采用" : "用作参考"}</button></td></tr>`).join("")}</tbody></table>`;
}

function showReferences() {
  if (!configuration) return;
  renderReferenceCatalog();
  if (!referenceDialog.open) referenceDialog.showModal();
}

async function openSaved(button) {
  const token = ++modalRequest;
  const status = one("#work-dialog-subheading");
  status.textContent = "正在读取方案…";
  button.disabled = true;
  try {
    const saved = await api(`/api/workbench/scheme/${button.dataset.saved}`);
    if (token !== modalRequest || !workDialog.open) return;
    selectedIndex = -1;
    generationRequest += 1;
    current = saved;
    results = null;
    input.value = saved.requirements || "";
    setReferencePhotos([]);
    applyCriteria(saved.options);
    workDialog.close();
    renderChoices();
    renderSelected();
    remember();
    restoreBoard();
    one("#board-heading").focus();
  } catch (error) {
    if (token === modalRequest) status.textContent = error.message;
  } finally {
    button.disabled = false;
  }
}

function saveLookForm() {
  if (!current || current.draft || !current.items.length) return;
  dialog("另存搭配方案", "", `<form class="form-stack" id="save-look-form">
    <label class="form-field">方案名称<input name="name" class="field" maxlength="34" value="${esc(current.name)}" required></label>
    <label class="form-field">用途或备注<textarea name="description" class="field" maxlength="180">${esc(current.description)}</textarea></label>
    <p class="inline-error" id="save-error" role="alert" hidden></p><div class="dialog-footer"><button type="button" data-close class="button">取消</button>
    <button type="submit" class="button primary with-progress">保存方案</button></div></form>`);
}

async function saveLook(saveForm) {
  if (!current || current.draft) return;
  const button = one('[type="submit"]', saveForm);
  if (button.disabled) return;
  button.disabled = true;
  setButtonProgress(button, "保存中…");
  const alert = one("#save-error", saveForm);
  alert.hidden = true;
  try {
    const picks = Object.fromEntries(current.items.map(item => [item.role, item.id]));
    const data = Object.fromEntries(new FormData(saveForm));
    const options = { series: current.options?.series || "", warehouse: current.options?.warehouse || "",
      material_group: current.options?.material_group || "", reference: current.options?.reference || "", ...edits };
    const { id, name, description, requirements } = await send("/api/workbench/scheme", "POST", {
      ...explanationRequest(), ...data, profile: current.profile, requirements: current.requirements || "", picks, options,
    });
    configuration.saved.unshift({ id, name, description, requirements });
    if (saveForm.isConnected) workDialog.close();
    toast("已保存到搭配方案");
  } catch (error) {
    if (saveForm.isConnected && workDialog.open) {
      alert.textContent = error.message;
      alert.hidden = false;
    } else toast(error.message, "error");
  } finally {
    setButtonProgress(button);
    button.disabled = false;
  }
}

function showPiece(role) {
  const item = current?.items.find(value => value.role === role);
  if (!item) return;
  dialog(item.title, `${item.series} / ${item.role_label}`, `<div class="dialog-photo-layout">
    ${zoomable(item.photo, `${item.series} ${item.title}`)}<div class="form-stack"><div><h3>${esc(item.sku || (item.internal_code ? `自编编号 ${item.internal_code}` : "货号待核"))}</h3>
      <p class="small muted">${esc(item.facts || "规格待确认")}</p></div><p class="small muted">${esc(item.stockLabel)} · PDF ${item.source_page} 页</p>
      <div><button class="button primary" type="button" data-replace="${role}" ${edits.locked[role] ? "disabled" : ""}>更换这个位置</button></div></div></div>`);
}

async function loadReplacements(role, query = "", page = 1) {
  const ticket = ++modalRequest;
  const target = one("#replacement-results");
  const picker = one("#replacement-search");
  const operation = picker.dataset.operation;
  const series = picker.dataset.series;
  const warehouse = picker.dataset.warehouse || "";
  const materialGroup = picker.dataset.materialGroup || "";
  const button = one('button[type="submit"]', picker);
  button.disabled = true;
  setButtonProgress(button, "查询中…");
  target.textContent = "正在查询仓库…";
  try {
    const data = await api(`/api/workbench/replacements?${new URLSearchParams({ role, q: query, page, limit: 12, series, warehouse, material_group: materialGroup })}`);
    if (ticket !== modalRequest || !target.isConnected) return;
    const records = data.items.filter(item => photoURL(item.photo));
    target.innerHTML = records.length ? `<div class="replacement-list">${records.map(item => `<button class="replacement control" type="button" data-pick-id="${item.id}" data-pick-role="${role}" data-operation="${operation}" data-series="${esc(series)}" data-warehouse="${esc(warehouse)}">
      <span class="photo">${photo(item.photo, item.title)}</span><strong>${esc(item.title)}</strong><small>${esc([item.warehouse, item.series, item.first_sku || (item.first_internal_code ? `自编编号 ${item.first_internal_code}` : "货号待核")].filter(Boolean).join(" · "))}</small></button>`).join("")}</div>`
      : '<div class="empty">没有符合条件的款式。可以换一种餐具或调整搜索关键词。</div>';
    pagination(one("#replacement-pager"), data.page, data.limit, data.total);
  } catch (error) {
    if (ticket === modalRequest && target.isConnected) target.textContent = error.message;
  } finally {
    if (ticket === modalRequest) {
      setButtonProgress(button);
      button.disabled = false;
    }
  }
}

function pickPiece(operation, role) {
  const adding = operation === "add";
  if (!adding && (!current || edits.locked[role])) return;
  const occupied = new Set((current?.items || []).map(item => item.role));
  const available = Object.keys(configuration.roles).filter(key => !occupied.has(key));
  if (adding && !available.length) return;
  if (adding && !available.includes(role)) role = available.includes("extra") ? "extra" : available[0];
  const replacingSeries = current?.options?.series || "";
  const series = adding ? replacingSeries || criteria().series : replacingSeries;
  const warehouse = current?.options?.warehouse || (adding ? criteria().warehouse : "");
  const materialGroup = current?.options?.material_group || (adding ? criteria().material_group : "");
  if (rangeMode.value === "single" && !series && adding) {
    message("#refilter-error", "请先在上方选择一个系列，再从该系列添加餐具。");
    seriesSelect.focus();
    return;
  }
  const selector = adding ? `<label class="form-field pick-role-field">餐具位置<select id="pick-role" class="field">
    ${available.map(key => `<option value="${esc(key)}" ${key === role ? "selected" : ""}>${esc(configuration.roles[key])}</option>`).join("")}</select></label>` : "";
  dialog(adding ? "从仓库添加餐具" : `更换${configuration.roles[role]}`,
    series || warehouse || materialGroup ? `在「${[materialGroup, warehouse, series].filter(Boolean).join(" / ")}」内搜索。` : "按货号、款式或系列名称搜索。",
    `${selector}<form class="replacement-search" id="replacement-search" data-role="${role}" data-operation="${operation}" data-series="${esc(series)}" data-warehouse="${esc(warehouse)}" data-material-group="${esc(materialGroup)}">
    <label class="sr-only" for="replacement-input">搜索仓库款式</label><input id="replacement-input" class="field" type="search" maxlength="120" placeholder="例如 BD001 或 沙金">
    <button class="button tinted with-progress" type="submit">搜索</button></form><div id="replacement-results"></div><nav id="replacement-pager" class="pagination" aria-label="替换款式分页"></nav>`);
  loadReplacements(role);
}

function variantFacts(variant) {
  return [variant.inch_ok && variant.inches ? `${variant.inches} 英寸` : "",
    variant.actual_ok && variant.actual, variant.volume_ok && variant.volume ? `${variant.volume} mL` : ""].filter(Boolean).join(" / ");
}

async function chooseVariant(productId, role, operation, series, warehouse) {
  const adding = operation === "add";
  const anchoring = operation === "anchor";
  const ticket = ++modalRequest;
  dialog("选择餐具规格", "", '<div class="empty">正在加载规格…</div>');
  try {
    const product = await api(`/api/admin/item/${productId}`);
    if (ticket !== modalRequest || !workDialog.open) return;
    const strict = configuration.photoConsultant && (photoMode() || anchoring);
    const variants = strict ? product.variants.filter(spec => spec.sku?.trim() && !spec.skuCaution && !spec.skuIssue
      && (spec.stock === null || spec.stock > 0)) : product.variants;
    if (!variants.length) {
      dialog(product.title, "", '<div class="empty">当前范围内没有可用货号，请返回继续选款。</div>');
      return;
    }
    dialog(product.title, product.series, `<div class="dialog-photo-layout">${zoomable(product.photo, `${product.series} ${product.title}`)}
      <form id="choose-variant"><h3>选择规格</h3><div class="detail-choices">${variants.map((variant, position) => `<label class="size-option control"><input type="radio" name="variant" value="${variant.id}" ${position === 0 ? "checked" : ""}><span>
        <strong>${esc(variant.sku || "货号待核")}</strong><small>${esc(variantFacts(variant) || "规格待确认")}</small></span></label>`).join("")}</div>
      <p class="inline-error" id="replace-error" role="alert" hidden></p>
      <div class="dialog-footer"><button class="button" type="button" ${anchoring ? "data-close" : `data-picker-back="${role}" data-operation="${operation}"`}>返回</button>
      <button class="button primary" type="submit">${anchoring ? "锁定此款并配套" : adding ? "添加到方案" : "应用到方案"}</button></div></form></div>`);
    one("#choose-variant").addEventListener("submit", event => {
      event.preventDefault();
      if (!anchoring && ((!adding && !current) || edits.locked[role])) return;
      const id = new FormData(event.currentTarget).get("variant");
      const spec = variants.find(variant => variant.id === id);
      const items = current?.items || [];
      const index = items.findIndex(item => item.role === role);
      if (!spec || (!anchoring && (adding ? index >= 0 : index < 0))) return;
      if (series && product.series !== series) {
        message("#replace-error", "这件餐具不属于指定系列。请重新挑选。");
        return;
      }
      if (warehouse && product.warehouse !== warehouse) {
        message("#replace-error", "这件餐具不属于指定仓库。请重新挑选。");
        return;
      }
      if (items.some(item => item.role !== role && item.product_id === product.id)) {
        message("#replace-error", "这个款式已经在方案里，请换用其他款式。");
        return;
      }
      const label = role === "accent" ? (product.category === "sauce" ? "蘸料碟" : "筷架") : configuration.roles[role];
      const picked = { role, role_label: label, id, product_id: product.id, title: product.title, category: product.category,
        warehouse: product.warehouse, material_group: product.material_group, series: product.series, sku: spec.sku, internal_code: spec.internal_code,
        facts: variantFacts(spec), stockLabel: spec.stock === null ? "库存待登记" : `已登记 ${spec.stock} 件`,
        photo: product.photo, source_page: product.source_page,
        selectionReason: anchoring ? "已手动指定此规格作为后续配套基准。" :
          adding ? "按手动加选的需求保留此规格。" : "按手动更换的选择使用此规格。" };
      if (!current) current = { profile: "restaurant-mix", draft: true, items: [], options: criteria() };
      if (anchoring) {
        if (index < 0) current.items.push(picked);
        else current.items[index] = picked;
        if (edits.added[role]) edits.added[role] = id;
        workDialog.close();
        changedItems();
        matchAround(role);
        return;
      } else if (adding) {
        current.items.push(picked);
        edits.removed = edits.removed.filter(removed => removed !== role);
        edits.added[role] = id;
      } else {
        current.items[index] = picked;
        if (edits.added[role]) edits.added[role] = id;
      }
      workDialog.close();
      changedItems();
      toast(adding ? "已添加，重新筛选时保留该规格" : "已更换餐具");
    });
  } catch (error) {
    if (ticket === modalRequest) dialog("规格读取失败", "", `<div class="empty">${esc(error.message)}</div>`);
  }
}

function changedItems() {
  generationRequest += 1;
  if (current) {
    current.art = null;
    current.rationale = "已按手动选款调整方案，逐件选择依据见下方。";
    for (const item of current.items) item.pairingRelation = "";
  }
  renderSelected();
  remember();
  void refreshCurrentEvidence();
}

function removePiece(role) {
  const item = current?.items.find(candidate => candidate.role === role);
  if (!item || edits.locked[role]) return;
  current.items = current.items.filter(item => item.role !== role);
  delete edits.added[role];
  if (!edits.removed.includes(role)) edits.removed.push(role);
  changedItems();
  toast(`已移除${item.role_label}`);
}

function toggleLock(role) {
  const item = current?.items.find(item => item.role === role);
  if (!item) return;
  if (edits.locked[role]) delete edits.locked[role];
  else edits.locked[role] = item.id;
  renderPieces();
  one(`[data-lock="${role}"]`)?.focus();
  remember();
  toast(edits.locked[role] ? `已锁定${item.role_label}，重新筛选时保留此规格` : `已解锁${item.role_label}`);
}

function matchAround(role) {
  const item = current?.items.find(value => value.role === role);
  if (!item || pending) return;
  if (configuration.photoConsultant) {
    pairingMode.value = "photo";
    showPairingMode();
  }
  edits.locked[role] = item.id;
  edits.removed = edits.removed.filter(removed => removed !== role);
  if (!input.value.trim()) input.value = `保留已选的${item.role_label}，以这款为基准从仓库配套。`;
  renderPieces();
  remember();
  refilterButton.click();
}

function boardRequest() {
  const { profile, requirements } = current;
  const picks = Object.fromEntries(current.items.map(item => [item.role, item.id]));
  return { profile, picks, requirements: requirements || "" };
}

function explanationRequest() {
  return { ...boardRequest(), options: criteria(), conversation: current.contextChat || conversation || undefined,
    turnId: current.contextTurn || undefined, schemeId: current.id || undefined };
}

async function refreshCurrentEvidence() {
  if (!current || current.draft || !current.items.length) return;
  const snapshot = current;
  const request = explanationRequest();
  try {
    const review = await send("/api/workbench/explain", "POST", request);
    if (snapshot !== current || !matchesPicks(current.items, request.picks)) return;
    applySelectionEvidence(current, review);
    current.picks = request.picks;
    renderPieces();
    one("#board-description").textContent = current.rationale;
    remember();
  } catch (error) {
    if (snapshot === current && matchesPicks(current.items, request.picks)) {
      one("#board-description").textContent = "已调整选款，配套关系暂时无法复核。" + error.message;
    }
  }
}

async function exportSelection() {
  if (!current || current.draft || !current.items.length || exporting) return;
  const request = explanationRequest();
  exporting = true;
  exportButton.disabled = true;
  setButtonProgress(exportButton, "导出中…");
  try {
    const response = await fetch("/api/workbench/export", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(request),
    });
    if (!response.ok) {
      const error = await response.json().catch(() => null);
      throw new Error(error?.error || "Excel 导出失败，请重试。");
    }
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = "餐具搭配汇总.xlsx";
    document.body.append(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 30000);
  } catch (error) {
    toast(error.message, "error");
  } finally {
    exporting = false;
    setButtonProgress(exportButton);
    exportButton.disabled = !current || current.draft || !current.items.length;
  }
}

function showBoardProgress(job) {
  const queued = job?.status === "queued";
  const mode = job?.markingNames ? "marking-names" : job?.reviewing ? "reviewing" : job?.checkingFinish ? "retrying" : job?.status || "submitting";
  const progress = queued ? `queued:${job.position}` : mode;
  if (boardStage.dataset.progress === progress) return;
  boardStage.dataset.progress = progress;
  const queueLabel = `排队第 ${job?.position} 位`;
  const stages = {
    "marking-names": ["标注名称中…", "正在定位图中餐具", "逐件对应右下角的尺寸。"],
    reviewing: ["核对款式中…", "正在逐件对照仓库实拍", "核对器型、颜色、花纹和件数。"],
    retrying: ["按实拍重试…", "正在按原图修正", "初稿未通过款式校验，正在重新生成。"],
    running: ["生成中…", "AI 正在生图", "按所选实物照片生成约 45° 视角的白底展开图。"],
    submitting: ["提交中…", "正在提交生图任务", "返回本页可继续查看进度。"],
  };
  const [label, title, detail] = queued ? [queueLabel, queueLabel, "轮到后会自动开始，队位会随进度更新。"] : stages[mode];
  generateButton.disabled = true;
  setButtonProgress(generateButton, label);
  boardStage.setAttribute("aria-busy", "true");
  stageStatus.classList.remove("stage-error");
  stageStatus.textContent = queued ? `${queueLabel}，轮到后自动开始。` : detail;
  if (!current.art) {
    boardStage.innerHTML = `<div class="empty"><strong>${esc(title)}</strong><span>${detail}</span></div>`;
  }
}

async function followBoard(job, token, preview) {
  while ((job.status === "queued" || job.status === "running") && token === generationRequest) {
    showBoardProgress(job);
    await new Promise(resolve => setTimeout(resolve, 2000));
    if (token === generationRequest) job = await api(`/api/workbench/render/${job.key}`);
  }
  if (token !== generationRequest) return;
  if (job.status !== "ready" || !validImage(job.image)) throw new Error(job.message || "AI 生图暂时未完成，请重试。");
  current.art = { image: job.image, source: "ai" };
  renderSelected();
  remember();
  if (preview) openArt();
}

function showBoardError(error, token) {
  if (token !== generationRequest) return;
  renderSelected();
  stageStatus.classList.add("stage-error");
  stageStatus.textContent = error.message;
}

async function restoreBoard() {
  if (!configuration.renderLookup || !current || current.draft || !current.items.length) return;
  const token = generationRequest;
  let job;
  try { job = await send("/api/workbench/render", "POST", { ...boardRequest(), lookup: true }); }
  catch { return; }
  if (token !== generationRequest || job.status === "missing") return;
  if (job.status === "needs_review") {
    delete current.art;
    showBoardError(new Error(job.message), token);
    remember();
    return;
  }
  try { await followBoard(job, token, false); }
  catch (error) { showBoardError(error, token); }
}

async function generateBoard() {
  if (generateButton.disabled || !current || current.draft || !current.items.length || !configuration.engine) return;
  const token = ++generationRequest;
  const refresh = current.art?.source === "ai";
  showBoardProgress();
  try {
    const job = await send("/api/workbench/render", "POST", { ...boardRequest(), refresh });
    await followBoard(job, token, true);
  } catch (error) {
    showBoardError(error, token);
  }
}

function openArt() {
  if (!validImage(current?.art?.image)) return;
  one("#download-subheading").textContent = current.name;
  const filename = `${current.name}-AI展开图.png`.replace(/[\\/:*?"<>|]/g, "-");
  one("#download-body").innerHTML = `<img class="download-img" src="${current.art.image}" alt="${esc(current.name)} AI 白底展开图">
    <div class="dialog-footer"><a class="button primary" href="${current.art.image}" download="${esc(filename)}">下载 PNG <span aria-hidden="true">↓</span></a></div>`;
  if (!downloadDialog.open) downloadDialog.showModal();
}

workDialog.addEventListener("close", () => { modalRequest += 1; });
downloadDialog.addEventListener("close", () => { one("#download-body").replaceChildren(); });
form.addEventListener("submit", ask);
refilterButton.addEventListener("click", ask);

function settingsChanged() {
  message("#demand-error");
  message("#refilter-error");
  if (pending || results || current) one("#demand-status").textContent = "需求、图片或范围已修改，可用当前条件重新筛选。";
  renderChat();
  remember();
}

async function archiveConversation() {
  if (archiveButton.disabled) return;
  clearingChat = true;
  renderReferencePhotos();
  recommendButton.disabled = true;
  try {
    const id = await ensureConversation();
    await send(`/api/workbench/chat/${id}/archive`, "POST", {
      draft: input.value.trim(), options: criteria(), picks: Object.fromEntries((current?.items || []).map(item => [item.role, item.id])),
      legacy: referencePhotos.filter(photo => photo.analysis && !photo.id).map(photo => photo.analysis),
    });
    generationRequest += 1;
    suggestionRequest += 1;
    window.clearTimeout(chatPoll);
    chatPoll = null;
    conversation = "";
    chatTurns = [];
    current = null;
    results = null;
    selectedIndex = -1;
    input.value = "";
    applyCriteria();
    setReferencePhotos([]);
    renderChoices();
    renderSelected();
    remember();
    message("#demand-error");
    message("#refilter-error");
    one("#demand-status").textContent = "已归档这次对话和参考资料，可以开始新的搭配。";
    input.focus();
  } catch (error) {
    message("#demand-error", error.message);
  } finally {
    clearingChat = false;
    recommendButton.disabled = false;
    renderReferencePhotos();
  }
}

archiveButton.addEventListener("click", archiveConversation);
photoButton.addEventListener("click", () => photoInput.click());
photoInput.addEventListener("change", () => {
  const files = [...photoInput.files];
  photoInput.value = "";
  if (!files.length || !configuration?.referenceFiles || clearingChat) return;
  const { types, maxBytes, maxCount } = configuration.referenceFiles;
  const inferMime = file => file.type || ({ jpg: "image/jpeg", jpeg: "image/jpeg", png: "image/png", webp: "image/webp", pdf: "application/pdf" })[file.name.split(".").pop().toLowerCase()];
  const valid = files.map(file => ({ file, media_type: inferMime(file) })).filter(({ file, media_type }) =>
    types.includes(media_type) && file.size && file.size <= maxBytes);
  const remaining = maxCount - referencePhotos.length;
  const photos = valid.slice(0, remaining).map(({ file, media_type }) => ({ file, media_type, name: file.name.slice(0, 160),
    id: crypto.randomUUID().replaceAll("-", ""), url: media_type.startsWith("image/") ? URL.createObjectURL(file) : "", status: "queued" }));
  if (photos.length) {
    setReferencePhotos([...referencePhotos, ...photos]);
    settingsChanged();
  }
  const notices = [];
  if (files.length > valid.length) notices.push(`${files.length - valid.length} 份未添加。请选择每份 10 MB 以内的 JPG、PNG、WebP 或 PDF 文件。`);
  if (valid.length > remaining) notices.push(`最多添加 ${maxCount} 份，超出的 ${valid.length - remaining} 份未添加。`);
  message("#reference-photo-error", notices.join(" "));
  void Promise.allSettled(photos.map(uploadReference));
});
photoList.addEventListener("click", async event => {
  const retry = event.target.closest("button[data-retry-photo]");
  if (retry) {
    const entry = referencePhotos[Number(retry.dataset.retryPhoto)];
    if (entry && !entry.uploading && !clearingChat) await uploadReference(entry);
    return;
  }
  const button = event.target.closest("button[data-remove-photo]");
  if (!button || clearingChat) return;
  const entry = referencePhotos[Number(button.dataset.removePhoto)];
  if (!entry || entry.uploading || entry.removing) return;
  entry.removing = true;
  renderReferencePhotos();
  try {
    if (entry.persisted) await send(`/api/workbench/chat/${conversation}/reference/${entry.id}/remove`, "POST", {});
    setReferencePhotos(referencePhotos.filter(photo => photo !== entry));
    settingsChanged();
    photoButton.focus();
  } catch (error) {
    entry.removing = false;
    renderReferencePhotos();
    message("#reference-photo-error", error.message);
  }
});
input.addEventListener("input", settingsChanged);
pairingMode.addEventListener("change", () => {
  showPairingMode();
  renderReferencePhotos();
  settingsChanged();
});
[rangeMode, warehouseSelect, materialSelect, seriesSelect, referenceSelect].forEach(field => field.addEventListener("change", () => {
  if (field === warehouseSelect || field === materialSelect) populateSeries();
  showSeries();
  settingsChanged();
}));
one("#saved-looks").addEventListener("click", savedLooks);
one("#assistant-rules").addEventListener("click", showAssistantRules);
one("#view-references").addEventListener("click", showReferences);
one("#case-search").addEventListener("input", renderReferenceCatalog);
one("#add-piece").addEventListener("click", () => pickPiece("add"));
generateButton.addEventListener("click", generateBoard);
exportButton.addEventListener("click", exportSelection);
one("#open-art").addEventListener("click", openArt);
one("#save-look").addEventListener("click", saveLookForm);

view.addEventListener("click", event => {
  const button = event.target.closest("button");
  if (!button || button.disabled) return;
  const action = button.dataset;
  if ("close" in action) button.closest("dialog").close();
  if ("choice" in action) choose(Number(action.choice));
  if (action.saved) openSaved(button);
  if (action.piece) showPiece(action.piece);
  if (action.replace) pickPiece("replace", action.replace);
  if (action.pickerBack) pickPiece(action.operation, action.pickerBack);
  if (action.pickId) chooseVariant(action.pickId, action.pickRole, action.operation, action.series, action.warehouse);
  if (action.lock) toggleLock(action.lock);
  if (action.anchorRole) matchAround(action.anchorRole);
  if (action.anchorProduct && !pending) {
    const scope = criteria();
    chooseVariant(action.anchorProduct, action.pickRole, "anchor", scope.series, scope.warehouse);
  }
  if (action.remove) removePiece(action.remove);
  if (action.restore) {
    edits.removed = edits.removed.filter(role => role !== action.restore);
    renderPieces();
    remember();
    toast(`已恢复筛选${configuration.roles[action.restore]}`);
  }
  if (action.reference) {
    const reference = configuration.references.find(item => item.id === action.reference);
    if (!reference) return;
    referenceSelect.value = action.reference;
    referenceDialog.close();
    settingsChanged();
    referenceSelect.focus();
    toast(`已采用${reference.name}作为参考`);
  }
  if (action.page && button.closest("#replacement-pager")) {
    loadReplacements(one("#replacement-search").dataset.role, one("#replacement-input").value.trim(), Number(action.page));
  }
});

workDialog.addEventListener("change", event => {
  if (event.target.id !== "pick-role") return;
  one("#replacement-search").dataset.role = event.target.value;
  loadReplacements(event.target.value, one("#replacement-input").value.trim());
});

view.addEventListener("submit", event => {
  const target = event.target;
  if (target.id === "replacement-search") {
    event.preventDefault();
    if (!one('button[type="submit"]', target).disabled) loadReplacements(target.dataset.role, one("#replacement-input").value.trim());
  } else if (target.id === "save-look-form") {
    event.preventDefault();
    saveLook(target);
  }
});

try {
  configuration = await api("/api/workbench/config");
  materialSelect.insertAdjacentHTML("beforeend", configuration.materialGroups.map(label =>
    `<option value="${esc(label)}">${esc(label)}</option>`).join(""));
  assistantSettings = configuration.assistantScope || null;
  one("#assistant-rules").hidden = !configuration.assistantRules;
  lookupButton.hidden = !configuration.assistantRules;
  one("#consultant-controls").hidden = !configuration.photoConsultant;
  one("#demand-photo").hidden = !configuration.referenceFiles;
  if (configuration.referenceFiles) {
    photoInput.accept = configuration.referenceFiles.types.join(",");
    one("#demand-status").textContent = "可一次添加店铺、餐具或菜单资料，识别完成后一起参与搭配。";
    renderReferencePhotos();
  }
  showAssistantScope();
  referenceSelect.innerHTML = '<option value="">按需求自动筛选案例</option>' + ["中国", "海外"].map(region =>
    `<optgroup label="${region}">${configuration.references.filter(item => item.region === region).map(item =>
      `<option value="${esc(item.id)}">${esc(item.name)} · ${esc(item.place)}</option>`).join("")}</optgroup>`).join("");
  try {
    const saved = JSON.parse(sessionStorage.getItem(storageKey) || "{}");
    input.value = saved.requirements || "";
    current = saved.current || null;
    results = saved.results || null;
    selectedIndex = saved.selectedIndex ?? -1;
    conversation = saved.conversation || "";
    if (saved.pairingMode === "legacy") pairingMode.value = "legacy";
    if (configuration.referenceFiles) {
      const photos = saved.referencePhotos || [saved.referencePhoto];
      setReferencePhotos(photos.filter(photo => photo?.analysis).slice(0, configuration.referenceFiles.maxCount));
    }
    applyCriteria(saved.criteria || current?.options || {});
    if (saved.rangeMode === "single") rangeMode.value = "single";
    showSeries();
  } catch {}
  if (conversation) {
    try { await refreshConversation(true); }
    catch (error) {
      if (error.status === 404) {
        conversation = "";
        remember();
      } else message("#demand-error", "暂时无法恢复本次对话。" + error.message);
    }
  }
  recommendButton.disabled = false;
  showPairingMode();
  watchReferences();
  renderChat();
  if (!view.hidden && entryURL.searchParams.has("style")) history.replaceState(history.state, "", "/");
  renderChoices();
  renderSelected();
  watchPlanSourcing();
  restoreBoard();
  if (current && !current.draft && current.items.some(item => !item.pairingRelation)) void refreshCurrentEvidence();
  if (!view.hidden && configuration.assistantRules && entryURL.searchParams.get("assistant") === "rules") {
    history.replaceState(history.state, "", "/");
    view.dataset.workspaceUrl = location.href;
    void showAssistantRules();
  }
} catch (error) {
  message("#demand-error", error.message);
}
