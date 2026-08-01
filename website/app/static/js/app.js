/* 选题编辑台 · 前端逻辑（原生 JS，无框架） */
"use strict";

/* ---------- 工具 ---------- */

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];

async function api(url, opts = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(`${res.status} ${text.slice(0, 300)}`);
  }
  const ct = res.headers.get("content-type") || "";
  return ct.includes("json") ? res.json() : res.text();
}

const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const linkify = (s) =>
  esc(s).replace(/(https?:\/\/[^\s<>"']+)/g,
    '<a href="$1" target="_blank" rel="noopener">$1</a>');

function parseJSON(s, fallback) {
  try {
    const value = JSON.parse(s);
    return value == null ? fallback : value;
  } catch { return fallback; }
}

function toast(msg, ms = 2600) {
  const el = $("#toast");
  if (!el) return;
  el.textContent = msg;
  el.classList.add("show");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.remove("show"), ms);
}

const JOB_TYPE_LABEL = {
  scheduled: "定时选题", manual: "手动选题",
  redo_full: "整体重做", redo_editorial: "重做编辑判断与选题 Word",
  redo_partial: "部分重做", adhoc: "临时任务",
  writing_outline: "书写提纲",
};
const JOB_STATUS_LABEL = { skipped: "已跳过" };
const jobStatusLabel = (status) => JOB_STATUS_LABEL[status] || status;

const ARTICLE_CLASS = {
  information_brief: { label: "资讯-小稿件", tone: "brief" },
  information_feature: { label: "资讯-中深度/深度资讯", tone: "feature" },
  deep_feature: { label: "深度稿件", tone: "deep" },
};

function articleMeta(t) {
  const code = t.article_class || t.editorial?.article_class || "";
  const fallback = ARTICLE_CLASS[code] || {};
  return {
    code,
    label: t.article_class_label || t.editorial?.article_class_label || fallback.label || "未分类",
    cycle: t.writing_cycle || t.editorial?.writing_cycle || "",
    plan: t.section_plan || t.editorial?.section_plan || "",
    tone: fallback.tone || "none",
  };
}

function safeHref(value) {
  try {
    const url = new URL(String(value || ""), location.origin);
    return ["http:", "https:"].includes(url.protocol) ? url.href : "#";
  } catch { return "#"; }
}

function fmtTime(iso) {
  if (!iso) return "–";
  return String(iso).replace("T", " ").slice(5, 19);
}

function fmtDuration(start, end) {
  if (!start) return "–";
  const t0 = new Date(start), t1 = end ? new Date(end) : new Date();
  const sec = Math.max(0, Math.round((t1 - t0) / 1000));
  if (sec < 60) return sec + "s";
  return Math.floor(sec / 60) + "m" + (sec % 60) + "s";
}

/* ---------- 全局：运行状态徽标 + 页脚时钟 ---------- */

async function pollRunner() {
  const badge = $("#runner-badge");
  if (!badge) return;
  try {
    const s = await api("/api/runner/status");
    const busy = Boolean(s.running || s.queued > 0);
    if (s.running) {
      badge.hidden = false;
      $("#runner-badge-text").textContent =
        `运行中 · ${JOB_TYPE_LABEL[s.running.job_type] || s.running.job_type}` +
        (s.queued ? ` · 队列 ${s.queued}` : "");
    } else if (s.queued > 0) {
      badge.hidden = false;
      $("#runner-badge-text").textContent = `队列等待 ${s.queued}`;
    } else {
      badge.hidden = true;
    }
    if (pollRunner._wasBusy && !busy) {
      window.dispatchEvent(new CustomEvent("topicops:job-finished"));
    }
    pollRunner._wasBusy = busy;
  } catch { /* 静默 */ }
}

function startClock() {
  const el = $("#footer-clock");
  if (!el) return;
  const tick = () => {
    el.textContent = new Date().toLocaleString("zh-CN", { hour12: false });
  };
  tick();
  setInterval(tick, 1000);
}

/* ---------- 抽屉通用 ---------- */

function openDrawer(html) {
  $("#drawer-body").innerHTML = html;
  showScrim();
  requestAnimationFrame(() => $("#drawer").classList.add("open"));
}
function closeDrawer() {
  $("#drawer").classList.remove("open");
  hideScrim();
}
let scrimTimer = 0;
function showScrim() {
  const scrim = $("#scrim");
  clearTimeout(scrimTimer);
  scrim.hidden = false;
  requestAnimationFrame(() => scrim.classList.add("visible"));
}
function hideScrim() {
  const scrim = $("#scrim");
  scrim.classList.remove("visible");
  scrimTimer = setTimeout(() => {
    if (!scrim.classList.contains("visible")) scrim.hidden = true;
  }, 320);
}
function bindDrawer() {
  $("#drawer-close")?.addEventListener("click", closeDrawer);
  $("#scrim")?.addEventListener("click", closeDrawer);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeDrawer(); });
}

/* ============================================================
   页面一：今日看板
   ============================================================ */

const SEAL_MAP = {
  submitted: ["seal-cinnabar", "报送"], approved: ["seal-cinnabar", "报送"],
  published: ["seal-cinnabar", "已发"], candidate: ["seal-indigo", "候选"],
  needs_verification: ["seal-indigo", "待核"], shortlisted: ["seal-indigo", "入围"],
  rejected: ["seal-ash", "落选"], duplicate: ["seal-ash", "重复"], expired: ["seal-ash", "过期"],
};
const DIMS = [
  ["时效", "score_timeliness", 20], ["主体", "score_company", 15],
  ["事件", "score_event", 15], ["矛盾", "score_contradiction", 20],
  ["流量", "score_traffic", 10], ["延展", "score_extension", 10],
  ["证据", "score_evidence", 10],
];

function ringSVG(score) {
  const r = 26, c = 2 * Math.PI * r;
  const off = c * (1 - Math.min(100, score || 0) / 100);
  const color = score >= 80 ? "var(--cinnabar)" : score >= 60 ? "var(--indigo)" : "var(--ash)";
  return `<svg class="ring" viewBox="0 0 64 64">
    <circle class="track" cx="32" cy="32" r="${r}" fill="none" stroke-width="3"/>
    <circle cx="32" cy="32" r="${r}" fill="none" stroke="${color}" stroke-width="3"
      stroke-linecap="butt" stroke-dasharray="${c.toFixed(1)}" stroke-dashoffset="${off.toFixed(1)}"
      transform="rotate(-90 32 32)"/>
    <text x="32" y="37" text-anchor="middle" class="ring-num" fill="${color}">${score ?? "–"}</text>
  </svg>`;
}

function dimsHTML(t) {
  return `<div class="card-dims">` + DIMS.map(([label, key, max]) => {
    const v = t[key] || 0;
    const pct = Math.round((v / max) * 100);
    return `<div class="dim"><span>${label}</span><span class="bar"><i style="width:${pct}%"></i></span><span class="n">${v}</span></div>`;
  }).join("") + `</div>`;
}

