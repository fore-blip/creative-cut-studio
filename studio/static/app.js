"use strict";

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) =>
  Array.from(root.querySelectorAll(selector));
const escapeHTML = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (char) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        char
      ],
  );
const e = escapeHTML;
const ico = (name) =>
  '<svg class="ico" aria-hidden="true"><use href="#i-' + name + '"/></svg>';
const pretty = (value) => JSON.stringify(value, null, 2) || "";
const showValue = (value) =>
  typeof value === "object" && value !== null
    ? pretty(value)
    : String(value ?? "—");
const views = {
  studio: "双片审片台",
  assets: "素材库",
  events: "Agent 协作记录",
  project: "项目资料",
};
const clipTitles = {
  "open-A": "全景开场",
  "open-B": "特写开场",
  fold: "折合支架",
  bag: "收进通勤包",
  end: "商品收尾",
};
const roleTitles = {
  director: "编导 Agent",
  material: "素材 Agent",
  asset: "素材 Agent",
  reviewer: "审片 Agent",
  review: "审片 Agent",
  system: "工作台",
  operator: "运营",
  human: "人工确认",
  editor: "剪辑师",
};
const statuses = {
  awaiting_approval: "待人工确认",
  review_failed: "复核发现问题",
  needs_editor: "待剪辑师处理",
  empty: "等待导入",
  approved: "已确认送审",
  ready: "待人工确认",
  pending: "待人工确认",
  pending_human: "待人工确认",
  needs_review: "待重新送审",
  review_required: "待重新送审",
  rejected: "已驳回",
  withdrawn: "素材已撤回",
  blocked: "待处理",
  needs_shoot: "等待补拍",
  proposal: "初始提案",
  failed: "需返工",
  passed: "机器复核通过",
  draft: "初稿",
  repair_required: "需返工",
  disputed: "待剪辑师裁决",
};
const app = {
  state: null,
  revisionId: null,
  view: views[location.hash.slice(1)] ? location.hash.slice(1) : "studio",
  tab: "review",
  selection: { kind: "clip", id: "open-A", variant: "A" },
  frame: 0,
  muted: false,
  busy: false,
  issue: null,
  fullscreen: false,
};
let frameLoop = 0,
  toastTimer = 0,
  playerGeneration = 0;
