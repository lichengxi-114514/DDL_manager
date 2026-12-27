"use strict";

const WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
const DAY_LETTERS = ["一", "二", "三", "四", "五", "六", "日"];
const SAMPLE_START = "2026-12-14";

let currentPlan = null;
let activeTier = 1;

/* ---------- 工具 ---------- */

function $(id) { return document.getElementById(id); }

function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  if (attrs) {
    for (const [key, value] of Object.entries(attrs)) {
      if (key === "class") node.className = value;
      else if (key === "text") node.textContent = value;
      else node.setAttribute(key, value);
    }
  }
  for (const child of children) {
    if (child != null) node.append(child);
  }
  return node;
}

function fmtMin(min) {
  const day = Math.floor(min / 1440);
  const rest = min % 1440;
  const text = String(Math.floor(rest / 60)).padStart(2, "0") + ":" + String(rest % 60).padStart(2, "0");
  return day > 0 ? "次日 " + text : text;
}

function fmtDur(min) {
  const h = Math.floor(min / 60);
  const m = min % 60;
  if (h && m) return h + "小时" + m + "分";
  if (h) return h + "小时";
  return m + "分";
}

async function api(method, path, body) {
  const options = { method, headers: { "Content-Type": "application/json" } };
  if (body !== undefined) options.body = JSON.stringify(body);
  try {
    const resp = await fetch(path, options);
    return await resp.json();
  } catch (err) {
    return { ok: false, error: { code: "network", message: "无法连接本地服务器：" + err } };
  }
}

