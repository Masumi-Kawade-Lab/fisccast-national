"use strict";

(() => {
  const side = document.getElementById("side");
  const toggle = document.getElementById("side-toggle");
  const scrim = document.getElementById("side-scrim");
  const desktop = matchMedia("(min-width: 1024px)");
  const mobile = matchMedia("(max-width: 767px)");
  const tabs = [...document.querySelectorAll('.side-tabs [role="tab"]')];

  const app = () => (window.__fisccast?.ready ? window.__fisccast : null);
  // 丸めて0になる値に符号を付けない（「-0.0」と出さない）
  const roundTo = (value, digits) => (Number(Math.abs(value).toFixed(digits)) === 0 ? 0 : value);
  const plain = (value, digits = 1) => roundTo(value, digits).toFixed(digits);
  const signed = (value, digits = 1) => {
    const v = roundTo(value, digits);
    return (v > 0 ? "+" : v < 0 ? "−" : "±") + Math.abs(v).toFixed(digits);
  };

  const infoModal = document.getElementById("info-modal");
  const infoTitle = document.getElementById("info-modal-title");
  const infoBody = infoModal.querySelector(".info-modal-body");
  let infoTrigger = null;

  // nodes は元の説明要素の配列またはコレクション。元の要素には触れない。
  function openInfo({ title, nodes, trigger = document.activeElement }) {
    const copies = Array.from(nodes, (node) => {
      const copy = node.cloneNode(true);
      if (copy instanceof Element) {
        copy.removeAttribute("id");
        copy.removeAttribute("hidden");
      }
      copy.querySelectorAll?.("[id]").forEach((element) => element.removeAttribute("id"));
      return copy;
    });
    infoTitle.textContent = title;
    infoBody.replaceChildren(...copies);
    if (!infoModal.open) {
      infoTrigger = trigger;
      infoModal.showModal();
    }
    infoBody.scrollTop = 0;
  }

  infoModal.querySelector(".info-modal-close").addEventListener("click", () => infoModal.close());

  function isBackdrop(event) {
    if (event.target !== infoModal) return false;
    const { left, right, top, bottom } = infoModal.getBoundingClientRect();
    return event.clientX < left || event.clientX > right || event.clientY < top || event.clientY > bottom;
  }
  let pressedBackdrop = false;
  infoModal.addEventListener("pointerdown", (event) => {
    pressedBackdrop = isBackdrop(event);
  });
  infoModal.addEventListener("click", (event) => {
    if (pressedBackdrop && isBackdrop(event)) infoModal.close();
    pressedBackdrop = false;
  });
  infoModal.addEventListener("close", () => {
    if (infoModal.open) return;
    infoBody.replaceChildren();
    infoTitle.textContent = "";
    pressedBackdrop = false;
    const trigger = infoTrigger;
    infoTrigger = null;
    trigger?.focus({ preventScroll: true });
  });

  const otherHelp = document.getElementById("other-help");
  otherHelp.addEventListener("click", () => openInfo({
    title: document.getElementById("tab-dec").textContent,
    nodes: [document.getElementById("other-help-text")],
    trigger: otherHelp,
  }));

  // ---- 設定の項目：変えた前提の一覧、項目ごとに戻すボタン、−／＋ボタン ----
  // 値の読み書きは元の入力欄を通し、app.js が聞いている input／change を出す。計算には触れない。
  const settings = [];
  const POINT_RANGES = new Set(["real", "infl", "gap"]);
  const fire = (input, type) => input.dispatchEvent(new Event(type, { bubbles: true }));
  const shortOption = (text) => text.trim().replace(/（[^（）]*）$/, "");

  function settingItem(ctl, name, inPolicy) {
    const range = ctl.querySelector('input[type="range"]');
    const radios = [...ctl.querySelectorAll('input[type="radio"]')];
    const select = ctl.querySelector("select");
    const check = ctl.querySelector('input[type="checkbox"]');
    const base = { ctl, name, chip: !inPolicy, target: "政府の見通し" };
    if (inPolicy) base.target = "既定の値";
    if (range) {
      return { ...base, key: range.id, input: range,
        changed: () => Math.abs(Number(range.value) - Number(range.dataset.baseline)) > 1e-9,
        reset: () => { range.value = range.dataset.baseline; fire(range, "input"); },
        value: () => (POINT_RANGES.has(range.id)
          ? signed(Number(range.value)) + "ポイント"
          : document.getElementById(range.id + "-out")?.textContent || range.value),
        focusTarget: () => range };
    }
    if (radios.length) {
      const initial = radios.find((radio) => radio.defaultChecked) || radios[0];
      const checked = () => radios.find((radio) => radio.checked) || initial;
      return { ...base, key: initial.name, input: initial,
        changed: () => !initial.checked,
        reset: () => { initial.checked = true; fire(initial, "input"); fire(initial, "change"); },
        value: () => shortOption(checked().closest("label").textContent),
        focusTarget: checked };
    }
    if (select) {
      select.dataset.baseline = select.value;
      return { ...base, key: select.id, input: select,
        changed: () => select.value !== select.dataset.baseline,
        reset: () => { select.value = select.dataset.baseline; fire(select, "input"); fire(select, "change"); },
        value: () => select.selectedOptions[0]?.textContent.trim() ?? "",
        focusTarget: () => select };
    }
    if (check) {
      const initial = check.defaultChecked;
      return { ...base, key: check.id, input: check,
        changed: () => check.checked !== initial,
        reset: () => { check.checked = initial; fire(check, "input"); fire(check, "change"); },
        value: () => (check.checked ? ctl.dataset.on : ctl.dataset.off) || (check.checked ? "オン" : "オフ"),
        focusTarget: () => check };
    }
    return null;
  }

  function stepButton(range, direction, name) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "range-step";
    button.textContent = direction < 0 ? "−" : "+";
    const step = range.getAttribute("step") || "1";
    button.setAttribute("aria-label", `${name}を${step}${direction < 0 ? "下げる" : "上げる"}`);
    button.addEventListener("click", () => {
      if (button.getAttribute("aria-disabled") === "true") return;
      const size = Number(step) || 1;
      const digits = (step.split(".")[1] || "").length;
      const next = Math.min(Number(range.max), Math.max(Number(range.min), Number(range.value) + direction * size));
      range.value = next.toFixed(digits);
      fire(range, "input");
    });
    return button;
  }

  function prepareInputs(root) {
    root.querySelectorAll(".ctl").forEach((ctl) => {
      const label = ctl.querySelector(":scope > label:not(.check), :scope > .label");
      const value = ctl.querySelector(":scope > .val");
      const details = ctl.querySelectorAll(":scope > .desc, :scope > .gov");
      const range = ctl.querySelector('input[type="range"]');
      const inPolicy = Boolean(ctl.closest(".policy-card"));
      const name = ctl.dataset.short || label?.textContent.trim() || "";
      const head = document.createElement("div");
      head.className = "ctl-head";
      ctl.prepend(head);
      if (label) head.append(label);
      if (value) head.append(value);
      if (range) {
        const baseline = Number(range.id === "med" ? range.value : range.getAttribute("value"));
        range.dataset.baseline = String(baseline);
        if (!inPolicy) {
          range.style.setProperty("--gov-pos", 100 * (baseline - Number(range.min)) / (Number(range.max) - Number(range.min)) + "%");
        }
      }
      const item = settingItem(ctl, name, inPolicy);
      if (item) {
        const reset = document.createElement("button");
        reset.type = "button";
        reset.className = "ctl-reset";
        reset.textContent = "↺";
        reset.title = `${item.target}に戻す`;
        reset.setAttribute("aria-label", `${name}を${item.target}に戻す`);
        reset.hidden = true;
        head.append(reset);
        reset.addEventListener("click", () => {
          item.reset();
          item.focusTarget().focus();
        });
        item.resetButton = reset;
        settings.push(item);
      }
      if (details.length) {
        const panel = document.createElement("div");
        panel.className = "ctl-help";
        panel.id = "ctl-help-" + document.querySelectorAll(".ctl-help").length;
        panel.hidden = true;
        const button = document.createElement("button");
        button.type = "button";
        button.className = "help-btn";
        button.textContent = "ⓘ";
        button.setAttribute("aria-label", "説明を表示");
        button.setAttribute("aria-haspopup", "dialog");
        head.append(button);
        panel.append(...details);
        ctl.append(panel);
        button.addEventListener("click", () => openInfo({
          title: label.textContent.trim(),
          nodes: panel.children,
          trigger: button,
        }));
      }
      if (range) {
        const row = document.createElement("div");
        row.className = "range-row";
        range.before(row);
        const minus = stepButton(range, -1, name);
        const plus = stepButton(range, 1, name);
        row.append(minus, range, plus);
        if (item) item.steps = [minus, plus];
      }
    });
    root.querySelectorAll('input[type="checkbox"]').forEach((input) => input.setAttribute("role", "switch"));
    paintValues();
  }

  function refreshChanged() {
    for (const item of settings) {
      if (item.resetButton) item.resetButton.hidden = !item.changed();
      if (item.steps) {
        const range = item.input;
        const now = Number(range.value);
        item.steps[0].setAttribute("aria-disabled", String(now <= Number(range.min) + 1e-9));
        item.steps[1].setAttribute("aria-disabled", String(now >= Number(range.max) - 1e-9));
      }
    }
  }

  function paintValues() {
    document.querySelectorAll('input[type="range"][data-baseline]').forEach((range) => {
      const output = document.getElementById(range.id + "-out");
      if (output) output.dataset.changed = String(Math.abs(Number(range.value) - Number(range.dataset.baseline)) > 1e-9);
    });
    refreshChanged();
  }

  function preparePolicies() {
    const root = document.getElementById("policy-cards");
    prepareInputs(root);
    root.querySelectorAll(".policy-card").forEach((card) => {
      const desc = card.querySelectorAll(".policy-desc");
      const text = document.createElement("div");
      text.className = "policy-description";
      text.id = "policy-description-" + card.dataset.id;
      desc[0].before(text);
      text.append(...desc);
      const button = document.createElement("button");
      button.type = "button";
      button.className = "policy-more";
      button.textContent = "続きを読む";
      button.setAttribute("aria-haspopup", "dialog");
      text.after(button);
      const title = card.querySelector(".policy-head label").textContent.trim();
      button.addEventListener("click", () => openInfo({
        title,
        nodes: text.children,
        trigger: button,
      }));
      const on = card.querySelector(".policy-head input[type=checkbox]");
      settings.push({ ctl: card, key: on.id, input: on, chip: true, name: "政策", policyName: title,
        changed: () => on.checked,
        reset: () => { on.checked = false; fire(on, "input"); fire(on, "change"); },
        value: () => {
          const parts = [...card.querySelectorAll(".policy-controls .ctl")].map((ctl) => {
            const name = ctl.querySelector(".ctl-head > label")?.textContent.trim();
            const value = ctl.querySelector("output")?.textContent.trim();
            return name && value ? `${name} ${value}` : value;
          }).filter(Boolean);
          return parts.length ? `${title}（${parts.join("、")}）` : title;
        },
        focusTarget: () => on });
    });
  }

  // ---- 変えた前提の一覧 ----
  const changesBox = document.getElementById("changes");
  const changesList = changesBox.querySelector(".changes-list");
  let changesFocusIndex = 0;
  const chipItems = () => settings.filter((item) => item.chip && item.changed());
  const chipText = (item) => `${item.name}：${item.value()}`;

  function jumpTo(item) {
    const panel = item.ctl.closest('[role="tabpanel"]');
    const tab = tabs.find((candidate) => candidate.getAttribute("aria-controls") === panel?.id);
    if (side.hidden) setSide(true);
    if (tab) selectTab(tab);
    item.ctl.scrollIntoView({ block: "center" });
    item.focusTarget().focus({ preventScroll: true });
    item.ctl.classList.remove("is-flash");
    void item.ctl.offsetWidth;
    item.ctl.classList.add("is-flash");
    item.ctl.addEventListener("animationend", () => item.ctl.classList.remove("is-flash"), { once: true });
  }

  function renderChanges() {
    if (!app()) return;
    const active = document.activeElement;
    const focused = changesList.contains(active)
      ? { key: active.closest("li").dataset.key, part: active.dataset.part } : null;
    const items = chipItems();
    changesList.replaceChildren(...items.map((item, index) => {
      const li = document.createElement("li");
      li.className = "chip";
      li.dataset.key = item.key;
      const main = document.createElement("button");
      main.type = "button";
      main.className = "chip-main";
      main.dataset.part = "main";
      main.textContent = chipText(item);
      main.title = "この設定を開く";
      main.addEventListener("click", () => jumpTo(item));
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "chip-x";
      remove.dataset.part = "x";
      remove.textContent = "×";
      const what = item.policyName ? `政策「${item.policyName}」をオフにする` : `${item.name}を${item.target}に戻す`;
      remove.setAttribute("aria-label", what);
      remove.addEventListener("click", () => {
        changesFocusIndex = index;
        item.reset();
      });
      li.append(main, remove);
      return li;
    }));
    changesBox.hidden = false;
    changesBox.classList.toggle("is-empty", !items.length);
    if (focused) {
      const same = changesList.querySelector(`li[data-key="${CSS.escape(focused.key)}"] [data-part="${focused.part}"]`);
      const chips = changesList.children;
      const near = chips[Math.min(changesFocusIndex, chips.length - 1)]?.querySelector('[data-part="x"]');
      (same || near || changesBox).focus({ preventScroll: true });
    }
  }

  // ---- 結果を固定して比べる ----
  const pinCtl = document.getElementById("pin-ctl");
  const pinSet = document.getElementById("pin-set");
  const pinClear = document.getElementById("pin-clear");
  const pinNote = document.getElementById("pin-note");
  const legendPin = document.getElementById("legend-pin");
  let pinned = null;

  function describeChanges() {
    const items = chipItems();
    return items.length ? items.map(chipText).join("、") : "政府の見通しのまま";
  }

  function paintPin() {
    pinClear.hidden = !pinned;
    pinSet.textContent = pinned ? "いまの結果で固定し直す" : "この結果を固定して比べる";
    pinNote.hidden = !pinned;
    pinNote.textContent = pinned ? `固定した結果（オレンジの線）の前提：${pinned.text}` : "";
    legendPin.hidden = !pinned;
  }

  const roleSet = (chart, role) => chart.data.datasets.find((dataset) => dataset.role === role);
  const pinSetOf = (chart) => roleSet(chart, "pin");

  function drawPin() {
    const current = app();
    if (!current) return;
    const { state, SECTORS } = current;
    for (const name of ["debt", "pb"]) {
      const chart = state.charts[name];
      if (!pinSetOf(chart)) {
        chart.data.datasets.push({ label: "固定した結果", role: "pin", data: [], borderColor: color("--c-pin"), borderWidth: 2,
          pointRadius: 0, spanGaps: false, fill: false, hidden: true });
      }
      const dataset = pinSetOf(chart);
      if (!pinned && dataset.hidden && !dataset.data.length) continue;
      if (pinned) {
        const key = SECTORS[state.sector][name];
        dataset.data = chart.data.labels.map((label) => {
          const k = pinned.result.years.indexOf(Number(label));
          return k < 0 ? null : pinned.result.series[key][k];
        });
      } else {
        dataset.data = [];
      }
      dataset.hidden = !pinned;
      chart.update();
    }
  }

  pinSet.addEventListener("click", () => {
    const current = app();
    if (!current) return;
    pinned = { result: current.state.last, text: describeChanges() };
    paintPin();
    drawPin();
    renderKpis();
  });
  pinClear.addEventListener("click", () => {
    pinned = null;
    paintPin();
    drawPin();
    renderKpis();
    pinSet.focus();
  });

  function renderKpis() {
    const current = app();
    if (!current?.state?.last) return;
    const { state, SECTORS } = current;
    const sector = SECTORS[state.sector];
    const end = state.scenarios[document.getElementById("case").value].shisan_end;
    const index = state.last.years.indexOf(end);
    const kpis = document.getElementById("kpis");
    // 前提を変えていないときの差は、利用者の前提ではなく計算方法の違いから出るので、そのことを添える。
    const deltaNote = chipItems().length ? "" : "（計算方法の違いによる差）";
    for (const [name, title] of [["debt", "借金の比率"], ["pb", "基礎的財政収支"]]) {
      const card = kpis.querySelector('[data-kpi="' + name + '"]');
      const value = state.last.series[sector[name]][index];
      const chart = state.charts[name];
      const government = chart.data.datasets[0].data[chart.data.labels.indexOf(String(end))];
      card.querySelector(".kpi-label").textContent = end + "年度の" + title;
      card.querySelector(".kpi-value").textContent = Number.isFinite(value) ? plain(value) + "%" : "—";
      card.querySelector(".kpi-delta").textContent = "政府の見通しとの差 " + (Number.isFinite(government) && Number.isFinite(value) ? signed(value - government) + "ポイント" + deltaNote : "—");
      const compareLine = card.querySelector(".kpi-compare");
      compareLine.hidden = !state.compare;
      if (state.compare) {
        const other = state.compare.result.series[sector[name]][state.compare.result.years.indexOf(end)];
        compareLine.textContent = `土台が${state.compare.label}なら ` + (Number.isFinite(other) ? plain(other) + "%" : "—");
      }
      const pinLine = card.querySelector(".kpi-pin");
      pinLine.hidden = !pinned;
      if (pinned) {
        const pinnedValue = pinned.result.series[sector[name]][pinned.result.years.indexOf(end)];
        pinLine.textContent = "固定した結果との差 " + (Number.isFinite(pinnedValue) && Number.isFinite(value) ? signed(value - pinnedValue) + "ポイント" : "—");
      }
    }
    const policy = kpis.querySelector('[data-kpi="policy"]');
    policy.hidden = state.last === state.lastBase;
    if (!policy.hidden) {
      policy.querySelector(".kpi-label").textContent = "政策による借金の比率の変化";
      const delta = state.last.series[sector.debt][index] - state.lastBase.series[sector.debt][index];
      policy.querySelector(".kpi-value").textContent = signed(delta) + "ポイント";
    }
    kpis.classList.add("ready");
  }

  const status = document.getElementById("status");
  const kpis = document.getElementById("kpis");
  function updateKpiVisibility() {
    kpis.hidden = status.classList.contains("error");
  }
  new MutationObserver(updateKpiVisibility).observe(status, {
    attributes: true, attributeFilter: ["class"],
  });
  updateKpiVisibility();

  // ---- 初回の読み込みの段階 ----
  const loadingBox = document.getElementById("loading");
  const loadingTime = document.getElementById("loading-time");
  const loadingStarted = performance.now();
  const paintLoadingTime = () => {
    loadingTime.textContent = `経過 ${Math.floor((performance.now() - loadingStarted) / 1000)}秒`;
  };
  paintLoadingTime();
  const loadingTimer = setInterval(paintLoadingTime, 1000);
  // app.js が読み込みの終わりを知らせない版でも、状態の文が空になるか失敗の印が付いたら閉じる。
  const loadingWatch = new MutationObserver(() => {
    if (status.textContent.trim() === "" || status.classList.contains("error")) loading("done");
  });
  loadingWatch.observe(status, { childList: true, characterData: true, subtree: true, attributes: true, attributeFilter: ["class"] });
  // ui.js の後に置いた app.js が読めなかったときも、失敗を示して表示を閉じる
  // （Chart.js と Pyodide は ui.js より前にあり、使えないときは app.js の初期化が失敗を示す）。
  function catchAppLoadError(event) {
    const script = event.target;
    if (!(script instanceof HTMLScriptElement) || window.__fisccast?.ready) return;
    if (!/(^|\/)app\.js(\?|$)/.test(script.getAttribute("src") || "")) return;
    status.textContent = "読み込みに失敗しました：app.js を読めませんでした";
    status.classList.add("error");
  }
  window.addEventListener("error", catchAppLoadError, true);

  function loading(step) {
    if (step === "done" || step === "error") {
      clearInterval(loadingTimer);
      loadingBox.hidden = true;
      document.body.classList.remove("is-loading");
      loadingWatch.disconnect();
      window.removeEventListener("error", catchAppLoadError, true);
      return;
    }
    loadingBox.querySelectorAll("li[data-step]").forEach((li) => {
      const n = Number(li.dataset.step);
      li.classList.toggle("is-done", n < step);
      li.classList.toggle("is-current", n === step);
    });
  }

  // ---- 数値の表とグラフの年度を結ぶ ----
  const table = document.getElementById("table");
  let markedYear = null;
  let shownYear = null;

  function markYear(year) {
    const value = year === null || year === undefined ? null : String(year);
    if (value === markedYear) return;
    markedYear = value;
    table.querySelectorAll("tr.is-hover").forEach((row) => row.classList.remove("is-hover"));
    if (value !== null) table.querySelector(`tbody tr[data-year="${CSS.escape(value)}"]`)?.classList.add("is-hover");
  }

  let shownChart = null;

  function clearShown() {
    if (!shownChart) return;
    shownChart.setActiveElements([]);
    shownChart.tooltip.setActiveElements([], { x: 0, y: 0 });
    shownChart.update("none");
    shownChart = null;
  }

  // force：表やグラフを作り直した後に、同じ年度を付け直すとき
  function showYear(year, force = false) {
    const current = app();
    if (!current) return;
    const chart = current.state.charts[current.state.activeTab];
    if (!force && year === shownYear && (year === null || chart === shownChart)) return;
    if (shownChart && shownChart !== chart) clearShown();
    shownYear = year;
    if (force) markedYear = null;
    markYear(year);
    shownChart = year === null ? null : chart;
    const index = year === null ? -1 : chart.data.labels.indexOf(String(year));
    const active = index < 0 ? [] : chart.data.datasets
      .map((dataset, datasetIndex) => ({ datasetIndex, index }))
      .filter(({ datasetIndex }) => chart.isDatasetVisible(datasetIndex)
        && Number.isFinite(chart.data.datasets[datasetIndex].data[index]));
    chart.setActiveElements(active);
    const anchor = active.length ? chart.getDatasetMeta(active[0].datasetIndex).data[index] : null;
    chart.tooltip.setActiveElements(active, anchor ? { x: anchor.x, y: anchor.y } : { x: 0, y: 0 });
    chart.update("none");
  }

  let hoverReady = false;
  function connectTable() {
    const current = app();
    if (!current || hoverReady) return;
    hoverReady = true;
    for (const chart of Object.values(current.state.charts)) {
      chart.options.onHover = (event, elements) => {
        markYear(elements.length ? chart.data.labels[elements[0].index] : null);
      };
      chart.canvas.addEventListener("mouseleave", () => markYear(null));
      chart.update("none");
    }
    table.addEventListener("mouseover", (event) => {
      const row = event.target.closest("tbody tr[data-year]");
      showYear(row ? row.dataset.year : null);
    });
    table.addEventListener("mouseleave", () => showYear(null));
    // グラフのタブを替えたら、指している年度を新しいグラフに移す。
    const chartTabs = document.querySelector(".chart-toolbar .tabs");
    const follow = () => requestAnimationFrame(() => { if (shownYear !== null) showYear(shownYear); });
    chartTabs.addEventListener("click", follow);
    chartTabs.addEventListener("keydown", follow);
  }

  // ---- 政策ごとの寄与の表：CSS で並べ替えても、読み上げでは表として扱われるようにする ----
  function keepTableRoles(table) {
    if (!table || table.hasAttribute("role")) return;
    table.setAttribute("role", "table");
    table.querySelectorAll("thead, tbody").forEach((group) => group.setAttribute("role", "rowgroup"));
    table.querySelectorAll("tr").forEach((row) => {
      row.setAttribute("role", "row");
      [...row.children].forEach((cell, i) => {
        const inHead = cell.closest("thead");
        cell.setAttribute("role", inHead ? "columnheader" : i === 0 ? "rowheader" : "cell");
      });
    });
    // 見出しの末尾の単位（…）は、途中で折り返さないように次の行へまとめて出す。
    table.querySelectorAll("thead th").forEach((cell) => {
      const match = cell.textContent.match(/^(.+?)(（[^（）]+）)$/);
      if (!match) return;
      const unit = document.createElement("span");
      unit.className = "unit";
      unit.textContent = match[2];
      cell.replaceChildren(match[1], unit);
    });
  }

  // ---- 計算のたびに呼ぶ ----
  function afterUpdate() {
    renderKpis();
    if (!app()) return;
    refreshChanged();
    renderChanges();
    keepTableRoles(document.querySelector("#policy-contrib table"));
    drawPin();
    connectTable();
    pinCtl.hidden = false;
    // 表は作り直されるので、指している年度があれば付け直す（表から指した年度を先に、なければグラフから指した年度）。
    // グラフから離れたときは mouseleave で markedYear が空になっているので、ここでは何も付けない。
    const chartYear = markedYear;
    markedYear = null;
    if (shownYear !== null) showYear(shownYear, true);
    else markYear(chartYear);
  }

  const color = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();

  function lineFill({ chart }) {
    if (!chart.chartArea) return color("--chart-fill-top");
    const gradient = chart.ctx.createLinearGradient(0, chart.chartArea.top, 0, chart.chartArea.bottom);
    gradient.addColorStop(0, color("--chart-fill-top"));
    gradient.addColorStop(1, color("--chart-fill-bottom"));
    return gradient;
  }

  function refreshChartTheme() {
    const charts = window.__fisccast?.state?.charts;
    if (!charts) return;
    for (const [name, chart] of Object.entries(charts)) {
      const options = chart.options;
      for (const axis of [options.scales.x, options.scales.y]) {
        axis.ticks.color = color("--text-2");
        axis.grid.color = color("--line");
        axis.border.color = color("--line");
        if (axis.title) axis.title.color = color("--text-2");
      }
      Object.assign(options.plugins.tooltip, {
        backgroundColor: color("--surface"), borderColor: color("--line"),
        titleColor: color("--text"), bodyColor: color("--text"),
      });
      if (name === "dec") {
        options.plugins.legend.labels.color = color("--text-2");
        ["--c1", "--c-policy", "--c2", "--c3"].forEach((variable, i) => {
          chart.data.datasets[i].backgroundColor = color(variable);
          chart.data.datasets[i].borderColor = color("--surface");
        });
      } else {
        chart.data.datasets[0].borderColor = color("--gov");
        chart.data.datasets[1].borderColor = color("--gov");
        chart.data.datasets[2].borderColor = color("--accent");
        if (pinSetOf(chart)) pinSetOf(chart).borderColor = color("--c-pin");
        if (roleSet(chart, "compare")) roleSet(chart, "compare").borderColor = color("--c-compare");
      }
      chart.update();
    }
  }

  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", refreshChartTheme);
  new MutationObserver(refreshChartTheme).observe(document.documentElement, {
    attributes: true, attributeFilter: ["data-theme"],
  });

  // ---- 画面の色（自動／ライト／ダーク） ----
  const THEME_KEY = "fisccast-theme";
  const THEMES = { auto: ["◐", "自動"], light: ["☀\uFE0E", "ライト"], dark: ["☾", "ダーク"] };
  const themeButton = document.getElementById("theme-toggle");
  const currentTheme = () => document.documentElement.dataset.theme || "auto";

  function paintTheme() {
    const [icon, text] = THEMES[currentTheme()];
    themeButton.querySelector(".theme-icon").textContent = icon;
    themeButton.querySelector(".theme-text").textContent = text;
    themeButton.setAttribute("aria-label", `画面の色：${text}（押すと切り替わります）`);
  }

  themeButton.addEventListener("click", () => {
    const order = Object.keys(THEMES);
    const next = order[(order.indexOf(currentTheme()) + 1) % order.length];
    if (next === "auto") delete document.documentElement.dataset.theme;
    else document.documentElement.dataset.theme = next;
    try {
      if (next === "auto") localStorage.removeItem(THEME_KEY);
      else localStorage.setItem(THEME_KEY, next);
    } catch (error) {
      // 保存できない環境では、このページを開いている間だけ切り替える。
    }
    paintTheme();
  });
  paintTheme();

  document.addEventListener("input", paintValues);
  document.getElementById("reset").addEventListener("click", () => requestAnimationFrame(paintValues));

  function selectTab(selected) {
    for (const tab of tabs) {
      const active = tab === selected;
      tab.setAttribute("aria-selected", String(active));
      tab.tabIndex = active ? 0 : -1;
      document.getElementById(tab.getAttribute("aria-controls")).hidden = !active;
    }
    document.querySelector(".side-content").scrollTop = 0;
  }

  for (const tab of tabs) {
    tab.addEventListener("click", () => selectTab(tab));
    tab.addEventListener("keydown", (event) => {
      const i = tabs.indexOf(tab);
      let next;
      if (event.key === "ArrowRight" || event.key === "ArrowDown") next = tabs[(i + 1) % tabs.length];
      if (event.key === "ArrowLeft" || event.key === "ArrowUp") next = tabs[(i + tabs.length - 1) % tabs.length];
      if (event.key === "Home") next = tabs[0];
      if (event.key === "End") next = tabs[tabs.length - 1];
      if (next) {
        event.preventDefault();
        selectTab(next);
        next.focus();
      }
    });
  }

  const main = document.querySelector(".layout");
  const header = document.querySelector(".site-header");
  const sideClose = document.getElementById("side-screen-close");
  const sideReturn = document.getElementById("side-screen-return");
  const sideContent = side.querySelector(".side-content");
  const sideActions = side.querySelector(".side-actions");
  let savedMainScrollTop = null;

  function setSide(open) {
    const mobileOpen = mobile.matches && open;
    const wasMobileOpen = savedMainScrollTop !== null;
    const focusWasInSide = side.contains(document.activeElement);
    if (mobileOpen && !wasMobileOpen) savedMainScrollTop = main.scrollTop;

    if (mobile.matches && sideActions.parentElement !== sideContent) {
      sideContent.append(sideActions);
    } else if (!mobile.matches && sideActions.parentElement !== side) {
      side.insertBefore(sideActions, sideReturn.parentElement);
    }

    side.hidden = !open;
    scrim.hidden = !open || desktop.matches || mobile.matches;
    document.body.classList.toggle("side-closed", !open);
    document.body.classList.toggle("mobile-settings-open", mobileOpen);
    header.inert = mobileOpen;
    main.inert = mobileOpen;
    side.inert = mobile.matches && !open;
    if (mobileOpen) {
      side.setAttribute("role", "dialog");
      side.setAttribute("aria-modal", "true");
      side.setAttribute("aria-labelledby", "side-screen-title");
    } else {
      side.removeAttribute("role");
      side.removeAttribute("aria-modal");
      side.removeAttribute("aria-labelledby");
    }
    toggle.setAttribute("aria-expanded", String(open));
    sideClose.setAttribute("aria-expanded", String(mobileOpen));
    sideReturn.setAttribute("aria-expanded", String(mobileOpen));
    toggle.textContent = desktop.matches
      ? (open ? "操作欄を閉じる" : "操作欄を開く")
      : (open ? "閉じる" : "前提を変える");

    if (wasMobileOpen && !mobileOpen) {
      main.scrollTop = mobile.matches ? 0 : savedMainScrollTop;
      savedMainScrollTop = null;
    }
    if (!mobileOpen && (wasMobileOpen || (mobile.matches && focusWasInSide)) && !infoModal.open) {
      toggle.focus({ preventScroll: true });
    }
    if ((wasMobileOpen || mobile.matches) && !open && infoModal.open && side.contains(infoTrigger)) {
      infoTrigger = toggle;
    }
    requestAnimationFrame(() => {
      const charts = window.__fisccast?.state?.charts;
      if (charts) Object.values(charts).forEach((chart) => chart.resize());
    });
  }

  toggle.addEventListener("click", () => {
    setSide(side.hidden);
    if (!side.hidden) side.querySelector('[role="tab"][aria-selected="true"]').focus({ preventScroll: mobile.matches });
  });
  sideClose.addEventListener("click", () => setSide(false));
  sideReturn.addEventListener("click", () => setSide(false));
  scrim.addEventListener("click", () => { setSide(false); toggle.focus(); });
  desktop.addEventListener("change", () => setSide(desktop.matches));
  mobile.addEventListener("change", () => setSide(desktop.matches));
  setSide(desktop.matches);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Tab" && mobile.matches && !side.hidden && !infoModal.open) {
      if (event.shiftKey && document.activeElement === sideClose) {
        event.preventDefault();
        sideReturn.focus();
      } else if (!event.shiftKey && document.activeElement === sideReturn) {
        event.preventDefault();
        sideClose.focus();
      }
    }
    if (event.key === "Escape" && !event.repeat && !infoModal.open && !side.hidden && !desktop.matches) {
      setSide(false);
      if (!mobile.matches) toggle.focus();
    }
  });
  window.__fisccastUI = { prepareInputs, preparePolicies, paintValues, renderKpis, afterUpdate, loading, lineFill, openInfo };
})();