function revision() {
  return app.state?.revisions?.find(
    (r) => String(r.id) === String(app.revisionId),
  );
}
function isCurrent() {
  return String(app.revisionId) === String(app.state?.current);
}
function readableStatus(status) {
  return statuses[status] || status || "等待审片";
}
function timecode(frame) {
  const n = Math.max(0, Math.round(Number(frame) || 0));
  return (
    String(Math.floor(n / 1800)).padStart(2, "0") +
    ":" +
    String(Math.floor(n / 30) % 60).padStart(2, "0") +
    ":" +
    String(n % 30).padStart(2, "0")
  );
}
function shortTime(frame) {
  return (Number(frame || 0) / 30).toFixed(1) + " s";
}
function media(path) {
  if (typeof path !== "string" || !path || /^(?:[a-z]+:|\/\/)/i.test(path))
    return "";
  return path.startsWith("/media/")
    ? path
    : "/media/" + path.split("/").map(encodeURIComponent).join("/");
}
function tag(text, cls = "") {
  return '<span class="status-chip ' + cls + '">' + e(text) + "</span>";
}
function dl(rows) {
  return (
    '<dl class="meta-grid">' +
    rows
      .map(
        ([name, value]) =>
          "<div><dt>" +
          e(name) +
          "</dt><dd>" +
          e(showValue(value)) +
          "</dd></div>",
      )
      .join("") +
    "</dl>"
  );
}
function code(value) {
  return '<pre class="evidence-json">' + e(pretty(value)) + "</pre>";
}
function details(label, value) {
  return (
    "<details><summary>" + e(label) + "</summary>" + code(value) + "</details>"
  );
}
function toast(message) {
  const el = $("#toast");
  el.textContent = message;
  el.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("show"), 3600);
}
function notice(message) {
  const el = $("#notice");
  el.hidden = !message;
  el.textContent = message || "";
}
function rowsOf(value) {
  return Array.isArray(value)
    ? value
    : Object.entries(value || {}).map(([key, v]) => ({ key, value: v }));
}
// Historical revision records can differ from today's material index after a replacement.
const archivedSources = new Map();
function assetsFor(rev) {
  if (rev.sources?.assets) return rev.sources.assets;
  const path = rev.files?.sources;
  if (!path) return rev.pack?.assets || app.state?.assets || [];
  if (!archivedSources.has(path)) {
    archivedSources.set(path, []);
    jsonFetch(media(path))
      .then((snapshot) => {
        archivedSources.set(path, snapshot.assets || []);
        if (app.tab === "source" && revision()?.files?.sources === path)
          refreshInspector();
      })
      .catch((error) => toast("历史来源读取失败：" + error.message));
  }
  return archivedSources.get(path);
}
function selectedClip() {
  const t = revision()?.timeline,
    s = app.selection;
  return s.kind === "subtitle"
    ? t?.subtitles?.find((c) => c.id === s.id)
    : t?.variants?.[s.variant]?.find((c) => c.id === s.id);
}
function currentLocks() {
  const raw = isCurrent() ? app.state?.locks : revision()?.timeline?.locks;
  return new Set(
    (raw || []).map((x) => (typeof x === "string" ? x : x.clip_id || x.id)),
  );
}
function frameCount() {
  return revision()?.timeline?.canvas?.frames || 450;
}
function setView(view, writeHash = true) {
  if (!views[view]) return;
  pausePlayers();
  app.view = view;
  if (writeHash && location.hash !== "#" + view)
    history.replaceState(null, "", "#" + view);
  render();
}
window.addEventListener("hashchange", () =>
  setView(
    views[location.hash.slice(1)] ? location.hash.slice(1) : "studio",
    false,
  ),
);
async function jsonFetch(url, options) {
  const res = await fetch(url, options);
  const data = await res
    .json()
    .catch(() => ({ error: "服务端返回了无法读取的响应" }));
  if (!res.ok)
    throw new Error(data.error || "服务请求失败（" + res.status + "）");
  return data;
}
async function load() {
  try {
    app.state = await jsonFetch("/api/state");
    app.revisionId = app.state.current;
    render();
    notice("");
  } catch (err) {
    $("#content").innerHTML =
      '<div class="panel empty">项目读取失败。 <button class="text-action" data-cmd="reload">重新加载</button></div>';
    notice(err.message);
  }
}
function busy(value, text) {
  app.busy = value;
  if (value) notice(text || "正在保存…");
  else notice("");
  $$("[data-submit]").forEach((b) => (b.disabled = value));
}
async function action(type, fields = {}, opts = {}) {
  if (app.busy) return false;
  const base = opts.base ?? app.revisionId;
  const body = {
    type,
    base_revision: base,
    ...(["approve", "reject"].includes(type) ? { revision: base } : {}),
    request_id: opts.requestId || crypto.randomUUID(),
    ...fields,
  };
  busy(
    true,
    ["repair", "rerun", "update_assets", "update_product"].includes(type)
      ? "正在渲染并复核修订成片…"
      : "正在更新项目…",
  );
  try {
    app.state = await jsonFetch("/api/action", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    app.revisionId = app.state.current;
    app.frame = Math.min(app.frame, frameCount() - 1);
    app.issue = null;
    if ($("#modal").open) $("#modal").close();
    render();
    toast(opts.success || "已保存");
    return true;
  } catch (err) {
    showError(err.message);
    return false;
  } finally {
    busy(false);
  }
}
function showError(message) {
  if ($("#modal").open) {
    let area = $("#dialog-error");
    if (!area) {
      area = document.createElement("p");
      area.id = "dialog-error";
      area.className = "error";
      $("#dialog-body").append(area);
    }
    area.textContent = message;
  } else toast(message);
}
function openModal(title, body) {
  $("#dialog-title").textContent = title;
  $("#dialog-body").innerHTML = body;
  if (!$("#modal").open) $("#modal").showModal();
}
const cancelButton =
  '<button type="button" class="button light" data-cmd="close">取消</button>';
function render() {
  if (!app.state) return;
  cancelAnimationFrame(frameLoop);
  playerGeneration++;
  $("#view-heading").textContent = views[app.view];
  $("#project-title").textContent =
    [app.state.brief?.brand, app.state.product?.name]
      .filter(Boolean)
      .join(" / ") ||
    app.state.brief?.title ||
    "商品短视频项目";
  $$(".navitem").forEach((b) => {
    b.classList.toggle("active", b.dataset.view === app.view);
    if (b.dataset.view === app.view) b.setAttribute("aria-current", "page");
    else b.removeAttribute("aria-current");
  });
  const content = $("#content");
  content.setAttribute("aria-busy", "false");
  if (app.view === "studio") {
    const rev = revision();
    if (!rev) {
      content.innerHTML =
        '<div class="panel"><div class="panel-title"><h2>待编导排片</h2></div><div class="card-body">' +
        shootList() +
        '<p class="lede">导入有授权记录的本地素材与活动简报后，可在此回放成片。</p><button class="button light" data-cmd="import">导入资料</button></div></div>';
      return;
    }
    content.innerHTML =
      '<section class="review-grid"><div class="edit-column">' +
      monitor(rev) +
      timelineHTML(rev) +
      '</div><aside class="inspector" id="inspector">' +
      inspector(rev) +
      "</aside></section>";
    wirePlayers();
  } else if (app.view === "assets") content.innerHTML = assetPage();
  else if (app.view === "events") content.innerHTML = eventPage();
  else content.innerHTML = projectPage();
}
function options() {
  return [...(app.state.revisions || [])]
    .reverse()
    .map(
      (r) =>
        '<option value="' +
        e(r.id) +
        '" ' +
        (String(r.id) === String(app.revisionId) ? "selected" : "") +
        ">R" +
        e(r.id) +
        " · " +
        e(r.label || "修订版") +
        "</option>",
    )
    .join("");
}
function monitor(rev) {
  const screens = ["A", "B"]
    .map((v) => {
      const src = rev.videos?.[v] || media(rev.files?.[v]);
      const label =
        v === "A"
          ? "桌面全景"
          : rev.timeline?.variants?.B?.[0]?.crop
            ? "裁切特写"
            : "动作特写";
      return (
        '<div class="screen"><div class="screen-caption"><span class="version-tag ' +
        (v === "B" ? "b" : "") +
        '">' +
        v +
        "</span><span>" +
        label +
        '</span><span class="ratio">9:16</span></div><div class="screen-box">' +
        (src
          ? '<video id="video-' +
            v +
            '" src="' +
            e(src) +
            '" ' +
            (rev.files?.["poster_" + v]
              ? 'poster="' + e(media(rev.files["poster_" + v])) + '"'
              : "") +
            ' playsinline preload="auto" aria-label="版本 ' +
            v +
            ' 成片" ' +
            (v === "B" || app.muted ? "muted" : "") +
            "></video>"
          : '<div class="unavailable">提案阶段<br>尚未渲染 MP4</div>') +
        "</div></div>"
      );
    })
    .join("");
  return (
    '<section class="monitor" id="monitor"><div class="monitor-title"><h2>' +
    ico("split") +
    '成片对照</h2><div class="monitor-tools"><span class="sync">' +
    ico("link") +
    '同步回放</span><select class="version-select" id="revision-select" aria-label="回放修订版本">' +
    options() +
    '</select></div></div><div class="screens">' +
    screens +
    '</div><div class="transport"><button class="play" data-cmd="play" aria-label="同步播放" ' +
    (!rev.videos?.A && !rev.files?.A ? "disabled" : "") +
    ">" +
    ico("play") +
    '</button><button class="icon-button" data-cmd="prev" title="上一帧（←）" aria-label="上一帧">' +
    ico("prev") +
    '</button><button class="icon-button" data-cmd="next" title="下一帧（→）" aria-label="下一帧">' +
    ico("next") +
    '</button><span class="time"><span id="time-display">' +
    timecode(app.frame) +
    '</span><span class="duration"> / ' +
    timecode(frameCount()) +
    '</span></span><input id="scrubber" type="range" min="0" max="' +
    (frameCount() - 1) +
    '" value="' +
    app.frame +
    '" aria-label="成片帧位置"><button class="icon-button" data-cmd="mute" aria-label="' +
    (app.muted ? "开启声音" : "静音") +
    '">' +
    ico(app.muted ? "mute" : "audio") +
    '</button><button class="icon-button" data-cmd="fullscreen" aria-label="全屏回放">' +
    ico("expand") +
    '</button></div><div class="format-line"><span>1080 × 1920 &nbsp; / &nbsp; 30 FPS</span><span>' +
    frameCount() +
    " 帧 · A/B</span></div></section>"
  );
}
function timelineHTML(rev) {
  const t = rev.timeline || {};
  if (!t.variants)
    return (
      '<section class="panel"><div class="panel-title"><h2>' +
      ico("clip") +
      '初始分镜提案</h2></div><div class="card-body">' +
      details("展开提案", t) +
      "</div></section>"
    );
  const locked = currentLocks(),
    total = frameCount();
  function segment(c, v, kind) {
    const start = (c.start * 100) / total,
      width = ((c.end - c.start) * 100) / total;
    const selected =
      app.selection.id === c.id &&
      app.selection.kind === kind &&
      (kind === "subtitle" ||
        app.selection.variant === v ||
        !c.id.startsWith("open-"));
    const title = kind === "subtitle" ? c.text : clipTitles[c.id] || c.id;
    const still =
      kind === "clip"
        ? rev.review?.observations?.find(
            (x) => x.version === v && x.start === c.start,
          )?.image
        : null;
    const thumb = still
      ? '<img class="clip-thumb" alt="" loading="lazy" src="' +
        e(media(still)) +
        '">'
      : "";
    return (
      '<button class="clip ' +
      (c.id === "open-A"
        ? "open-a "
        : c.id === "open-B"
          ? "open-b "
          : kind === "subtitle"
            ? "sub "
            : "") +
      (selected ? "active " : "") +
      (locked.has(c.id) ? "locked" : "") +
      '" data-select="' +
      e(c.id) +
      '" data-kind="' +
      kind +
      '" data-var="' +
      v +
      '" title="' +
      e(title + " · " + timecode(c.start) + "–" + timecode(c.end)) +
      '" style="left:' +
      start +
      "%;width:" +
      width +
      '%">' +
      thumb +
      (locked.has(c.id) ? ico("lock") : "") +
      "<span>" +
      e(title) +
      "</span></button>"
    );
  }
  const ruler = [0, 3, 6, 9, 12, 15]
    .map((n) => '<span style="left:' + (n / 15) * 100 + '%">' + n + "s</span>")
    .join("");
  const lanes = ["A", "B"]
    .map(
      (v) =>
        '<div class="lane"><div class="lane-label">' +
        ico("clip") +
        "画面 " +
        v +
        '</div><div class="track">' +
        (t.variants[v] || []).map((c) => segment(c, v, "clip")).join("") +
        "</div></div>",
    )
    .join("");
  return (
    '<section class="panel"><div class="panel-title"><h2>' +
    ico("clip") +
    '分镜时间线</h2><div class="timeline-tools"><span class="micro muted">第 3–15 秒共用主体</span></div></div><div class="timeline"><div class="lanes"><div class="ruler"><div></div><div class="ruler-points" id="time-ruler" role="presentation">' +
    ruler +
    "</div></div>" +
    lanes +
    '<div class="lane"><div class="lane-label">' +
    ico("caption") +
    '字幕</div><div class="track">' +
    (t.subtitles || []).map((c) => segment(c, "A", "subtitle")).join("") +
    '</div></div><div class="lane audio"><div class="lane-label">' +
    ico("audio") +
    '音频</div><div class="track"><button class="audio-strip" data-cmd="audio-info">' +
    ico("sound") +
    "<span>共用音轨 · " +
    e(t.audio?.file?.split("/").pop() || "音频") +
    '</span></button></div></div><div class="playhead-area"><div class="playhead" id="playhead" style="left:' +
    (app.frame / total) * 100 +
    '%"></div></div></div></div></section>'
  );
}
function shootList() {
  const list = app.state.shoot_list || [];
  return list.length
    ? '<div class="review-summary warning">' +
        ico("alert") +
        "<div><strong>编导请求补拍</strong><small>" +
        list
          .map((x) =>
            e(
              typeof x === "string" ? x : x.action || x.message || showValue(x),
            ),
          )
          .join("<br>") +
        "</small></div></div>"
    : "";
}
function inspector(rev) {
  const status = isCurrent() ? app.state.status : rev.status;
  return (
    '<div class="inspector-head"><h2>审片面板</h2>' +
    tag(readableStatus(status), rev.issues?.length ? "warning" : "") +
    '</div><div class="inspector-tabs">' +
    [
      ["review", "审片结果"],
      ["source", "镜头来源"],
      ["changes", "修订差异"],
    ]
      .map(
        ([v, l]) =>
          '<button data-tab="' +
          v +
          '" class="text-tab ' +
          (app.tab === v ? "active" : "") +
          '">' +
          l +
          "</button>",
      )
      .join("") +
    '</div><div class="inspector-body">' +
    (app.tab === "source"
      ? sourceInspector(rev)
      : app.tab === "changes"
        ? changesInspector(rev)
        : reviewInspector(rev)) +
    "</div>" +
    decision(rev)
  );
}
function refreshInspector() {
  if ($("#inspector") && revision())
    $("#inspector").innerHTML = inspector(revision());
}
function findCheck(obj, key) {
  if (!obj || typeof obj !== "object") return undefined;
  if (Object.hasOwn(obj, key)) return obj[key];
  for (const entry of Object.values(obj)) {
    const found = findCheck(entry, key);
    if (found !== undefined) return found;
  }
}
function issueTitle(i) {
  return i.message || i.title || i.code || "审片问题";
}
function issueCard(i, index, rid, old = false) {
  const start = Number(i.start) || 0,
    end = Number(i.end) || start;
  const version = Array.isArray(i.versions)
    ? i.versions.join(" / ")
    : i.version || "A/B";
  return (
    '<button class="issue-card" data-issue="' +
    index +
    '" data-rid="' +
    e(rid) +
    '"><span><span class="mono">R' +
    e(rid) +
    " · " +
    e(version) +
    '</span><span class="inline">' +
    (old ? "回看" : "定位") +
    ico("target") +
    "</span></span><strong>" +
    e(issueTitle(i)) +
    '</strong><small class="mono">' +
    timecode(start) +
    " — " +
    timecode(end) +
    "</small></button>"
  );
}
function reviewInspector(rev) {
  const issues = rev.issues || [],
    report = rev.review || {},
    status = isCurrent() ? app.state.status : rev.status;
  const rendered = Boolean(rev.files?.A),
    prior = [...(app.state.revisions || [])]
      .reverse()
      .find((r) => r.id < rev.id && r.issues?.length);
  const passed =
    rendered &&
    !issues.length &&
    (report.passed === true ||
      findCheck(report, "body_identical") === true ||
      [
        "passed",
        "ready",
        "awaiting_human",
        "pending_human",
        "approved",
        "review_ready",
      ].includes(rev.status));
  const title =
    status === "needs_review"
      ? "引用来源已变更"
      : status === "rejected"
        ? "负责人已驳回"
        : issues.length
          ? "有 " + issues.length + " 项问题待复核"
          : status === "approved"
            ? "负责人已确认送审"
            : passed
              ? "机器复核通过"
              : rendered
                ? "成片审核记录"
                : "初始提案";
  const summary =
    status === "needs_review"
      ? "此修订保留原始成片，需重新选择有效素材并送审。"
      : status === "rejected"
        ? "可在协作记录中查看原因，选择时间线片段局部修改。"
        : issues.length
          ? "选择问题可同步定位成片与裁切证据。"
          : status === "approved"
            ? "当前修订可导出交付包。"
            : passed
              ? "A/B 成片已完成技术检查，等待人工确认。"
              : rendered
                ? "可查看该版本的审片报告与分镜来源。"
                : "在协作记录中查看编导初稿与素材冲突。";
  let html =
    shootList() +
    '<div class="review-summary ' +
    (issues.length ? "warning" : "") +
    '">' +
    ico(issues.length ? "alert" : passed ? "checkcircle" : "doc") +
    "<div><strong>" +
    e(title) +
    "</strong><small>" +
    e(summary) +
    "</small></div></div>";
  const checks = [
    ["时长与帧数", "duration_ok", "15 s / 450 帧"],
    ["画幅与帧率", "format_ok", "1080 × 1920 / 30"],
    ["共享主体逐帧校验", "body_identical", "360 帧"],
    ["A/B 音轨一致", "audio_identical", "PCM"],
  ]
    .map(([title, key, unit]) => ({
      title,
      value: findCheck(report, key),
      unit,
    }))
    .filter((r) => typeof r.value === "boolean");
  if (checks.length)
    html +=
      '<h3 class="section-label">成片校验</h3><div class="checklist">' +
      checks
        .map(
          (c) =>
            '<div class="check-row"><span class="check-left">' +
            ico(c.value ? "checkcircle" : "alert") +
            e(c.title) +
            "</span><small>" +
            e(c.value ? c.unit : "未通过") +
            "</small></div>",
        )
        .join("") +
      "</div>";
  if (issues.length)
    html +=
      '<h3 class="section-label">成片问题</h3>' +
      issues.map((i, index) => issueCard(i, index, rev.id)).join("");
  if (app.issue?.rid === rev.id && issues[app.issue.index]) {
    const i = issues[app.issue.index],
      image =
        i.image ||
        i.crop_image ||
        (typeof i.evidence === "string" && /\.(jpg|png)$/i.test(i.evidence)
          ? i.evidence
          : i.evidence?.image);
    html +=
      '<div class="section-label">问题证据</div>' +
      (image
        ? '<img class="evidence-image" src="' +
          e(media(image)) +
          '" alt="审片 Agent 从成片独立裁切的证据图">'
        : "") +
      dl([
        ["责任方", roleTitles[i.owner] || i.owner],
        ["修改要求", i.fix || i.required_change],
        ["证据", i.evidence],
      ]);
  }
  if (!issues.length && prior)
    html +=
      '<h3 class="section-label">历史问题回放</h3>' +
      issueCard(prior.issues[0], 0, prior.id, true);
  if (Object.keys(report).length)
    html +=
      '<div class="section-label"><button class="text-action" data-cmd="report">' +
      icoInline("完整审片报告") +
      "</button></div>";
  return html;
}
function icoInline(label) {
  return '<span class="inline">' + e(label) + ico("arrow") + "</span>";
}
function sourceInspector(rev) {
  const c = selectedClip();
  if (!c)
    return '<p class="detail-note">点击时间线上的镜头或字幕，查看时间码、来源与修改工具。</p>';
  if (app.selection.kind === "subtitle") {
    const locked = currentLocks().has(c.id);
    return (
      '<p class="source-id">' +
      e(c.id) +
      '</p><h3 class="section-head">' +
      e(c.text) +
      "</h3>" +
      dl([
        ["成片时段", timecode(c.start) + " — " + timecode(c.end)],
        ["商品事实", c.fact_id],
        ["商品卡原文", c.text],
        ["字幕区域", c.box?.join(", ") + " px"],
        ["共享范围", "版本 A、B 共用此段字幕"],
      ]) +
      '<div class="source-actions">' +
      (isCurrent()
        ? '<button class="button light small" data-cmd="toggle-lock">' +
          ico(locked ? "unlock" : "lock") +
          (locked ? "解锁字幕" : "锁定字幕") +
          '</button><button class="button light small" data-cmd="edit-subtitle" ' +
          (locked ? "disabled" : "") +
          ">" +
          ico("edit") +
          "移动本段字幕</button>"
        : "") +
      "</div>"
    );
  }
  const asset = assetsFor(rev).find((a) => a.id === c.asset_id) || {},
    locked = currentLocks().has(c.id);
  const observation = rev.review?.observations?.find(
    (row) => row.version === app.selection.variant && row.start === c.start,
  );
  const comparison = observation
    ? '<div class="roi-pair">' +
      [
        [observation.source_image, "原片动作"],
        [observation.crop, "成片独立裁切"],
      ]
        .map(
          ([file, label]) =>
            '<figure><img src="' +
            e(media(file)) +
            '" alt="' +
            e(label) +
            '"><figcaption>' +
            e(label) +
            "</figcaption></figure>",
        )
        .join("") +
      "</div>"
    : "";
  const proposal = !rev.files?.A;
  const sourcePreview =
    proposal && asset.file
      ? '<div class="proposal-preview"><span>待验证提案 · 候选原片</span><video controls playsinline src="' +
        e(media(asset.file)) +
        "#t=" +
        c.source_in / 30 +
        "," +
        c.source_out / 30 +
        '"></video></div>'
      : "";
  return (
    sourcePreview +
    comparison +
    '<p class="source-id">' +
    e(c.asset_id) +
    '</p><h3 class="section-head">' +
    e(clipTitles[c.id] || c.id) +
    '</h3><p class="lede">' +
    e(c.evidence || asset.shots?.[0]?.action || "") +
    "</p>" +
    dl([
      ["来源文件", asset.file || c.asset_id],
      ["原片 SKU", asset.sku],
      ["原片时间码", timecode(c.source_in) + " — " + timecode(c.source_out)],
      ["成片时间码", timecode(c.start) + " — " + timecode(c.end)],
      ["SKU 依据", c.sku_evidence || asset.sku_evidence],
      ["使用授权", c.rights_evidence || asset.rights_evidence],
      [
        "有效期",
        asset.valid_from && asset.valid_to
          ? asset.valid_from + " — " + asset.valid_to
          : "—",
      ],
      ["裁切", c.crop ? c.crop.join(", ") + " px" : "全画幅"],
      ["锁定状态", locked ? "人工锁定" : "可编辑"],
    ]) +
    (isCurrent()
      ? '<div class="source-actions"><button class="button light small" data-cmd="toggle-lock">' +
        ico(locked ? "unlock" : "lock") +
        (locked ? "解锁镜头" : "锁定镜头") +
        '</button><button class="button light small" data-cmd="edit-clip" ' +
        (locked ? "disabled" : "") +
        ">" +
        ico("edit") +
        "调整镜头</button></div>"
      : "")
  );
}
function changesInspector(rev) {
  const changes = rowsOf(rev.changes);
  return (
    '<span class="source-id">REVISION ' +
    e(rev.id) +
    '</span><h3 class="section-head">' +
    e(rev.label) +
    "</h3>" +
    (changes.length
      ? changes
          .map((c) =>
            typeof c === "string"
              ? '<div class="change-row">' + e(c) + "</div>"
              : '<article class="change-detail"><span class="source-id">' +
                e(c.versions?.join("/") || "A/B") +
                " · " +
                timecode(c.start) +
                " — " +
                timecode(c.end) +
                "</span><p>" +
                e(c.detail || c.id || "变更记录") +
                "</p>" +
                (c.before?.box && c.after?.box
                  ? '<p class="micro">' +
                    e(c.before.box.join(", ")) +
                    " → " +
                    e(c.after.box.join(", ")) +
                    " px</p>"
                  : "") +
                details("查看变更前后数据", c) +
                "</article>",
          )
          .join("")
      : '<p class="detail-note">此版本未记录额外改动区间。</p>') +
    (rev.files?.timeline
      ? '<p class="section-label"><a class="inline-link" href="' +
        e(media(rev.files.timeline)) +
        '" download>下载时间线 JSON</a></p>'
      : "")
  );
}
function decision(rev) {
  if (!isCurrent())
    return '<div class="decision"><div class="view-only">正在回放历史修订。 <button class="text-action" data-cmd="current">返回当前版本</button></div></div>';
  const status = app.state.status,
    issues = rev.issues || [];
  if (status === "approved")
    return (
      '<div class="decision"><div class="section-label">人工决策</div><div class="inline"><button class="button acid" data-cmd="export">' +
      ico("download") +
      '导出交付包</button><button class="button light" data-cmd="reject">驳回</button></div></div>'
    );
  if (!rev.files?.A || app.state.shoot_list?.length)
    return '<div class="decision"><div class="section-label">运营决策</div><button class="button light" data-cmd="edit-assets">导入补拍素材</button></div>';
  if (status === "needs_review")
    return '<div class="decision"><div class="section-label">来源变动</div><div class="inline"><button class="button acid" data-cmd="rerun">重选素材并复核</button><button class="button light" data-cmd="edit-assets">补充素材</button></div></div>';
  if (
    status === "rejected" ||
    (status === "needs_editor" &&
      (!issues.length || app.state.rework_rounds >= 2))
  )
    return '<div class="decision"><div class="section-label">剪辑师处理</div><p>选择时间线中的镜头或字幕进行局部修改，或在素材库补充可用原片。</p></div>';
  const disputed = app.state.rework_rounds >= 2;
  return (
    '<div class="decision"><div class="section-label">人工决策</div><div class="inline">' +
    (issues.length || status === "rejected"
      ? '<button class="button acid" data-cmd="repair" ' +
        (disputed ? "disabled" : "") +
        ">" +
        ico("edit") +
        "提交局部返工</button>"
      : '<button class="button acid" data-cmd="approve">' +
        ico("check") +
        "确认送审</button>") +
    '<button class="button light" data-cmd="reject">驳回</button></div><p>由负责人确认本次交付，投放决策另行记录。</p></div>'
  );
}
function assetPage(filter = "") {
  const assets = app.state.assets || [],
    sku = app.state.brief?.sku;
  const rows = assets.filter((a) =>
    [a.id, a.file, a.sku, ...(a.shots || []).map((s) => s.action)]
      .filter(Boolean)
      .join(" ")
      .toLowerCase()
      .includes(filter.toLowerCase()),
  );
  return (
    '<section class="panel"><div class="panel-title"><h2>' +
    ico("library") +
    '素材索引 <span class="micro muted">' +
    assets.length +
    ' 段原片</span></h2><div class="filter-bar"><input type="search" id="asset-filter" value="' +
    e(filter) +
    '" aria-label="筛选素材" placeholder="搜索素材、SKU 或动作"><button class="button light small" data-cmd="edit-assets">补充 / 替换</button></div></div><div class="table-scroll"><table><thead><tr><th>素材 / 文件</th><th>可见动作</th><th>型号</th><th>规格</th><th>状态</th><th></th></tr></thead><tbody>' +
    rows
      .map(
        (a) =>
          "<tr><td><strong>" +
          e(a.id) +
          "</strong><small>" +
          e(a.file) +
          "</small></td><td>" +
          e(a.shots?.[0]?.action || "待确认") +
          '</td><td class="mono">' +
          e(a.sku) +
          "</td><td>" +
          e(a.width && a.height ? a.width + " × " + a.height : "待索引") +
          "</td><td>" +
          tag(
            a.withdrawn
              ? "已撤回"
              : a.sku !== sku
                ? "型号冲突"
                : a.unavailable
                  ? "不可用"
                  : "已建索引",
            a.withdrawn || a.sku !== sku || a.unavailable ? "warning" : "",
          ) +
          '</td><td><button class="text-action" data-asset="' +
          e(a.id) +
          '">查看凭据</button></td></tr>',
      )
      .join("") +
    "</tbody></table>" +
    (!rows.length ? '<p class="empty">未找到匹配素材。</p>' : "") +
    "</div></section>"
  );
}
function assetDialog(id) {
  const a = app.state.assets?.find((a) => a.id === id);
  if (!a) return;
  openModal(
    "素材凭据 · " + a.id,
    dl([
      ["文件", a.file],
      ["型号", a.sku],
      ["型号依据", a.sku_evidence],
      ["授权依据", a.rights_evidence],
      ["允许用途", (a.uses || []).join(" / ")],
      ["有效期", a.valid_from + " — " + a.valid_to],
    ]) +
      '<h3 class="section-head">已索引镜头</h3>' +
      (a.shots || [])
        .map(
          (s) =>
            '<div class="shot-item"><code>' +
            timecode(s.start) +
            " — " +
            timecode(s.end) +
            "</code><br>" +
            e(s.action) +
            "</div>",
        )
        .join("") +
      '<div class="dialog-foot"><a class="button light" href="' +
      e(media(a.file)) +
      '" target="_blank" rel="noopener">播放原片</a><button class="button warn" data-withdraw="' +
      e(a.id) +
      '" ' +
      (a.withdrawn ? "disabled" : "") +
      ">撤回素材</button></div>",
  );
}
function eventPage(filter = "") {
  const events = app.state.events || [],
    roles = [...new Set(events.map((v) => v.role))];
  return (
    '<div class="record-layout"><section class="panel"><div class="panel-title"><h2>' +
    ico("flow") +
    '协作日志</h2><select class="control" id="role-filter" aria-label="选择 Agent"><option value="">全部角色</option>' +
    roles
      .map(
        (r) =>
          '<option value="' +
          e(r) +
          '" ' +
          (r === filter ? "selected" : "") +
          ">" +
          e(roleTitles[r] || r) +
          "</option>",
      )
      .join("") +
    '</select></div><div class="events">' +
    events
      .filter((x) => !filter || x.role === filter)
      .map(
        (x) =>
          '<article class="event"><span class="event-dot"></span><header><h3>' +
          e(roleTitles[x.role] || x.role) +
          "</h3>" +
          (x.revision != null
            ? '<span class="serial">R' + e(x.revision) + "</span>"
            : "") +
          "<time>" +
          e((x.at || "").replace("T", " ").slice(0, 19)) +
          "</time></header><p>" +
          e(typeof x.request === "string" ? x.request : showValue(x.request)) +
          "</p>" +
          details("查看工具结果与决定", x.result) +
          "</article>",
      )
      .join("") +
    (!events.length ? '<div class="empty">等待运行协作流程。</div>' : "") +
    '</div></section><section class="panel"><div class="panel-title"><h2>' +
    ico("clock") +
    '修订回放</h2></div><div class="card-body">' +
    [...(app.state.revisions || [])]
      .reverse()
      .map(
        (r) =>
          '<button class="issue-card" data-open-revision="' +
          e(r.id) +
          '"><span class="mono">R' +
          e(r.id) +
          "</span><strong>" +
          e(r.label) +
          "</strong><small>" +
          e(r.files?.A ? "查看成片、证据与变动区间" : "查看初始提案") +
          "</small></button>",
      )
      .join("") +
    "</div></section></div>"
  );
}
function projectPage() {
  const b = app.state.brief || {},
    p = app.state.product || {};
  return (
    '<div class="record-layout"><section class="panel"><div class="panel-title"><h2>' +
    ico("doc") +
    '活动简报</h2><button class="button light small" data-cmd="edit-product">' +
    ico("edit") +
    '修改资料</button></div><div class="card-body"><h2>' +
    e(b.title) +
    "</h2>" +
    dl([
      ["品牌", b.brand],
      ["目标受众", b.audience],
      ["活动型号", b.sku],
      ["创意变量", b.variable],
      ["活动有效期", b.valid_from + " — " + b.valid_to],
      ["允许的事实", (b.allowed_facts || []).join(" / ")],
    ]) +
    shootList() +
    '</div></section><section class="panel"><div class="panel-title"><h2>' +
    ico("folder") +
    '商品卡</h2></div><div class="card-body"><h3>' +
    e(p.name) +
    '</h3><p class="lede">' +
    e(p.source || "") +
    "</p>" +
    dl([["SKU", p.sku], ...Object.entries(p.facts || {})]) +
    "</div></section></div>"
  );
}
function pausePlayers() {
  cancelAnimationFrame(frameLoop);
  ["A", "B"].forEach((key) => $("#video-" + key)?.pause());
  const button = $("[data-cmd=play]");
  if (button) {
    button.innerHTML = ico("play");
    button.setAttribute("aria-label", "同步播放");
  }
}
function updatePosition(frame) {
  app.frame = Math.max(0, Math.min(frameCount() - 1, Math.floor(frame)));
  if ($("#scrubber")) $("#scrubber").value = app.frame;
  if ($("#time-display")) $("#time-display").textContent = timecode(app.frame);
  if ($("#playhead"))
    $("#playhead").style.left = (app.frame / frameCount()) * 100 + "%";
}
function seek(frame) {
  pausePlayers();
  updatePosition(frame);
  ["A", "B"].forEach((key) => {
    const v = $("#video-" + key);
    if (v && v.readyState >= 1) v.currentTime = (app.frame + 0.1) / 30;
  });
}
function wirePlayers() {
  const a = $("#video-A"),
    b = $("#video-B"),
    generation = playerGeneration;
  if (!a || !b) return;
  [a, b].forEach((v, index) => {
    v.muted = index === 1 || app.muted;
    v.addEventListener(
      "loadedmetadata",
      () => {
        v.currentTime = (app.frame + 0.1) / 30;
      },
      { once: true },
    );
    v.addEventListener(
      "error",
      () => {
        if (generation === playerGeneration)
          notice("成片文件无法播放，请检查本地媒体路径。");
      },
      { once: true },
    );
  });
  a.addEventListener("ended", () => {
    pausePlayers();
    updatePosition(frameCount() - 1);
  });
}
async function togglePlay() {
  const a = $("#video-A"),
    b = $("#video-B");
  if (!a || !b) return;
  if (!a.paused) {
    pausePlayers();
    return;
  }
  if (app.frame >= frameCount() - 1) seek(0);
  const generation = playerGeneration;
  try {
    b.muted = true;
    b.currentTime = a.currentTime;
    await Promise.all([b.play(), a.play()]);
    if (playerGeneration !== generation) return;
    const button = $("[data-cmd=play]");
    button.innerHTML = ico("pause");
    button.setAttribute("aria-label", "同步暂停");
    function sync() {
      if (generation !== playerGeneration || a.paused) return;
      updatePosition(a.currentTime * 30);
      if (Math.abs(b.currentTime - a.currentTime) > 0.08 && !b.seeking)
        b.currentTime = a.currentTime;
      frameLoop = requestAnimationFrame(sync);
    }
    sync();
  } catch (err) {
    if (generation === playerGeneration) {
      pausePlayers();
      toast("播放失败：" + err.message);
    }
  }
}
function selectRevision(id, frame = 0) {
  const target = app.state.revisions.find((r) => String(r.id) === String(id));
  if (!target) return;
  pausePlayers();
  app.revisionId = target.id;
  app.frame = frame;
  app.issue = null;
  if (app.view !== "studio") setView("studio");
  else render();
}
function selectSegment(id, kind, v) {
  app.selection = { id, kind, variant: v };
  const c = selectedClip();
  if (!c) return;
  app.tab = "source";
  seek(c.start);
  $$("[data-select]").forEach((b) =>
    b.classList.toggle(
      "active",
      b.dataset.select === id &&
        (kind === "subtitle" || !id.startsWith("open-") || b.dataset.var === v),
    ),
  );
  refreshInspector();
  if (matchMedia("(max-width:940px)").matches)
    $("#inspector").scrollIntoView({ block: "nearest" });
}
function locateIssue(id, index) {
  const rev = app.state.revisions.find((r) => String(r.id) === String(id)),
    i = rev?.issues?.[index];
  if (!i) return;
  const evidenceFrame = Number.isFinite(i.frame)
    ? i.frame
    : Number.isFinite(i.evidence?.frame)
      ? i.evidence.frame
      : Math.floor(((i.start || 0) + (i.end ?? i.start ?? 0)) / 2);
  if (String(app.revisionId) !== String(id))
    selectRevision(rev.id, evidenceFrame);
  app.tab = "review";
  app.issue = { rid: rev.id, index };
  seek(evidenceFrame);
  refreshInspector();
}
function decisionDialog(type) {
  const rev = revision();
  if (!isCurrent()) {
    toast("请在当前修订上执行人工决策");
    return;
  }
  const props = {
    approve: [
      "确认送审 R" + rev.id,
      "确认已回看 A/B 成片与审片结果。记录确认后，可导出本次交付包。",
      "确认送审",
    ],
    reject: [
      "驳回 R" + rev.id,
      "请记录具体成片时间码和需要修改的内容。",
      "记录驳回",
    ],
    repair: [
      "提交局部返工",
      "编导将根据本次问题修改对应片段，并重新渲染和复核。",
      "重新渲染",
    ],
  }[type];
  openModal(
    props[0],
    '<form id="decision-form" class="form-grid"><p class="lede">' +
      e(props[1]) +
      "</p>" +
      (type === "reject"
        ? '<label>驳回原因<textarea name="reason" class="control" maxlength="1500" required></textarea></label>'
        : "") +
      '<div class="dialog-foot">' +
      cancelButton +
      '<button class="button primary" data-submit>' +
      e(props[2]) +
      "</button></div></form>",
  );
  const requestId = crypto.randomUUID(),
    base = rev.id;
  $("#decision-form").onsubmit = async (event) => {
    event.preventDefault();
    const reason = new FormData(event.currentTarget).get("reason")?.trim();
    if (type === "reject" && !reason) {
      showError("请输入驳回原因");
      return;
    }
    await action(type, reason ? { reason } : {}, {
      requestId,
      base,
      success:
        type === "approve"
          ? "已记录人工确认"
          : type === "reject"
            ? "已记录驳回原因"
            : "已重新渲染并复核",
    });
  };
}
function editDialog(kind) {
  const c = selectedClip(),
    isSub = kind === "subtitle";
  if (!c || !isCurrent()) return;
  const field = (label, name, value, attrs = "") =>
    "<label>" +
    label +
    '<input class="control" name="' +
    name +
    '" value="' +
    e(value) +
    '" ' +
    attrs +
    "></label>";
  const fields = isSub
    ? field(
        "字幕左边距（像素）",
        "x",
        c.box[0],
        'type="number" min="0" required',
      ) +
      field(
        "字幕上边距（像素）",
        "y",
        c.box[1],
        'type="number" min="0" required',
      )
    : '<label>来源素材<select name="asset" class="control">' +
      (app.state.assets || [])
        .map(
          (a) =>
            '<option value="' +
            e(a.id) +
            '" ' +
            (a.id === c.asset_id ? "selected" : "") +
            ">" +
            e(a.id + " · " + a.sku) +
            "</option>",
        )
        .join("") +
      "</select></label>" +
      field(
        "原片起始帧",
        "source_in",
        c.source_in,
        'type="number" min="0" required',
      ) +
      field(
        "裁切区域（x, y, 宽, 高；全画幅时留空）",
        "crop",
        c.crop?.join(", ") || "",
      );
  openModal(
    isSub ? "移动本段共享字幕" : "调整镜头 · " + (clipTitles[c.id] || c.id),
    '<form id="edit-form" class="form-grid"><p class="hint">' +
      (isSub
        ? e(c.text) + " · A/B 将同步更新。"
        : e(
            c.id.startsWith("open-")
              ? "仅修改此版本的开场画面。"
              : "共享主体将在两个版本中同步更新。",
          )) +
      "</p>" +
      fields +
      '<div class="dialog-foot">' +
      cancelButton +
      '<button class="button primary" data-submit>保存并重新渲染</button></div></form>',
  );
  const requestId = crypto.randomUUID(),
    base = app.revisionId;
  $("#edit-form").onsubmit = async (event) => {
    event.preventDefault();
    const f = new FormData(event.currentTarget);
    const crop = f.get("crop")?.trim(),
      coords = crop ? crop.split(/[,，\s]+/).map(Number) : null;
    if (
      coords &&
      (coords.length !== 4 || coords.some((v) => !Number.isInteger(v)))
    ) {
      showError("请输入四个整数像素坐标");
      return;
    }
    const operation = isSub
      ? {
          kind,
          subtitle_id: c.id,
          box: [Number(f.get("x")), Number(f.get("y")), c.box[2], c.box[3]],
        }
      : {
          kind,
          clip_id: c.id,
          asset_id: f.get("asset"),
          source_in: Number(f.get("source_in")),
          crop: coords,
        };
    await action(
      "repair",
      { operation },
      { requestId, base, success: "新修订已渲染并复核" },
    );
  };
}
function importDialog() {
  openModal(
    "导入活动与素材",
    '<form id="import-form" class="form-grid"><label>活动与授权清单（JSON）<input required type="file" name="manifest" accept=".json,application/json"><span class="hint">使用同一清单导入活动简报、商品卡、镜头记录、字幕与授权。 <a href="/api/demo-manifest" download="demo-pack.json" class="inline-link">下载示例清单</a></span></label><label>关联的本地音视频<input type="file" multiple accept=".mp4,.mov,.mkv,.webm,.wav,.mp3,.m4a" name="media"><span class="hint">按清单中的文件名匹配上传。已存放在本项目 assets/ 下的文件可直接引用。</span></label><label>协作模式<select class="control" name="mode"><option value="rules">离线规则模式</option><option value="model">视觉模型模式</option></select><span class="hint">模型模式需要先在本地服务端配置模型连接，运行时会向配置的服务发送素材抽帧。</span></label><div class="dialog-foot">' +
      cancelButton +
      '<button data-submit class="button primary">导入并运行</button></div></form>',
  );
  $("#import-form").onsubmit = async (event) => {
    event.preventDefault();
    if (app.busy) return;
    const f = new FormData(event.currentTarget),
      manifestFile = f.get("manifest"),
      mediaFiles = f.getAll("media").filter((x) => x.size > 0);
    const button = $("#import-form [data-submit]");
    try {
      const manifest = JSON.parse(await manifestFile.text());
      if (!Array.isArray(manifest.assets) || !manifest.audio)
        throw new Error("清单需要包含 assets 镜头列表和 audio 音轨记录");
      const records = [...manifest.assets, manifest.audio],
        seen = new Set();
      for (const file of mediaFiles) {
        if (seen.has(file.name))
          throw new Error("上传文件中有重名文件：" + file.name);
        seen.add(file.name);
        if (!records.some((r) => r.file?.split(/[\\/]/).pop() === file.name))
          throw new Error("清单中缺少文件：" + file.name);
      }
      busy(true, "正在导入素材…");
      for (const [index, file] of mediaFiles.entries()) {
        button.textContent = "上传 " + (index + 1) + " / " + mediaFiles.length;
        const uploaded = await jsonFetch("/api/upload", {
          method: "POST",
          headers: {
            "Content-Type": "application/octet-stream",
            "X-Filename": encodeURIComponent(file.name),
          },
          body: file,
        });
        for (const record of records)
          if (record.file?.split(/[\\/]/).pop() === file.name)
            record.file = uploaded.path;
      }
      button.textContent = "正在编导与审片…";
      app.state = await jsonFetch("/api/import", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ manifest, mode: f.get("mode") }),
      });
      app.revisionId = app.state.current;
      app.frame = 0;
      app.issue = null;
      app.tab = "review";
      $("#modal").close();
      setView("studio");
      toast("项目已导入");
    } catch (err) {
      showError(err.message);
    } finally {
      busy(false);
      button.textContent = "导入并运行";
    }
  };
}
function exportDialog() {
  const rev = app.state?.revisions?.find(
    (r) => String(r.id) === String(app.state.current),
  );
  if (!rev) {
    toast("尚无可交付的修订");
    return;
  }
  const approved = app.state.status === "approved",
    ready =
      app.state.status === "awaiting_approval" &&
      Boolean(rev.files?.A) &&
      !rev.issues?.length &&
      !app.state.shoot_list?.length;
  const foot = approved
    ? '<a class="button primary" download href="/api/export/' +
      encodeURIComponent(rev.id) +
      '">' +
      ico("download") +
      "下载 ZIP</a>"
    : ready
      ? '<button class="button primary" data-cmd="approve-current">查看并确认送审</button>'
      : '<button class="button light" data-cmd="show-current">查看当前审片结果</button>';
  openModal(
    "导出交付包",
    '<p class="lede">' +
      (approved
        ? "当前修订已经负责人确认，可以下载交付文件。"
        : "当前修订需要经过人工确认后才能导出。") +
      "</p>" +
      dl([
        ["修订", "R" + rev.id + " · " + rev.label],
        [
          "交付内容",
          "A/B 两条 MP4、共享主体、可编辑时间线、审片报告、修订差异与来源记录",
        ],
        ["项目状态", readableStatus(app.state.status)],
      ]) +
      '<div class="dialog-foot">' +
      foot +
      "</div>",
  );
}
async function runCommand(command) {
  if (command === "close") {
    $("#modal").close();
    return;
  }
  if (command === "reload") {
    await load();
    return;
  }
  if (!app.state) return;
  switch (command) {
    case "play":
      await togglePlay();
      break;
    case "prev":
      seek(app.frame - 1);
      break;
    case "next":
      seek(app.frame + 1);
      break;
    case "mute": {
      app.muted = !app.muted;
      const a = $("#video-A");
      if (a) a.muted = app.muted;
      const button = $("[data-cmd=mute]");
      button.innerHTML = ico(app.muted ? "mute" : "audio");
      button.setAttribute("aria-label", app.muted ? "开启声音" : "静音");
      break;
    }
    case "fullscreen":
      if (document.fullscreenElement) await document.exitFullscreen();
      else await $("#monitor").requestFullscreen();
      break;
    case "audio-info": {
      const a = revision()?.timeline?.audio || {};
      openModal(
        "共用音轨",
        dl([
          ["音频文件", a.file],
          ["授权依据", a.rights_evidence],
          ["允许用途", a.uses?.join(" / ")],
          ["有效期", a.valid_from + " — " + a.valid_to],
        ]) +
          '<audio class="audio-preview" controls src="' +
          e(media(a.file)) +
          '"></audio>',
      );
      break;
    }
    case "import":
      importDialog();
      break;
    case "edit-product":
      recordEditor("update_product");
      break;
    case "edit-assets":
      recordEditor("update_assets");
      break;
    case "rerun":
      await action(
        "rerun",
        {},
        { base: app.state.current, success: "已重新选镜并复核" },
      );
      break;
    case "export":
      exportDialog();
      break;
    case "show-current":
      $("#modal").close();
      app.tab = "review";
      selectRevision(app.state.current);
      break;
    case "approve-current":
      $("#modal").close();
      app.tab = "review";
      selectRevision(app.state.current);
      decisionDialog("approve");
      break;
    case "approve":
    case "reject":
    case "repair":
      decisionDialog(command);
      break;
    case "current":
      selectRevision(app.state.current);
      break;
    case "report":
      openModal("完整审片报告 · R" + app.revisionId, code(revision().review));
      break;
    case "edit-subtitle":
      editDialog("subtitle");
      break;
    case "edit-clip":
      editDialog("clip");
      break;
    case "toggle-lock": {
      const c = selectedClip();
      if (!c) break;
      const locked = currentLocks().has(c.id);
      await action(
        locked ? "unlock" : "lock",
        { clip_id: c.id },
        { success: locked ? "镜头已解锁" : "镜头已锁定" },
      );
      break;
    }
  }
}
document.addEventListener("click", async (event) => {
  const b = event.target.closest("button,a,#time-ruler");
  if (!b) return;
  try {
    if (b.matches("[data-view]")) setView(b.dataset.view);
    else if (b.matches("[data-tab]")) {
      app.tab = b.dataset.tab;
      refreshInspector();
    } else if (b.matches("[data-select]"))
      selectSegment(b.dataset.select, b.dataset.kind, b.dataset.var);
    else if (b.matches("[data-issue]"))
      locateIssue(b.dataset.rid, Number(b.dataset.issue));
    else if (b.matches("[data-open-revision]"))
      selectRevision(b.dataset.openRevision);
    else if (b.matches("[data-asset]")) assetDialog(b.dataset.asset);
    else if (b.matches("[data-withdraw]")) {
      const id = b.dataset.withdraw;
      openModal(
        "撤回素材 · " + id,
        '<p class="lede">撤回后，引用此素材的修订将重新进入审核。</p><div class="dialog-foot">' +
          cancelButton +
          '<button class="button warn" data-confirm-withdraw="' +
          e(id) +
          '" data-submit>确认撤回</button></div>',
      );
    } else if (b.matches("[data-confirm-withdraw]"))
      await action(
        "withdraw",
        { asset_id: b.dataset.confirmWithdraw },
        { base: app.state.current, success: "已记录素材撤回" },
      );
    else if (b.matches("[data-cmd]")) await runCommand(b.dataset.cmd);
    else if (b.id === "time-ruler") {
      const rect = b.getBoundingClientRect();
      seek(
        Math.floor(((event.clientX - rect.left) / rect.width) * frameCount()),
      );
    }
  } catch (err) {
    showError(err.message);
  }
});
document.addEventListener("input", (event) => {
  const el = event.target;
  if (el.id === "scrubber") seek(Number(el.value));
  if (el.id === "asset-filter") {
    const p = el.selectionStart,
      value = el.value;
    $("#content").innerHTML = assetPage(value);
    const input = $("#asset-filter");
    input.focus();
    input.setSelectionRange(p, p);
  }
});
document.addEventListener("change", (event) => {
  const el = event.target;
  if (el.id === "revision-select") selectRevision(el.value);
  if (el.id === "role-filter") $("#content").innerHTML = eventPage(el.value);
});
document.addEventListener("keydown", (event) => {
  if (
    app.view !== "studio" ||
    !revision() ||
    $("#modal").open ||
    event.altKey ||
    event.ctrlKey ||
    event.metaKey ||
    event.target.closest("input,textarea,select,button,a")
  )
    return;
  if (event.code === "Space") {
    event.preventDefault();
    togglePlay();
  } else if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
    event.preventDefault();
    seek(app.frame + (event.key === "ArrowLeft" ? -1 : 1));
  }
});
load();
function recordEditor(actionType) {
  const isAsset = actionType === "update_assets",
    base = app.state.current,
    requestId = crypto.randomUUID();
  const keep = (asset) =>
    Object.fromEntries(
      [
        "id",
        "file",
        "sku",
        "sku_evidence",
        "uses",
        "rights_evidence",
        "valid_from",
        "valid_to",
        "shots",
      ]
        .filter((k) => Object.hasOwn(asset, k))
        .map((k) => [k, asset[k]]),
    );
  const assets = app.state.assets || [];
  const sample = isAsset
    ? { assets: assets.length ? [keep(assets[0])] : [] }
    : { brief: app.state.brief, product: app.state.product };
  const fields =
    (isAsset && assets.length
      ? '<label>以现有记录为模板<select id="record-template" class="control">' +
        assets
          .map((a, n) => '<option value="' + n + '">' + e(a.id) + "</option>")
          .join("") +
        "</select></label>"
      : "") +
    "<label>" +
    (isAsset ? "素材记录" : "活动简报与商品卡") +
    '（JSON）<textarea class="control record-code" name="payload" spellcheck="false" required>' +
    e(pretty(sample)) +
    "</textarea></label>" +
    (isAsset
      ? '<label>新增或替换的原片<input type="file" name="media" multiple accept=".mp4,.mov,.mkv,.webm"><span class="hint">填写新的 ID 可追加素材，沿用原 ID 会更新该记录。上传文件名须与记录中的 file 匹配。</span></label>'
      : '<p class="hint">更改商品事实会同步更新对应字幕，并生成待重新送审的版本。</p>');
  openModal(
    isAsset ? "补充或替换镜头素材" : "修改活动与商品资料",
    '<form id="record-form" class="form-grid">' +
      fields +
      '<div class="dialog-foot">' +
      cancelButton +
      '<button class="button primary" data-submit>保存并重新审片</button></div></form>',
  );
  const form = $("#record-form");
  if ($("#record-template"))
    $("#record-template").onchange = (ev) =>
      (form.elements.payload.value = pretty({
        assets: [keep(assets[Number(ev.target.value)])],
      }));
  form.onsubmit = async (ev) => {
    ev.preventDefault();
    if (app.busy) return;
    try {
      const f = new FormData(form),
        payload = JSON.parse(f.get("payload"));
      if (isAsset) {
        if (!Array.isArray(payload.assets) || !payload.assets.length)
          throw new Error("请提供至少一条素材记录");
        const files = f.getAll("media").filter((x) => x.size > 0),
          seen = new Set();
        for (const file of files) {
          if (
            seen.has(file.name) ||
            !payload.assets.some(
              (a) => a.file?.split(/[\\/]/).pop() === file.name,
            )
          )
            throw new Error("原片文件名重复或未被素材记录引用：" + file.name);
          seen.add(file.name);
        }
        busy(true, "正在保存补拍素材…");
        try {
          for (const file of files) {
            const res = await jsonFetch("/api/upload", {
              method: "POST",
              headers: {
                "Content-Type": "application/octet-stream",
                "X-Filename": encodeURIComponent(file.name),
              },
              body: file,
            });
            for (const a of payload.assets)
              if (a.file?.split(/[\\/]/).pop() === file.name) a.file = res.path;
          }
        } finally {
          busy(false);
        }
      } else if (!payload.product || !payload.brief)
        throw new Error("修改需要同时提供 brief 与 product");
      await action(
        actionType,
        isAsset
          ? { assets: payload.assets }
          : {
              product: payload.product,
              brief: payload.brief,
              ...(payload.subtitles ? { subtitles: payload.subtitles } : {}),
            },
        { base, requestId, success: "已保存资料并更新审核状态" },
      );
    } catch (err) {
      showError(err.message);
    }
  };
}