function showError(error) {
  const box = $("global-error");
  box.replaceChildren();
  box.append(el("b", { text: "请求未通过：" + (error.message || error.code) }));
  if (Array.isArray(error.fields)) {
    for (const f of error.fields) {
      box.append(el("div", { text: "· " + f.field + "：" + f.message }));
    }
  }
  box.hidden = false;
  box.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function hideError() { $("global-error").hidden = true; }

/* ---------- 输入区渲染 ---------- */

function makeWeekdayToggles(selected) {
  const wrap = el("div", { class: "weekday-toggles" });
  DAY_LETTERS.forEach((letter, i) => {
    const btn = el("button", { type: "button", text: letter, "data-day": String(i) });
    if (selected.includes(i)) btn.classList.add("on");
    btn.addEventListener("click", () => btn.classList.toggle("on"));
    wrap.append(btn);
  });
  return wrap;
}

function readWeekdays(row) {
  return [...row.querySelectorAll(".weekday-toggles button.on")].map((b) => Number(b.dataset.day)).sort((a, b) => a - b);
}

/* ---------- 时间输入（时 / 分 两个数值框） ---------- */

function pad2(n) { return String(n).padStart(2, "0"); }

function shortHM(min) { return Math.floor(min / 60) + ":" + pad2(min % 60); }

function splitHHMM(value) {
  const match = /^(\d{1,2}):(\d{2})$/.exec(value || "");
  return match ? [match[1], match[2]] : ["", ""];
}

function clampOnChange(input, max) {
  input.addEventListener("change", () => {
    const raw = input.value.trim();
    if (raw === "") return;
    let n = Math.trunc(Number(raw));
    if (!Number.isFinite(n)) { input.value = ""; }
    else {
      if (n < 0) n = 0;
      if (n > max) n = max;
      input.value = String(n);
    }
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
}

function timePair(value) {
  const [hh, mm] = splitHHMM(value);
  const hour = el("input", { type: "number", class: "t-h", min: "0", max: "23", step: "1", placeholder: "时", "aria-label": "时", value: hh });
  const minute = el("input", { type: "number", class: "t-m", min: "0", max: "59", step: "5", placeholder: "分", "aria-label": "分", value: mm });
  clampOnChange(hour, 23);
  clampOnChange(minute, 59);
  return el("span", { class: "time-pair" }, hour, el("span", { class: "colon", text: ":" }), minute);
}

function setTimePair(wrap, value) {
  const [hh, mm] = splitHHMM(value);
  wrap.querySelector(".t-h").value = hh;
  wrap.querySelector(".t-m").value = mm;
}

function readTimePair(wrap) {
  const h = wrap.querySelector(".t-h").value.trim();
  const m = wrap.querySelector(".t-m").value.trim();
  if (h === "" || m === "") return "";
  const hh = Number(h);
  const mm = Number(m);
  if (!Number.isInteger(hh) || !Number.isInteger(mm)) return "";
  return pad2(hh) + ":" + pad2(mm);
}

function trashButton() {
  const ns = "http://www.w3.org/2000/svg";
  const btn = el("button", { class: "del", type: "button", title: "删除", "aria-label": "删除" });
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("width", "18");
  svg.setAttribute("height", "18");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "2");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  for (const d of [
    "M3 6h18",
    "M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2",
    "M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6",
    "M10 11v6",
    "M14 11v6",
  ]) {
    const path = document.createElementNS(ns, "path");
    path.setAttribute("d", d);
    svg.append(path);
  }
  btn.append(svg);
  return btn;
}

/* ---------- 固定日程课程表 ---------- */

const TT_COLORS = ["#7d95cf", "#6ca88b", "#c39a5f", "#a091c9", "#cc8e82", "#6fa6bd"];
const TT_HEIGHT = 640;

function minOf(hhmm) {
  const match = /^(\d{2}):(\d{2})$/.exec(hhmm || "");
  if (!match) return null;
  const total = Number(match[1]) * 60 + Number(match[2]);
  return total < 1440 ? total : null;
}

function timetableRange() {
  const wake = minOf(readTimePair($("habit-wake")));
  const bed = minOf(readTimePair($("habit-bed")));
  const start = wake === null ? 420 : wake;
  let end = bed === null ? 1440 : bed;
  if (end <= start) end = 1440; // 跨午夜或无效就寝时铺满到当日 24:00
  return [start, end];
}

function renderTimetable() {
  const box = $("event-timetable");
  box.replaceChildren();
  const [rangeStart, rangeEnd] = timetableRange();
  const span = rangeEnd - rangeStart;
  const events = [...$("rows-events").querySelectorAll(".row")].map((row) => {
    const pairs = row.querySelectorAll(".time-pair");
    return {
      title: row.querySelector('input[type="text"]').value.trim() || "未命名",
      weekdays: readWeekdays(row),
      start: minOf(readTimePair(pairs[0])),
      end: minOf(readTimePair(pairs[1])),
    };
  });

  const grid = el("div", { class: "tt-grid" },
    el("div", { class: "tt-corner" }),
    ...DAY_LETTERS.map((letter) => el("div", { class: "tt-day", text: letter })),
  );
  const ticks = [];
  for (let tick = Math.ceil(rangeStart / 120) * 120; tick < rangeEnd; tick += 120) ticks.push(tick);
  const gutter = el("div", { class: "tt-gutter" });
  for (const tick of ticks) {
    gutter.append(el("span", {
      style: "top:" + (((tick - rangeStart) / span) * 100).toFixed(2) + "%",
      text: fmtMin(tick),
    }));
  }
  grid.append(gutter);

  const lanesByDay = DAY_LETTERS.map(() => []);
  events.forEach((ev, index) => {
    if (ev.start === null || ev.end === null || ev.end <= ev.start) return;
    const start = Math.max(ev.start, rangeStart);
    const end = Math.min(ev.end, rangeEnd);
    if (end <= start) return;
    for (const day of ev.weekdays) {
      if (day >= 0 && day < 7) lanesByDay[day].push({ title: ev.title, index, start, end });
    }
  });

  let drawn = 0;
  lanesByDay.forEach((items, day) => {
    const col = el("div", { class: "tt-col" });
    for (const tick of ticks) {
      col.append(el("div", {
        class: "tt-line",
        style: "top:" + (((tick - rangeStart) / span) * 100).toFixed(2) + "%",
      }));
    }
    items.sort((a, b) => a.start - b.start || a.end - b.end);
    const laneEnds = [];
    const placed = items.map((item) => {
      let lane = laneEnds.findIndex((end) => end <= item.start);
      if (lane === -1) {
        lane = laneEnds.length;
        laneEnds.push(item.end);
      } else {
        laneEnds[lane] = item.end;
      }
      return { ...item, lane };
    });
    const laneCount = Math.max(laneEnds.length, 1);
    // 右侧若没有与之重叠的块，就把宽度延伸过去，避免整列日程被无关的重叠挤窄
    for (const item of placed) {
      let reach = laneCount;
      for (let l = item.lane + 1; l < laneCount; l++) {
        if (placed.some((o) => o.lane === l && o.start < item.end && o.end > item.start)) {
          reach = l;
          break;
        }
      }
      item.laneSpan = reach - item.lane;
    }
    for (const item of placed) {
      drawn += 1;
      const top = ((item.start - rangeStart) / span) * 100;
      const rawPx = ((item.end - item.start) / span) * TT_HEIGHT;
      const heightPx = Math.max(rawPx, 12);
      const height = (heightPx / TT_HEIGHT) * 100;
      const widthFrac = item.laneSpan / laneCount;
      let sizeClass = "";
      if (rawPx < 12) sizeClass = " tiny";
      else if (heightPx >= 44) sizeClass = " tall";
      else if (heightPx >= 26) sizeClass = " time";
      // 分栏后的窄块：两栏用窄体换行，三栏及以上每栏只容得下一个字，改为竖排
      if (widthFrac < 1 && sizeClass !== " tiny") {
        sizeClass += widthFrac <= 0.34 ? " vtext" : " narrow";
      }
      const block = el("button", {
        class: "tt-block" + sizeClass,
        type: "button",
        style: "top:" + top.toFixed(2) + "%;height:" + height.toFixed(2) + "%;left:" +
          ((item.lane / laneCount) * 100).toFixed(2) + "%;width:" + (widthFrac * 100).toFixed(2) +
          "%;--tt-color:" + TT_COLORS[item.index % TT_COLORS.length],
        title: item.title + " " + fmtMin(item.start) + "–" + fmtMin(item.end) + " · 点击编辑",
      });
      block.append(el("span", { class: "tt-title", text: item.title }));
      block.append(el("span", { class: "tt-time", text: shortHM(item.start) + "-" + shortHM(item.end) }));
      block.addEventListener("click", () => focusEventRow(item.index));
      col.append(block);
    }
    grid.append(col);
  });

  box.append(grid);
  if (drawn === 0) {
    box.append(el("div", { class: "tt-empty", text: "暂无固定日程，点右上「+ 添加」录入" }));
  }
  $("event-editor-summary").textContent = "编辑日程列表（" + events.length + " 条）";
}

function focusEventRow(index) {
  $("event-editor").open = true;
  const row = $("rows-events").querySelectorAll(".row")[index];
  if (!row) return;
  document.querySelectorAll("#rows-events .row-focus").forEach((r) => r.classList.remove("row-focus"));
  row.classList.add("row-focus");
  row.scrollIntoView({ behavior: "smooth", block: "center" });
  const title = row.querySelector('input[type="text"]');
  if (title) title.focus({ preventScroll: true });
  setTimeout(() => row.classList.remove("row-focus"), 1600);
}

function addEventRow(event) {
  const e = event || { title: "", weekdays: [0], start: "08:00", end: "09:30" };
  const row = el("div", { class: "row" });
  const title = el("input", { type: "text", placeholder: "日程名称", value: e.title });
  const days = makeWeekdayToggles(e.weekdays);
  const start = timePair(e.start);
  const end = timePair(e.end);
  const del = trashButton();
  del.addEventListener("click", () => row.remove());
  const top = el("div", { class: "row-line" }, title, del);
  const bottom = el("div", { class: "row-line" }, days, start, end);
  row.append(top, bottom);
  $("rows-events").append(row);
}

function addTaskRow(task) {
  const t = task || { title: "", deadline: "", duration_min: 60, importance: 3, splittable: true };
  const row = el("div", { class: "row" });
  const title = el("input", { type: "text", placeholder: "任务名称", value: t.title });
  const deadlineDate = el("input", { type: "date", class: "t-date", value: t.deadline ? t.deadline.slice(0, 10) : "" });
  const deadlineTime = timePair(t.deadline ? t.deadline.slice(11, 16) : "");
  const duration = el("input", { type: "number", class: "dur", min: "5", step: "5", value: String(t.duration_min), title: "预计时长（分钟）" });
  const importance = el("select", { title: "重要性 1–5" });
  for (let i = 5; i >= 1; i--) {
    const opt = el("option", { value: String(i), text: "★" + i });
    if (i === t.importance) opt.selected = true;
    importance.append(opt);
  }
  const splitLabel = el("label", { class: "splittable" });
  const split = el("input", { type: "checkbox" });
  split.checked = t.splittable !== false;
  splitLabel.append(split, document.createTextNode("可拆分"));
  const del = trashButton();
  del.addEventListener("click", () => row.remove());
  const top = el("div", { class: "row-line" }, title, deadlineDate, deadlineTime, duration);
  const bottom = el("div", { class: "row-line" }, importance, splitLabel, del);
  row.append(top, bottom);
  $("rows-tasks").append(row);
}

function addMealRow(meal, index) {
  const m = meal || { name: "", start: "12:00", end: "13:00" };
  const row = el("div", { class: "row", "data-meal": String(index) });
  const name = el("input", { type: "text", placeholder: "餐名", value: m.name });
  const start = timePair(m.start);
  const end = timePair(m.end);
  row.append(name, start, end);
  $("rows-meals").append(row);
}

function addOptionalRow(habit) {
  const h = habit || { name: "", start: "18:00", end: "19:00" };
  const row = el("div", { class: "row" });
  const name = el("input", { type: "text", placeholder: "习惯名称", value: h.name });
  const start = timePair(h.start);
  const end = timePair(h.end);
  const del = trashButton();
  del.addEventListener("click", () => row.remove());
  row.append(name, start, end, del);
  $("rows-optional").append(row);
}

function clearRows() {
  for (const id of ["rows-events", "rows-tasks", "rows-meals", "rows-optional"]) {
    $(id).replaceChildren();
  }
}

function renderInputs(state) {
  clearRows();
  setTimePair($("habit-wake"), state.habits.wake);
  setTimePair($("habit-bed"), state.habits.bed);
  $("flex-meals").checked = !!state.habits.flexible_meals;
  state.events.forEach(addEventRow);
  state.tasks.forEach(addTaskRow);
  (state.habits.meals || []).forEach(addMealRow);
  (state.habits.optional_habits || []).forEach(addOptionalRow);
  renderTimetable();
  const hasData = state.events.length > 0 || state.tasks.length > 0;
  $("empty-hint").hidden = hasData || currentPlan !== null;
}

/* ---------- 输入收集 ---------- */

function collectState() {
  const events = [...$("rows-events").querySelectorAll(".row")].map((row, i) => {
    const pairs = row.querySelectorAll(".time-pair");
    return {
      id: "ev" + (i + 1),
      title: row.querySelector('input[type="text"]').value.trim(),
      weekdays: readWeekdays(row),
      start: readTimePair(pairs[0]),
      end: readTimePair(pairs[1]),
    };
  });
  const tasks = [...$("rows-tasks").querySelectorAll(".row")].map((row, i) => {
    const date = row.querySelector(".t-date").value;
    const time = readTimePair(row.querySelector(".time-pair"));
    return {
      id: "t" + (i + 1),
      title: row.querySelector('input[type="text"]').value.trim(),
      deadline: date && time ? date + " " + time : "",
      duration_min: Number(row.querySelector("input.dur").value),
      importance: Number(row.querySelector("select").value),
      splittable: row.querySelector('input[type="checkbox"]').checked,
    };
  });
  const meals = [...$("rows-meals").querySelectorAll(".row")].map((row) => {
    const pairs = row.querySelectorAll(".time-pair");
    return {
      name: row.querySelector('input[type="text"]').value.trim(),
      start: readTimePair(pairs[0]),
      end: readTimePair(pairs[1]),
    };
  });
  const optional = [...$("rows-optional").querySelectorAll(".row")].map((row) => {
    const pairs = row.querySelectorAll(".time-pair");
    return {
      name: row.querySelector('input[type="text"]').value.trim(),
      start: readTimePair(pairs[0]),
      end: readTimePair(pairs[1]),
    };
  });
  return {
    habits: {
      wake: readTimePair($("habit-wake")),
      bed: readTimePair($("habit-bed")),
      meals,
      optional_habits: optional,
      flexible_meals: $("flex-meals").checked,
    },
    events,
    tasks,
  };
}

/* ---------- 计划渲染 ---------- */

function renderTabs(plan) {
  const tabs = $("tier-tabs");
  tabs.replaceChildren();
  plan.tiers.forEach((tier, i) => {
    const btn = el("button", { type: "button", text: tier.name });
    if (i === activeTier) btn.classList.add("active");
    btn.addEventListener("click", () => {
      activeTier = i;
      renderTabs(plan);
      renderTier(plan);
    });
    tabs.append(btn);
  });
  tabs.hidden = false;
}

function renderWarnings(tier) {
  const box = $("warnings");
  box.replaceChildren();
  const feasibility = tier.feasibility;
  if (feasibility && feasibility.message) {
    box.append(el("div", {
      class: "warn-banner info",
      text: feasibility.message,
    }));
  }
  for (const w of tier.warnings || []) {
    box.append(el("div", { class: "warn-banner", text: w.message }));
  }
  box.hidden = false;
}

function renderTierMeta(tier) {
  const p = tier.params;
  const box = $("tier-meta");
  box.replaceChildren();
  const chips = [
    ["每日专注上限", fmtDur(p.daily_cap_min)],
    ["单段时长", p.session_len_min + " 分"],
    ["段间休息", p.break_min + " 分"],
    ["任务门槛", "★≥" + p.min_importance],
    ["可选习惯", p.optional_habits === "skip" ? "可跳过" : "保留"],
    ["就餐模式", p.flexible_meals ? "灵活 ±60 分" : "固定"],
  ];
  for (const [label, value] of chips) {
    const chip = el("span", { class: "chip" });
    chip.append(document.createTextNode(label + " "));
    chip.append(el("b", { text: value }));
    box.append(chip);
  }
  box.hidden = false;
}

function renderMetrics(tier) {
  const m = tier.metrics;
  const box = $("metrics");
  box.replaceChildren();
  const rate = m.completion_rate == null ? "—" : (m.completion_rate * 100).toFixed(1) + "%";
  const items = [
    ["完成率", rate],
    ["总专注", fmtDur(m.focus_min)],
    ["任务切换次数", m.switches_before + " → " + m.switches_after],
    ["空余时间", fmtDur(m.idle_min)],
  ];
  for (const [label, value] of items) {
    box.append(el("div", { class: "metric" },
      el("div", { class: "label", text: label }),
      el("div", { class: "value", text: value }),
    ));
  }
  box.hidden = false;
}

function blockClass(block) {
  if (block.kind === "task") return "block task imp" + block.importance;
  return "block " + block.kind;
}

function renderDays(tier) {
  const daysBox = $("days");
  daysBox.replaceChildren();
  for (const day of tier.days) {
    const col = el("div", { class: "day-col" });
    const header = el("div", { class: "day-head" },
      el("div", { class: "date", text: day.date.slice(5) + " " + WEEKDAYS[day.weekday] }),
      el("div", { class: "win", text: fmtMin(day.window.start_min) + " – " + fmtMin(day.window.end_min) }),
      el("div", { class: "focus", text: "专注 " + fmtDur(day.focus_min) + " · 空余 " + fmtDur(day.idle_min) }),
    );
    col.append(header);
    const track = el("div", { class: "day-track" });
    const winStart = day.window.start_min;
    const span = day.window.end_min - winStart;
    const firstTick = Math.ceil(winStart / 120) * 120;
    for (let tick = firstTick; tick < day.window.end_min; tick += 120) {
      const line = el("div", {
        class: "grid-line",
        style: "top:" + (((tick - winStart) / span) * 100).toFixed(2) + "%",
      });
      line.append(el("span", { text: fmtMin(tick) }));
      track.append(line);
    }
    for (const block of day.blocks) {
      const top = ((block.start_min - winStart) / span) * 100;
      const height = Math.max(((block.end_min - block.start_min) / span) * 100, 2.0);
      const node = el("div", {
        class: blockClass(block),
        style: "top:" + top.toFixed(2) + "%;height:" + height.toFixed(2) + "%",
        title: fmtMin(block.start_min) + "–" + fmtMin(block.end_min) + " " + block.title +
          (block.importance ? "（★" + block.importance + "）" : "") +
          (block.note ? "（" + block.note + "）" : ""),
      });
      node.append(document.createTextNode(fmtMin(block.start_min) + " " + block.title));
      if (block.note) node.append(el("span", { class: "note", text: block.note }));
      track.append(node);
    }
    col.append(track);
    daysBox.append(col);
  }
  daysBox.hidden = false;
  $("legend").hidden = false;
}

const STATUS_CLASS = {
  "完成": "done",
  "滑档": "slide",
  "未纳入": "excluded",
  "窗口外": "outside",
};

function renderTaskStatus(tier) {
  const list = $("task-status-list");
  list.replaceChildren();
  const tasks = [...tier.tasks].sort((a, b) => b.importance - a.importance);
  for (const task of tasks) {
    const row = el("div", { class: "task-row" },
      el("span", { class: "stars", text: "★".repeat(task.importance) }),
      el("span", { class: "title", text: task.title }),
      el("span", { class: "badge " + (STATUS_CLASS[task.status] || "outside"), text: task.status }),
      el("span", { class: "detail", text: "已排 " + task.scheduled_min + "/" + task.duration_min + " 分钟" }),
    );
    if (task.gap_min) {
      row.append(el("span", { class: "detail", text: "缺口 " + task.gap_min + " 分钟" }));
    }
    if (task.est_completion && task.est_completion.at) {
      row.append(el("span", { class: "detail", text: "最早完成估计：" + task.est_completion.at }));
    }
    if (task.note) {
      row.append(el("span", { class: "detail", text: task.note }));
    }
    list.append(row);
  }
  $("task-status").hidden = false;
}

function renderTier(plan) {
  const tier = plan.tiers[activeTier];
  renderTierMeta(tier);
  renderWarnings(tier);
  renderMetrics(tier);
  renderDays(tier);
  renderTaskStatus(tier);
}

function renderPlan(plan) {
  currentPlan = plan;
  activeTier = plan.tiers.length > 1 ? 1 : 0;
  $("empty-hint").hidden = true;
  renderTabs(plan);
  renderTier(plan);
}

/* ---------- 动作 ---------- */

async function generate() {
  hideError();
  const state = collectState();
  const saved = await api("PUT", "/api/state", state);
  if (!saved.ok) return showError(saved.error);
  const startDate = $("start-date").value;
  if (!startDate) return showError({ message: "请先选择规划起始日期" });
  const res = await api("POST", "/api/plan", { start_date: startDate });
  if (!res.ok) return showError(res.error);
  renderPlan(res.plan);
}

async function loadExample() {
  hideError();
  const res = await api("GET", "/api/example");
  if (!res.ok) return showError(res.error);
  renderInputs(res.state);
  $("start-date").value = SAMPLE_START;
  const saved = await api("PUT", "/api/state", res.state);
  if (!saved.ok) return showError(saved.error);
}

async function init() {
  const today = new Date();
  $("start-date").value = today.toISOString().slice(0, 10);
  $("btn-example").addEventListener("click", loadExample);
  $("btn-plan").addEventListener("click", generate);
  $("add-event").addEventListener("click", () => {
    $("event-editor").open = true;
    addEventRow();
    renderTimetable();
  });
  $("add-task").addEventListener("click", () => addTaskRow());
  $("add-optional").addEventListener("click", () => addOptionalRow());
  $("rows-events").addEventListener("input", renderTimetable);
  $("rows-events").addEventListener("click", (e) => {
    if (e.target.closest(".del") || e.target.closest(".weekday-toggles button")) renderTimetable();
  });
  for (const id of ["habit-wake", "habit-bed"]) {
    clampOnChange($(id).querySelector(".t-h"), 23);
    clampOnChange($(id).querySelector(".t-m"), 59);
  }
  $("habit-wake").addEventListener("change", renderTimetable);
  $("habit-bed").addEventListener("change", renderTimetable);

  const res = await api("GET", "/api/state");
  if (res.ok) {
    renderInputs(res.state);
  } else {
    renderInputs({
      habits: { wake: "07:30", bed: "23:30", meals: [], optional_habits: [] },
      events: [],
      tasks: [],
    });
    showError(res.error);
  }

  // 演示模式：?auto=1 载入示例并直接生成，可加 tier=0..2 / err=1 / flex=1
  const params = new URLSearchParams(location.search);
  if (params.get("auto") === "1") {
    await loadExample();
    if (params.get("flex") === "1") $("flex-meals").checked = true;
    await generate();
    const tierParam = params.get("tier");
    if (tierParam !== null && currentPlan) {
      const tierIndex = Number(tierParam);
      if (Number.isInteger(tierIndex) && tierIndex >= 0 && tierIndex < currentPlan.tiers.length && tierIndex !== activeTier) {
        activeTier = tierIndex;
        renderTabs(currentPlan);
        renderTier(currentPlan);
      }
    }
    if (params.get("err") === "1") {
      $("habit-wake").querySelector(".t-h").value = "09";
      renderTimetable();
      await generate();
    }
    if (params.get("view") === "tasks") {
      $("days").hidden = true;
      $("legend").hidden = true;
      $("metrics").hidden = true;
    }
  }
}

init();