function cardHTML(t, group) {
  const [sealCls, sealText] = SEAL_MAP[t.status] || ["seal-ash", t.status || "?"];
  const article = articleMeta(t);
  const contra = parseJSON(t.contradictions_json, []);
  const contraHTML = article.code !== "information_brief" && contra.length
    ? `<ul class="card-contra">` + contra.map((c, i) =>
        `<li><b>矛盾${i + 1}</b>${esc(c)}</li>`).join("") + `</ul>`
    : "";
  let redpen = "";
  if (group === "passed") {
    const note = t.rejection_reason || t.dedupe_conclusion || "";
    if (note) redpen = `<p class="redpen">${esc(note)}</p>`;
  }
  const meta = [
    t.company, t.industry, t.event_type,
    article.cycle, article.plan, `信源×${t.source_count ?? 0}`,
  ].filter(Boolean).map(esc).join("<span>·</span>");
  return `<article class="card" data-id="${esc(t.topic_id)}">
    <div class="card-score">${ringSVG(t.score_total)}<span class="ring-cap">总分</span></div>
    <div class="card-main">
      <div class="card-head"><span class="seal ${sealCls}">${sealText}</span><h3>${esc(t.suggested_title)}</h3></div>
      <div class="article-tag ${article.tone}">${esc(article.label)}</div>
      <div class="card-meta">${meta}</div>
      <p class="card-event">${esc(t.latest_event || "")}</p>
      ${contraHTML}
      ${dimsHTML(t)}
      ${redpen}
    </div>
  </article>`;
}

function emptyHTML(text, withRun) {
  return `<div class="empty">${esc(text)}${withRun
    ? `<br><button class="btn danger" id="btn-empty-run">立即运行今日选题</button>` : ""}</div>`;
}

function detailHTML(d) {
  const [sealCls, sealText] = SEAL_MAP[d.status] || ["seal-ash", d.status || "?"];
  const ed = d.editorial || {};
  const article = articleMeta({ ...d, editorial: ed });
  const outline = parseJSON(ed.outline_json, []);
  const trigger = parseJSON(ed.news_trigger_json, []);
  const kv = [
    ["稿件分类", article.label], ["建议周期", article.cycle], ["结构", article.plan],
    ["公司", d.company], ["行业", d.industry], ["事件类型", d.event_type],
    ["发现日期", d.discovered_date], ["事件时间", d.event_date],
    ["核心问题", ed.core_question], ["统摄判断", ed.thesis], ["最强数字", ed.main_number],
    ["流量信号", d.traffic_signal], ["采访方向", d.interview_direction],
    ["表述风险", d.wording_risk], ["指纹", (d.fingerprint || "").slice(0, 16) + "…"],
  ].filter(([, v]) => v);
  const srcHTML = (d.sources || []).map((s) => {
    const gCls = s.grade === "S" ? "seal-cinnabar" : s.grade === "A" ? "seal-indigo" : "seal-ash";
    return `<div class="src-item">
      <div class="src-head"><span class="seal ${gCls}">${esc(s.grade)}</span>
        <a class="src-title" href="${esc(safeHref(s.url))}" target="_blank" rel="noopener">${esc(s.title)}</a></div>
      ${s.quote_text ? `<div class="src-quote">${esc(s.quote_text)}</div>` : ""}
      <div class="src-meta">${esc(s.name)} · ${esc(s.published_at || "")}${s.directly_citable ? " · 可直接引用" : ""}</div>
    </div>`;
  }).join("");
  const decisionRows = [...(d.decisions || [])].reverse();
  const tlHTML = decisionRows.map((x, index) =>
    `<li><div class="t-meta">${index === 0 ? "当前判断" : "历史记录，已被后续判断覆盖"}</div>
      ${esc(x.old_status || "∅")} → <b>${esc(x.new_status)}</b>
      ${x.reason ? `<br>${esc(x.reason)}` : ""}
      <div class="t-meta">${esc(x.actor)} · ${fmtTime(x.decided_at)}</div></li>`
  ).join("");
  return `
    <span class="seal ${sealCls}">${sealText}</span>
    <h3>${esc(d.suggested_title)}</h3>
    <div class="sub mono">${esc(d.topic_id)}</div>
    <dl class="kv">${kv.map(([k, v]) => `<dt>${k}</dt><dd>${linkify(v)}</dd>`).join("")}</dl>
    ${trigger.length ? `<h4>新闻触发</h4><ul class="card-contra">${trigger.map((t) => `<li>${esc(typeof t === "object" ? t.text : t)}</li>`).join("")}</ul>` : ""}
    ${outline.length ? `<h4>${article.code === "information_brief" ? "写稿要点" : "提纲"}</h4><ul class="card-contra">${outline.map((t) => `<li>${esc(t)}</li>`).join("")}</ul>` : ""}
    <h4>信源（${(d.sources || []).length}）</h4>${srcHTML || '<div class="empty">无信源记录</div>'}
    <h4>状态流转</h4>${tlHTML ? `<ul class="timeline">${tlHTML}</ul>` : '<div class="empty">无流转记录</div>'}
  `;
}

function initIndex() {
  const date = window.PAGE.date;
  let topics = [];
  let activeClass = "all";
  let pending = null; // 待确认任务载荷

  /* --- 数据加载 --- */
  async function loadSummary() {
    const s = await api(`/api/summary?date=${date}`);
    $("#m-raw").textContent = s.raw_materials;
    $("#m-qualified").textContent = s.qualified_materials;
    $("#m-submitted").textContent = s.submitted;
    $("#m-candidate").textContent = s.candidate;
    $("#m-passed").textContent = s.passed;
    $("#m-unverified").textContent = s.needs_verification;
    $("#count-submitted").textContent = `${s.submitted} 题`;
    $("#count-candidate").textContent = `${s.candidate} 题`;
    $("#count-passed").textContent = `${s.passed} 题`;
    return s;
  }

  async function loadTopics() {
    const r = await api(`/api/topics?date=${date}&group=all`);
    topics = r.topics;
    renderTopics();
  }

  function renderTopics() {
    const visible = activeClass === "all"
      ? topics
      : topics.filter((t) => t.article_class === activeClass);
    const groups = { submitted: [], candidate: [], passed: [] };
    for (const t of visible) {
      for (const g of Object.keys(groups)) {
        if ({ submitted: ["submitted", "approved", "published"],
              candidate: ["candidate", "needs_verification", "shortlisted"],
              passed: ["rejected", "duplicate", "expired"] }[g].includes(t.status)) {
          groups[g].push(t);
        }
      }
    }
    for (const g of Object.keys(groups)) {
      const box = $(`#group-${g}`);
      box.innerHTML = groups[g].length
        ? groups[g].map((t) => cardHTML(t, g)).join("")
        : emptyHTML(g === "submitted" ? "本组暂无题目" : "本组暂无题目", false);
    }
    $$(".card").forEach((el) =>
      el.addEventListener("click", () => openTopic(el.dataset.id)));
    for (const g of Object.keys(groups)) {
      $(`#count-${g}`).textContent = `${groups[g].length} 题`;
    }
    $$("#class-filter button").forEach((button) => {
      const code = button.dataset.class;
      const count = code === "all"
        ? topics.length
        : topics.filter((t) => t.article_class === code).length;
      const base = button.dataset.label || button.textContent.replace(/\s*\(\d+\)$/, "");
      button.dataset.label = base;
      button.textContent = `${base} (${count})`;
    });
  }

  async function loadArtifacts() {
    for (const type of ["word", "xlsx", "sqlite"]) {
      const a = $(`#dl-${type === "xlsx" ? "excel" : type}`);
      try {
        const r = await api(`/api/artifacts?date=${date}&type=${type}&check=1`);
        if (r.exists) {
          a.href = `/api/artifacts?date=${date}&type=${type}`;
          a.classList.remove("disabled");
          a.style.opacity = "";
          a.style.pointerEvents = "";
        } else {
          a.removeAttribute("href");
          a.style.opacity = .4;
          a.style.pointerEvents = "none";
        }
      } catch { /* 静默 */ }
    }
    try {
      const quality = await api(`/api/quality?date=${date}`);
      const state = $("#quality-state");
      state.textContent = quality.complete
        ? "写作质量闭环：DeepSeek初改 · Codex复审 · DeepSeek终改已完成"
        : quality.started ? "写作质量闭环：处理中" : "";
      const initial = $("#dl-initial-word");
      if (quality.files.initial_word) {
        initial.hidden = false;
        initial.href = `/api/quality/initial_word?date=${date}`;
      }
      const review = $("#dl-codex-review");
      if (quality.files.codex_review) {
        review.hidden = false;
        review.href = `/api/quality/codex_review?date=${date}`;
      }
    } catch { /* 静默 */ }
  }

  async function openTopic(id) {
    try {
      const d = await api(`/api/topics/${encodeURIComponent(id)}`);
      openDrawer(detailHTML(d));
    } catch (e) { toast("加载详情失败：" + e.message); }
  }

  /* --- 空库状态 --- */
  async function guardEmpty() {
    const s = await loadSummary();
    if (s.ledger_missing) {
      for (const g of ["submitted", "candidate", "passed"]) {
        $(`#group-${g}`).innerHTML = "";
      }
      $("#group-submitted").innerHTML = emptyHTML(
        "台账库尚未生成——今天还没有选题数据，可先手动运行一次。", true);
      $("#btn-empty-run")?.addEventListener("click", () =>
        openConfirm({ job_type: "manual", instruction: "", biz_date: date }));
      $("#art-hint").textContent = "产物将在首次任务完成后出现。";
      return false;
    }
    return true;
  }

  /* --- 日期导航 --- */
  const shift = (days) => {
    const d = new Date(date + "T00:00:00Z");
    d.setUTCDate(d.getUTCDate() + days);
    const s = d.toISOString().slice(0, 10);
    location.href = `/?date=${s}`;
  };
  $("#date-prev").addEventListener("click", () => shift(-1));
  $("#date-next").addEventListener("click", () => shift(1));
  $("#date-today").addEventListener("click", () => { location.href = "/"; });
  $$("#class-filter button").forEach((button) =>
    button.addEventListener("click", () => {
      activeClass = button.dataset.class;
      $$("#class-filter button").forEach((item) => item.classList.toggle("on", item === button));
      renderTopics();
    }));

  /* --- 指令中心 --- */
  const input = $("#cmd-input");
  const card = $("#confirm-card");
  const wordInput = $("#outline-word");
  let uploadedWord = null;

  function resetUploadedWord() {
    uploadedWord = null;
    wordInput.value = "";
    $("#outline-word-name").textContent = "未上传时使用当天最终选题 Word";
    $("#btn-remove-word").hidden = true;
  }

  $("#btn-pick-word").addEventListener("click", () => wordInput.click());
  $("#btn-remove-word").addEventListener("click", resetUploadedWord);
  wordInput.addEventListener("change", () => {
    const file = wordInput.files[0];
    if (!file) return resetUploadedWord();
    if (!file.name.toLowerCase().endsWith(".docx")) {
      toast("仅支持 .docx 格式的 Word 文件");
      return resetUploadedWord();
    }
    if (file.size > 20 * 1024 * 1024) {
      toast("Word 文件不能超过20MB");
      return resetUploadedWord();
    }
    uploadedWord = { file, upload_id: "" };
    $("#outline-word-name").textContent = `${file.name} · ${(file.size / 1024).toFixed(1)} KB`;
    $("#btn-remove-word").hidden = false;
  });

  async function ensureWordUploaded() {
    if (!uploadedWord || uploadedWord.upload_id) return uploadedWord?.upload_id || "";
    $("#outline-word-name").textContent = `正在上传 ${uploadedWord.file.name}…`;
    const result = await api(`/api/uploads/word?date=${encodeURIComponent(date)}`, {
      method: "POST",
      headers: {
        "Content-Type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "X-Filename": encodeURIComponent(uploadedWord.file.name),
      },
      body: uploadedWord.file,
    });
    uploadedWord.upload_id = result.upload_id;
    $("#outline-word-name").textContent = `${result.name} · 已上传`;
    return result.upload_id;
  }

  async function openConfirm(payload) {
    if (payload.job_type === "adhoc" && !payload.instruction.trim()) {
      toast("请先输入指令内容");
      input.focus();
      return;
    }
    try {
      const r = await api("/api/preview", { method: "POST", body: JSON.stringify(payload) });
      pending = { ...payload };
      $("#confirm-template").textContent = r.template;
      $("#confirm-date").textContent = r.biz_date;
      $("#confirm-type").value = r.job_type;
      $("#confirm-topics").textContent =
        (r.topic_ids || []).length ? `题目：${r.topic_ids.join(", ")}` : "";
      $("#confirm-prompt").textContent = r.prompt;
      $("#stamp").classList.remove("play");
      card.hidden = false;
      card.scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (e) { toast("生成预览失败：" + e.message); }
  }

  $("#confirm-type").addEventListener("change", (e) => {
    if (!pending) return;
    const type = e.target.value;
    if (type === "redo_partial" && !(pending.topic_ids || []).length) {
      openPicker((ids) => openConfirm({ ...pending, job_type: type, topic_ids: ids }));
      return;
    }
    openConfirm({ ...pending, job_type: type });
  });

  $("#btn-send").addEventListener("click", () =>
    openConfirm({ job_type: "adhoc", instruction: input.value, biz_date: date,
                  ingest: true }));
  $("#btn-adhoc").addEventListener("click", () =>
    openConfirm({ job_type: "adhoc", instruction: input.value, biz_date: date,
                  ingest: true }));
  $("#btn-writing-outline").addEventListener("click", async () => {
    try {
      const upload_id = await ensureWordUploaded();
      openConfirm({ job_type: "writing_outline", instruction: input.value, biz_date: date,
                    ingest: false, upload_id });
    } catch (e) { toast("Word 上传失败：" + e.message); }
  });
  $("#btn-redo-full").addEventListener("click", () => {
    if (!confirm("整体重做将把当天未发布题目留痕后作废，并重新执行完整选题流程。确认继续？")) return;
    openConfirm({ job_type: "redo_full", instruction: input.value, biz_date: date });
  });
  $("#btn-redo-editorial").addEventListener("click", () => {
    if (!confirm("将复用当天采集和DeepSeek语义审核结果，只重做编辑判断、报送题与选题Word。确认继续？")) return;
    openConfirm({ job_type: "redo_editorial", instruction: input.value, biz_date: date });
  });
  $("#btn-redo-partial").addEventListener("click", () =>
    openPicker((ids) =>
      openConfirm({ job_type: "redo_partial", instruction: input.value,
                    topic_ids: ids, biz_date: date })));

  $("#btn-cancel-confirm").addEventListener("click", () => { card.hidden = true; pending = null; });

  $("#btn-confirm").addEventListener("click", async () => {
    if (!pending) return;
    try {
      await api("/api/jobs", { method: "POST", body: JSON.stringify(pending) });
      $("#stamp").classList.add("play");
      input.value = "";
      pollRunner();
      setTimeout(() => {
        card.hidden = true;
        pending = null;
        toast("任务已受理，进入队列");
      }, 1100);
    } catch (e) { toast("提交失败：" + e.message); }
  });

  /* --- 部分重做选题器 --- */
  function openPicker(onDone) {
    const modal = $("#picker-modal");
    const list = $("#picker-list");
    const pickable = topics.filter((t) =>
      ["candidate", "needs_verification", "shortlisted", "rejected", "duplicate", "expired"]
        .includes(t.status));
    if (!pickable.length) { toast("当天没有可重做的候选/落选题目"); return; }
    list.innerHTML = pickable.map((t) => {
      const [cls, txt] = SEAL_MAP[t.status] || ["seal-ash", t.status];
      return `<label class="pick-item">
        <input type="checkbox" value="${esc(t.topic_id)}">
        <span><span class="t">${esc(t.suggested_title)}</span><br>
        <span class="m">${esc(t.topic_id)} · ${esc(t.company || "")} · 总分 ${t.score_total ?? "–"}</span>
        <span class="seal ${cls}" style="margin-left:8px;">${txt}</span></span>
      </label>`;
    }).join("");
    modal.hidden = false;
    showScrim();
    const close = () => { modal.hidden = true; hideScrim(); };
    $("#picker-cancel").onclick = close;
    $("#scrim").onclick = close;
    $("#picker-ok").onclick = () => {
      const ids = $$('input[type="checkbox"]:checked', list).map((c) => c.value);
      if (!ids.length) { toast("请至少勾选一道题"); return; }
      close();
      onDone(ids);
    };
  }

  /* --- 启动 --- */
  bindDrawer();
  guardEmpty().then((ok) => { if (ok) loadTopics(); });
  loadArtifacts();
  window.addEventListener("topicops:job-finished", async () => {
    const ok = await guardEmpty();
    if (ok) await loadTopics();
    await loadArtifacts();
  });
}

function initSamples() {
  const initial = window.SAMPLE_PAGE || {};
  let activeType = initial.sampleType === "outline" ? "outline" : "topic";
  const approvalLabel = { direct: "直接通过", modified: "修改后通过", adhoc: "临时选题通过" };
  const typeLabel = { topic: "选题", outline: "提纲" };
  const selectedWords = new Map();

  async function uploadWord(type, topicId, file) {
    if (!file) return "";
    const date = $(`#${type}-sample-date`).value;
    const result = await api(`/api/uploads/word?date=${encodeURIComponent(date)}`, {
      method: "POST",
      headers: {
        "Content-Type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "X-Filename": encodeURIComponent(file.name),
      },
      body: file,
    });
    return result.upload_id;
  }

  function dailyTable(type, sources, samples) {
    if (!sources.length) {
      const message = type === "topic"
        ? "该日期没有正式选题 Word，暂时不能保存选题样本"
        : "该日期尚无完成的书写提纲流程 Word，请先生成提纲 Word 后再登记通过";
      return `<div class="empty">${message}</div>`;
    }
    const saved = new Set(samples.filter((item) => item.topic_id).map((item) => item.topic_id));
    const rows = sources.map((source) => {
      return `<tr data-type="${type}" data-source-key="${esc(source.source_key)}" data-title="${esc(source.title)}">
        <td class="sample-topic-cell"><b>${esc(source.title)}</b><span>${esc(source.source_filename)} · Word 第 ${esc(source.page_number)} 页</span><p class="sample-source-preview">${esc(source.content_preview || "")}</p>${saved.has(source.source_key) ? '<em>已有样本</em>' : ""}</td>
        <td><select class="approval-mode" aria-label="通过方式">
          <option value="direct">直接通过</option><option value="modified">修改后通过</option><option value="adhoc">临时选题通过</option>
        </select></td>
        <td class="sample-word-cell">
          <input class="sample-row-file" type="file" accept=".docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document" hidden>
          <button class="btn small sample-row-pick" type="button" disabled>上传修改稿</button>
          <span class="sample-row-filename">仅修改后通过需要</span>
        </td>
        <td><textarea class="sample-row-note" rows="2" placeholder="可选：记录通过原因或修改原则"></textarea></td>
        <td><button class="btn solid small sample-row-save" type="button">保存${typeLabel[type]}样本</button></td>
      </tr>`;
    }).join("");
    return `<div class="sample-table-wrap"><table class="sample-table"><thead><tr>
      <th>${type === "topic" ? "正式选题 Word 内容" : "书写提纲 Word 内容"}</th><th>通过方式</th><th>修改后 Word</th><th>编辑说明</th><th>操作</th>
    </tr></thead><tbody>${rows}</tbody></table></div>`;
  }

  function savedTable(type, samples) {
    if (!samples.length) return `<div class="empty">暂无${typeLabel[type]}样本</div>`;
    const rows = samples.map((sample) => `<tr class="${sample.enabled ? "" : "sample-disabled"}" data-id="${esc(sample.sample_id)}">
      <td><b>${esc(sample.title)}</b><span class="sample-row-meta">${esc(sample.topic_id || "未关联报送题")}</span></td>
      <td class="mono">${esc(sample.biz_date || "未填日期")}</td>
      <td><span class="search-badge">${esc(approvalLabel[sample.approval_type])}</span></td>
      <td>${sample.enabled ? '<span class="sample-state on">学习中</span>' : '<span class="sample-state">已停用</span>'}</td>
      <td>${esc(sample.note || "—")}</td>
      <td><div class="sample-actions">
        <button class="btn small sample-view" type="button">查看</button>
        ${sample.source_path ? `<a class="btn small" href="/api/samples/${encodeURIComponent(sample.sample_id)}/word">Word</a>` : ""}
        <button class="btn small sample-toggle" type="button">${sample.enabled ? "停用" : "启用"}</button>
        <button class="btn small danger sample-delete" type="button">删除</button>
      </div></td>
    </tr>`).join("");
    return `<div class="sample-table-wrap saved"><table class="sample-table"><thead><tr>
      <th>样本</th><th>日期</th><th>通过方式</th><th>状态</th><th>编辑说明</th><th>操作</th>
    </tr></thead><tbody>${rows}</tbody></table></div>`;
  }

  function bindDailyRows(type) {
    $$(`#${type}-daily-table tbody tr`).forEach((row) => {
      const sourceKey = row.dataset.sourceKey;
      const key = sourceKey;
      const mode = $(".approval-mode", row);
      const picker = $(".sample-row-pick", row);
      const fileInput = $(".sample-row-file", row);
      const filename = $(".sample-row-filename", row);
      mode.onchange = () => {
        const modified = mode.value === "modified";
        picker.disabled = !modified;
        filename.textContent = modified ? (selectedWords.get(key)?.name || "请选择编辑修改后的 .docx") : "仅修改后通过需要";
      };
      picker.onclick = () => fileInput.click();
      fileInput.onchange = () => {
        const file = fileInput.files[0];
        if (!file) return;
        if (!file.name.toLowerCase().endsWith(".docx") || file.size > 20 * 1024 * 1024) {
          fileInput.value = "";
          selectedWords.delete(key);
          filename.textContent = "请选择20MB以内的 .docx";
          return toast("请选择20MB以内的 .docx 文件");
        }
        selectedWords.set(key, file);
        filename.textContent = `${file.name} · ${(file.size / 1024).toFixed(1)} KB`;
      };
      $(".sample-row-save", row).onclick = async (event) => {
        const button = event.currentTarget;
        const file = selectedWords.get(key);
        if (mode.value === "modified" && !file) return toast("修改后通过必须上传修改后的 Word");
        button.disabled = true;
        try {
          const upload_id = await uploadWord(type, sourceKey, file);
          await api("/api/samples", { method: "POST", body: JSON.stringify({
            sample_type: type, approval_type: mode.value, source_key: sourceKey,
            biz_date: $(`#${type}-sample-date`).value, title: row.dataset.title,
            note: $(".sample-row-note", row).value.trim(), upload_id,
          }) });
          selectedWords.delete(key);
          toast(`${typeLabel[type]}样本已保存并进入未来学习`);
          await load(type);
        } catch (error) { toast("保存失败：" + error.message, 4200); }
        finally { button.disabled = false; }
      };
    });
  }

  function bindSavedRows(type) {
    $$(`#${type}-saved-table tbody tr`).forEach((row) => {
      const id = row.dataset.id;
      $(".sample-view", row).onclick = async () => {
        const item = await api(`/api/samples/${encodeURIComponent(id)}`);
        openDrawer(`<h3>${esc(item.title)}</h3><div class="sub">${esc(typeLabel[item.sample_type])} · ${esc(approvalLabel[item.approval_type])}</div><pre class="sample-fulltext">${esc(item.content_text)}</pre>`);
      };
      $(".sample-toggle", row).onclick = async () => {
        await api(`/api/samples/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify({ enabled: row.classList.contains("sample-disabled") }) });
        await load(type);
      };
      $(".sample-delete", row).onclick = async () => {
        if (!confirm("删除该样本？删除后未来任务将不再学习。")) return;
        await api(`/api/samples/${encodeURIComponent(id)}`, { method: "DELETE" });
        toast(`${typeLabel[type]}样本已删除`);
        await load(type);
      };
    });
  }

  async function load(type = activeType) {
    const date = $(`#${type}-sample-date`).value;
    const [sourceResult, sampleResult] = await Promise.all([
      api(`/api/sample-sources?date=${encodeURIComponent(date)}&sample_type=${type}`),
      api(`/api/samples?sample_type=${type}`),
    ]);
    const result = sampleResult;
    $("#sample-count-topic").textContent = result.counts.topic;
    $("#sample-count-outline").textContent = result.counts.outline;
    $(`#${type}-daily-table`).innerHTML = dailyTable(type, sourceResult.sources, result.samples);
    $(`#${type}-saved-table`).innerHTML = savedTable(type, result.samples);
    bindDailyRows(type);
    bindSavedRows(type);
  }
  function switchWorkspace(type) {
    activeType = type;
    $$("#sample-workspace-tabs button").forEach((item) => item.classList.toggle("on", item.dataset.type === type));
    $("#topic-workspace").hidden = type !== "topic";
    $("#outline-workspace").hidden = type !== "outline";
    history.replaceState(null, "", `/samples?sample_type=${type}`);
    load(type).catch((error) => toast("读取样本库失败：" + error.message, 4200));
  }
  $$("#sample-workspace-tabs button").forEach((button) => button.onclick = () => switchWorkspace(button.dataset.type));
  for (const type of ["topic", "outline"]) {
    $(`#${type}-sample-date`).onchange = () => load(type).catch((error) => toast("读取报送题失败：" + error.message, 4200));
  }
  bindDrawer();
  switchWorkspace(activeType);
}

/* ============================================================
   页面二：任务记录
   ============================================================ */

function initJobs() {
  async function load() {
    const r = await api("/api/jobs?limit=100");
    const body = $("#jobs-body");
    $("#jobs-empty").hidden = r.jobs.length > 0;
    body.innerHTML = r.jobs.map((j) => `<tr data-id="${esc(j.job_id)}" tabindex="0" role="link">
      <td class="mono">${fmtTime(j.created_at)}</td>
      <td>${JOB_TYPE_LABEL[j.job_type] || esc(j.job_type)}</td>
      <td class="mono">${esc(j.biz_date)}</td>
      <td><span class="chip ${esc(j.status)}">${esc(jobStatusLabel(j.status))}</span></td>
      <td class="mono">${fmtDuration(j.started_at, j.finished_at)}</td>
      <td>${esc((j.user_instruction || j.error_text || "").slice(0, 40))}</td>
      <td>${["queued", "running"].includes(j.status)
        ? `<button class="btn small btn-cancel" data-id="${esc(j.job_id)}">取消</button>` : ""}</td>
    </tr>`).join("");
    $$("#jobs-body tr").forEach((tr) => {
      const navigate = (e) => {
        if (e.target.closest(".btn-cancel")) return;
        location.href = `/jobs/${encodeURIComponent(tr.dataset.id)}`;
      };
      tr.addEventListener("click", navigate);
      tr.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); navigate(e); }
      });
    });
    $$(".btn-cancel").forEach((b) =>
      b.addEventListener("click", async () => {
        await api(`/api/jobs/${b.dataset.id}/cancel`, { method: "POST" });
        toast("已取消");
        load();
      }));
    return r.jobs;
  }

  async function openJob(id) {
    const j = await api(`/api/jobs/${encodeURIComponent(id)}`);
    const arts = parseJSON(j.artifacts_json, {});
    const artLinks = [
      arts.word ? `<a class="btn small" href="/api/jobs/${encodeURIComponent(j.job_id)}/artifacts/word">下载本任务 Word</a>` : "",
      arts.excel ? `<a class="btn small" href="/api/jobs/${encodeURIComponent(j.job_id)}/artifacts/excel">下载本任务 Excel</a>` : "",
    ].filter(Boolean).join(" ");
    openDrawer(`
      <h3>${JOB_TYPE_LABEL[j.job_type] || esc(j.job_type)}</h3>
      <div class="sub mono">${esc(j.job_id)}</div>
      <dl class="kv">
        <dt>状态</dt><dd><span class="chip ${esc(j.status)}">${esc(jobStatusLabel(j.status))}</span></dd>
        <dt>选题日期</dt><dd class="mono">${esc(j.biz_date)}</dd>
        <dt>提交</dt><dd class="mono">${fmtTime(j.created_at)}</dd>
        <dt>开始</dt><dd class="mono">${fmtTime(j.started_at)}</dd>
        <dt>结束</dt><dd class="mono">${fmtTime(j.finished_at)}</dd>
        <dt>命令</dt><dd class="mono">${esc(j.command || "–")}</dd>
        ${j.error_text ? `<dt>错误</dt><dd style="color:var(--cinnabar)">${esc(j.error_text)}</dd>` : ""}
        ${j.user_instruction ? `<dt>用户指令</dt><dd>${esc(j.user_instruction)}</dd>` : ""}
      </dl>
      ${artLinks ? `<h4>产物</h4><p>${artLinks}</p>` : ""}
      <h4>发给 Codex 的提示词</h4>
      <pre class="confirm-prompt">${esc(j.prompt_text)}</pre>
      <h4>运行日志（尾部 200 行）</h4>
      <div class="terminal">${esc(j.log_tail || "（暂无日志）")}</div>
    `);
  }

  bindDrawer();
  load();
  setInterval(async () => {
    const jobs = await load();
    if (!jobs.some((j) => ["queued", "running"].includes(j.status))) return;
  }, 5000);
}

function initJobDetail() {
  const root = $("#job-detail-body");
  const id = root?.dataset.jobId;
  if (!id) return;
  let rendered = false;

  async function refresh() {
    try {
      const j = await api(`/api/jobs/${encodeURIComponent(id)}`);
      const arts = parseJSON(j.artifacts_json, {});
      const oldTerminal = $(".job-terminal", root);
      const pageScroll = window.scrollY;
      const terminalScroll = oldTerminal?.scrollTop || 0;
      const terminalAtBottom = !oldTerminal ||
        oldTerminal.scrollHeight - oldTerminal.scrollTop - oldTerminal.clientHeight < 40;
      const promptOpen = $(".job-prompt", root)?.open || false;
      const status = $("#job-detail-status");
      status.className = `chip ${j.status}`;
      status.textContent = jobStatusLabel(j.status);
      root.innerHTML = `
        <div class="job-runtime-grid">
          <dl class="kv">
            <dt>类型</dt><dd>${JOB_TYPE_LABEL[j.job_type] || esc(j.job_type)}</dd>
            <dt>选题日期</dt><dd class="mono">${esc(j.biz_date)}</dd>
            <dt>提交</dt><dd class="mono">${fmtTime(j.created_at)}</dd>
            <dt>开始</dt><dd class="mono">${fmtTime(j.started_at)}</dd>
            <dt>结束</dt><dd class="mono">${fmtTime(j.finished_at)}</dd>
            <dt>耗时</dt><dd class="mono">${fmtDuration(j.started_at, j.finished_at)}</dd>
            <dt>命令</dt><dd class="mono job-command">${esc(j.command || "–")}</dd>
            ${j.error_text ? `<dt>错误</dt><dd class="job-error">${esc(j.error_text)}</dd>` : ""}
          </dl>
          <div class="job-actions">
            ${["queued", "running"].includes(j.status) ? `<button class="btn small" id="detail-cancel">取消任务</button>` : ""}
            ${j.log_path ? `<a class="btn small" href="/api/jobs/${encodeURIComponent(j.job_id)}/log">下载完整日志</a>` : ""}
            ${arts.word ? `<a class="btn small" href="/api/jobs/${encodeURIComponent(j.job_id)}/artifacts/word">下载本任务 Word</a>` : ""}
            ${arts.excel ? `<a class="btn small" href="/api/jobs/${encodeURIComponent(j.job_id)}/artifacts/excel">下载本任务 Excel</a>` : ""}
          </div>
        </div>
        <h2 class="job-section-title">Codex 原始执行日志 <small>尾部 200 行 · ${["queued", "running"].includes(j.status) ? "自动刷新" : "已结束"}</small></h2>
        <div class="terminal job-terminal">${esc(j.log_tail || "（暂无日志）")}</div>
        <details class="job-prompt"><summary>查看发给 Codex 的完整提示词</summary><pre class="confirm-prompt">${esc(j.prompt_text)}</pre></details>`;
      $("#detail-cancel")?.addEventListener("click", async () => {
        await api(`/api/jobs/${encodeURIComponent(id)}/cancel`, { method: "POST" });
        toast("已取消");
        refresh();
      });
      const terminal = $(".job-terminal", root);
      if (terminal) {
        terminal.scrollTop = terminalAtBottom ? terminal.scrollHeight : terminalScroll;
      }
      const prompt = $(".job-prompt", root);
      if (prompt) prompt.open = promptOpen;
      if (rendered) window.scrollTo({ top: pageScroll, behavior: "instant" });
      rendered = true;
      return j.status;
    } catch (err) {
      root.innerHTML = `<div class="empty">任务详情读取失败：${esc(err.message)}</div>`;
      return "failed";
    }
  }

  refresh();
  const timer = setInterval(async () => {
    const status = await refresh();
    if (!["queued", "running"].includes(status)) clearInterval(timer);
  }, 3000);
}

/* ============================================================
   页面三：台账预览
   ============================================================ */

function initLedger() {
  let tables = [];
  let cur = null;
  let state = { page: 1, per: 50, col: "", val: "", sort: "", dir: "asc" };
  let searchData = null;
  let searchView = "topics";

  const statusLabel = (status) => ({
    submitted: "已报送", approved: "已通过", published: "已发布",
    rejected: "未入选", duplicate: "重复", expired: "已过期",
    candidate: "候选", needs_verification: "待核", shortlisted: "入围",
  }[status] || status || "未知");

  const statusTone = (status) => {
    if (["rejected", "duplicate", "expired"].includes(status)) return "reject";
    if (["candidate", "needs_verification", "shortlisted"].includes(status)) return "pending";
    return "";
  };

  function emptySearch(text) {
    return `<div class="empty">${esc(text)}</div>`;
  }

  function renderSearchResults() {
    if (!searchData) return;
    const rows = searchData[searchView] || [];
    const root = $("#ledger-search-results");
    if (!rows.length) {
      root.innerHTML = emptySearch("没有匹配结果");
      return;
    }
    if (searchView === "topics") {
      root.innerHTML = rows.map((t) => `<article class="search-result">
        <div class="search-result-title"><a href="/?date=${encodeURIComponent(t.discovered_date)}">${esc(t.suggested_title)}</a></div>
        <span class="search-badge ${statusTone(t.status)}">${esc(statusLabel(t.status))}</span>
        <div class="search-result-meta">${esc(t.company || "")} · ${esc(t.industry || "")} · 总分 ${t.score_total ?? "–"} · ${esc(t.article_class_label || "未分类")}</div>
        <p class="search-result-text">${esc(t.latest_event || "")}</p>
        <div class="search-result-reason">${esc(t.outcome_reason || "台账未记录具体原因")}</div>
      </article>`).join("");
    } else if (searchView === "jobs") {
      root.innerHTML = rows.map((j) => `<article class="search-result">
        <div class="search-result-title"><a href="/jobs/${encodeURIComponent(j.job_id)}">${esc(j.user_instruction || "未填写指令")}</a></div>
        <span class="search-badge ${j.status === "failed" ? "reject" : ""}">${esc(jobStatusLabel(j.status))}</span>
        <div class="search-result-meta">${esc(j.job_id)} · ${esc(JOB_TYPE_LABEL[j.job_type] || j.job_type)} · ${esc(fmtTime(j.created_at))}</div>
        ${j.error_text ? `<div class="search-result-reason">${esc(j.error_text)}</div>` : ""}
      </article>`).join("");
    } else if (searchView === "sources") {
      root.innerHTML = rows.map((s) => `<article class="search-result">
        <div class="search-result-title"><a href="${safeHref(s.url)}" target="_blank" rel="noopener">${esc(s.title)}</a></div>
        <span class="search-badge">${esc(s.grade || "–")}级</span>
        <div class="search-result-meta">${esc(s.name || "未知来源")} · ${esc(fmtTime(s.published_at))} · 关联：${esc(s.topic_title || s.company || "")}</div>
        <p class="search-result-text">${esc(s.supports || s.relevance_note || s.quote_text || "")}</p>
      </article>`).join("");
    } else {
      root.innerHTML = rows.map((m) => `<article class="search-result">
        <div class="search-result-title"><a href="${safeHref(m.url)}" target="_blank" rel="noopener">${esc(m.title)}</a></div>
        <span class="search-badge ${m.decision === "exclude" ? "exclude" : ""}">${esc(m.decision === "include" ? "纳入" : m.decision === "exclude" ? "排除" : "未审核")}</span>
        <div class="search-result-meta">${esc(m.source_channel || m.channel || "未知来源")} · ${esc(m.grade || "–")}级 · ${esc(fmtTime(m.published_at))} · 批次 ${esc(m.search_date || "–")}</div>
        <p class="search-result-text">${esc(m.summary_text || "")}</p>
        <div class="search-result-review">DeepSeek判断｜${esc(m.deepseek_outcome)}：${esc(m.deepseek_reason)}</div>
        <div class="search-result-reason">编辑去向｜${esc(m.pipeline_outcome)}：${esc(m.pipeline_reason)}</div>
      </article>`).join("");
    }
  }

  async function runSearch() {
    const query = $("#ledger-search-query").value.trim();
    if (query.length < 2) {
      toast("关键词至少2个字符");
      return;
    }
    $("#ledger-search-summary").textContent = "检索中…";
    $("#ledger-search-results").innerHTML = "";
    try {
      const params = new URLSearchParams({ q: query });
      searchData = await api(`/api/search?${params}`);
      history.replaceState(null, "", `/ledger?${params}`);
      const counts = {
        topics: searchData.topics.length, jobs: searchData.jobs.length,
        sources: searchData.sources.length, materials: searchData.materials.length,
      };
      $("#search-topic-count").textContent = `(${counts.topics})`;
      $("#search-job-count").textContent = `(${counts.jobs})`;
      $("#search-source-count").textContent = `(${counts.sources})`;
      $("#search-material-count").textContent = `(${counts.materials})`;
      $("#ledger-search-summary").textContent = `“${query}”共找到 ${Object.values(counts).reduce((a, b) => a + b, 0)} 条记录`;
      $("#ledger-search-tabs").hidden = false;
      renderSearchResults();
    } catch (e) {
      $("#ledger-search-summary").textContent = "检索失败";
      $("#ledger-search-results").innerHTML = emptySearch(e.message);
    }
  }

  async function loadTables() {
    const r = await api("/api/db/tables");
    tables = r.tables;
    if (r.missing) {
      $("#tabs").innerHTML = "";
      $("#tbl-body").innerHTML = "";
      $("#tbl-head").innerHTML = "";
      $("#tbl-total").textContent = "台账库尚未生成，先运行一次选题任务。";
      $("#filterbar").style.display = "none";
      return;
    }
    $("#tabs").innerHTML = tables.map((t, i) =>
      `<button data-name="${t.name}" class="${i === 0 ? "on" : ""}">${t.label}</button>`).join("");
    $$("#tabs button").forEach((b) =>
      b.addEventListener("click", () => selectTable(b.dataset.name)));
    selectTable(tables[0].name);
  }

  function selectTable(name) {
    cur = tables.find((t) => t.name === name);
    state = { page: 1, per: 50, col: "", val: "", sort: "", dir: "asc" };
    $$("#tabs button").forEach((b) => b.classList.toggle("on", b.dataset.name === name));
    $("#filter-col").innerHTML =
      `<option value="">（选择筛选列）</option>` +
      cur.columns.map((c) => `<option value="${esc(c)}">${esc(c)}</option>`).join("");
    $("#filter-val").value = "";
    loadRows();
  }

  async function loadRows() {
    const q = new URLSearchParams({
      page: state.page, per: state.per,
      col: state.col, val: state.val, sort: state.sort, dir: state.dir,
    });
    const r = await api(`/api/db/${cur.name}?${q}`);
    $("#tbl-head").innerHTML = r.columns.map((c) =>
      `<th data-col="${esc(c)}">${esc(c)}${state.sort === c
        ? `<span class="arrow">${state.dir === "asc" ? " ↑" : " ↓"}</span>` : ""}</th>`).join("");
    $("#tbl-body").innerHTML = r.rows.map((row) =>
      "<tr>" + r.columns.map((c) => {
        const v = row[c] == null ? "" : String(row[c]);
        const long = v.length > 60;
        const shown = long ? v.slice(0, 60) + "…" : v;
        return `<td><span class="${long ? "cell-clamp" : ""}">${linkify(shown)}</span>${
          long ? `<span class="cell-toggle" data-full="${esc(v)}">展开</span>` : ""}</td>`;
      }).join("") + "</tr>").join("");
    const pages = Math.max(1, Math.ceil(r.total / state.per));
    $("#tbl-total").textContent = `共 ${r.total} 行`;
    $("#pg-info").textContent = `${state.page} / ${pages}`;
    $("#pg-prev").style.visibility = state.page > 1 ? "visible" : "hidden";
    $("#pg-next").style.visibility = state.page < pages ? "visible" : "hidden";
    $$("#tbl-head th").forEach((th) =>
      th.addEventListener("click", () => {
        const c = th.dataset.col;
        if (state.sort === c) state.dir = state.dir === "asc" ? "desc" : "asc";
        else { state.sort = c; state.dir = "asc"; }
        loadRows();
      }));
    $$(".cell-toggle").forEach((t) =>
      t.addEventListener("click", () => {
        const cell = t.previousElementSibling;
        if (t.textContent === "展开") {
          cell.classList.remove("cell-clamp");
          cell.classList.add("cell-full");
          cell.innerHTML = linkify(t.dataset.full);
          t.textContent = "收起";
        } else {
          cell.classList.add("cell-clamp");
          cell.classList.remove("cell-full");
          cell.innerHTML = linkify(t.dataset.full.slice(0, 60) + "…");
          t.textContent = "展开";
        }
      }));
  }

  $("#filter-apply").addEventListener("click", () => {
    state.col = $("#filter-col").value;
    state.val = $("#filter-val").value.trim();
    state.page = 1;
    loadRows();
  });
  $("#filter-clear").addEventListener("click", () => {
    state.col = ""; state.val = ""; state.page = 1;
    $("#filter-col").value = ""; $("#filter-val").value = "";
    loadRows();
  });
  $("#pg-prev").addEventListener("click", () => { state.page--; loadRows(); });
  $("#pg-next").addEventListener("click", () => { state.page++; loadRows(); });

  $("#ledger-search-form").addEventListener("submit", (event) => {
    event.preventDefault();
    runSearch();
  });
  $$("#ledger-search-tabs button").forEach((button) =>
    button.addEventListener("click", () => {
      searchView = button.dataset.view;
      $$("#ledger-search-tabs button").forEach((item) => item.classList.toggle("on", item === button));
      renderSearchResults();
    }));

  loadTables();
  if ($("#ledger-search-query").value.trim().length >= 2) runSearch();
}

/* ============================================================
   页面四：设置
   ============================================================ */

function initSettings() {
  async function load() {
    const c = await api("/api/config");
    $("#cfg-cron").value = c.schedule.cron;
    $("#cfg-tz").value = c.site.timezone;
    $("#cfg-host").value = c.site.host;
    $("#cfg-port").value = c.site.port;
    $("#cfg-repo-path").value = c.repo.path;
    $("#cfg-ledger").value = c.repo.ledger_db;
    $("#cfg-codex-cmd").value = c.codex.command;
    $("#cfg-codex-args").value = (c.codex.extra_args || []).join(" ");
    $("#cfg-timeout").value = c.codex.timeout_sec;
    $("#cfg-retry").checked = !!c.codex.retry_once;
  }

  async function loadStatus() {
    const s = await api("/api/runner/status");
    $("#st-running").textContent = s.running
      ? `${JOB_TYPE_LABEL[s.running.job_type] || s.running.job_type}（${fmtTime(s.running.started_at)} 起）`
      : "空闲";
    $("#st-queued").textContent = s.queued;
    $("#st-cron").textContent = s.cron;
    $("#st-next").textContent = s.next_run ? fmtTime(s.next_run) : "–";
    $("#st-last").textContent = s.last_scheduled
      ? `${fmtTime(s.last_scheduled.created_at)} · ${s.last_scheduled.status}`
      : "尚无定时运行";
  }

  $("#cfg-save").addEventListener("click", async () => {
    const note = $("#save-note");
    try {
      const payload = {
        site: { timezone: $("#cfg-tz").value.trim(), host: $("#cfg-host").value.trim(),
                port: Number($("#cfg-port").value) || 8000 },
        repo: { path: $("#cfg-repo-path").value.trim(),
                ledger_db: $("#cfg-ledger").value.trim() },
        codex: { command: $("#cfg-codex-cmd").value.trim(),
                 extra_args: $("#cfg-codex-args").value.trim().split(/\s+/).filter(Boolean),
                 timeout_sec: Number($("#cfg-timeout").value) || 5400,
                 retry_once: $("#cfg-retry").checked },
        schedule: { cron: $("#cfg-cron").value.trim() },
      };
      const r = await api("/api/config", { method: "PUT", body: JSON.stringify(payload) });
      note.className = "save-note ok";
      note.textContent = r.warning ? r.warning : "已保存，cron 已重排。";
      loadStatus();
    } catch (e) {
      note.className = "save-note err";
      note.textContent = "保存失败：" + e.message;
    }
  });

  $("#btn-run-now").addEventListener("click", async () => {
    if (!confirm("立即运行今日选题？将调用 Codex 执行完整每日流程。")) return;
    try {
      await api("/api/jobs", { method: "POST", body: JSON.stringify({ job_type: "manual" }) });
      toast("已提交，任务进入队列");
      loadStatus();
    } catch (e) { toast("提交失败：" + e.message); }
  });

  load();
  loadStatus();
  setInterval(loadStatus, 5000);
}

function initRankings() {
  let period = "week";
  const date = $("#ranking-date");

  function rankingRows(rows) {
    if (!rows.length) {
      return '<div class="empty">当前区间没有新版公司统计。完成下一次 DeepSeek 语义审核后会自动出现。</div>';
    }
    return `<div class="ranking-table-wrap"><table class="ranking-table">
      <thead><tr><th>排名</th><th>公司</th><th>独立新闻</th><th>行业 / 来源</th><th>最近热点</th></tr></thead>
      <tbody>${rows.map((row, index) => `<tr>
        <td class="ranking-position">${index + 1}</td>
        <td><b>${esc(row.company)}</b></td>
        <td><strong>${row.source_count}</strong> 条</td>
        <td><span>${esc(row.industries.join("、") || "未分类")}</span><small>${esc(row.channels.join("、") || "来源未标")}</small></td>
        <td><details class="ranking-news"><summary>${esc(row.news[0]?.title || "查看新闻")}</summary>
          <ul>${row.news.map((news) => `<li>
            <a href="${esc(safeHref(news.url))}" target="_blank" rel="noopener">${esc(news.title)}</a>
            <span>${esc(news.source_channel)} · ${esc(fmtTime(news.published_at))}</span>
          </li>`).join("")}</ul>
        </details></td>
      </tr>`).join("")}</tbody>
    </table></div>`;
  }

  async function load() {
    try {
      const result = await api(`/api/company-rankings?period=${period}&date=${encodeURIComponent(date.value)}`);
      $("#ranking-range").textContent = `${result.start} 至 ${result.end}`;
      $("#ranking-days").textContent = result.covered_days.length;
      $("#ranking-materials").textContent = result.unique_included_materials;
      $("#ranking-identified").textContent = result.identified_materials;
      $("#ranking-list").innerHTML = rankingRows(result.rankings);
      $("#ranking-notice").innerHTML = result.legacy_days.length
        ? `<div class="ranking-notice">以下日期是旧版审核结果，未输出公司字段，未纳入排行：${esc(result.legacy_days.join("、"))}</div>`
        : "";
    } catch (error) {
      $("#ranking-list").innerHTML = `<div class="empty">排行榜读取失败：${esc(error.message)}</div>`;
    }
  }

  $$("#ranking-period button").forEach((button) => button.onclick = () => {
    period = button.dataset.period;
    $$("#ranking-period button").forEach((item) => item.classList.toggle("on", item === button));
    load();
  });
  date.onchange = load;
  load();
}

/* ---------- 启动分发 ---------- */

document.addEventListener("DOMContentLoaded", () => {
  startClock();
  pollRunner();
  setInterval(pollRunner, 5000);
  const page = document.body.dataset.page;
  if (page === "index") initIndex();
  else if (page === "jobs" && $("#job-detail-body")) initJobDetail();
  else if (page === "jobs") initJobs();
  else if (page === "ledger") initLedger();
  else if (page === "rankings") initRankings();
  else if (page === "samples") initSamples();
  else if (page === "settings") initSettings();
});
