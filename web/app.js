/* 財政の見通しを試す（試作）
 * 計算は engine/python/engine.py を Pyodide でそのまま動かす。データは build/ の JSON を読む。
 * 年の数字はここに書かず、build/build_info.json と scenario・policies から読む。
 */
"use strict";

const T0 = performance.now();
const BUILD = "../build/";
const ENGINE_PATH = "../engine/python/engine.py";
const SERIES_KEYS = ["pb_gdp_pct", "debt_gdp_pct", "effective_rate", "nominal_growth", "new_issue_rate",
  "rate_floor_binding", "debt_change_pb", "debt_change_rate_growth", "debt_change_other", "debt_change_policy",
  "additional_spending", "policy_pb_delta", "policy_revenue_delta", "policy_spend_delta", "pb", "debt", "nominal_gdp",
  "pb_national_gdp_pct", "pb_local_gdp_pct", "debt_national_gdp_pct", "debt_local_gdp_pct",
  "debt_change_national_pb", "debt_change_national_rate_growth", "debt_change_national_other",
  "debt_change_local_pb", "debt_change_local_rate_growth", "debt_change_local_other",
  "pb_national", "pb_local", "debt_national", "debt_local", "kofuzei", "kofu_pool", "kofu_fill",
  "local_shortfall", "local_extra_bonds", "local_extra_bonds_cumulative"];
const OTHER_LABEL = "地方の黒字の積み立てなど";
// 表示する範囲（国・地方の合計／国／地方）ごとの系列と言葉
const SECTORS = {
  total: { name: "国・地方", pb: "pb_gdp_pct", debt: "debt_gdp_pct", dpb: "debt_change_pb", dpol: "debt_change_policy",
    drg: "debt_change_rate_growth", doth: "debt_change_other", other: OTHER_LABEL,
    subDebt: "国と地方の借金が、1年間の経済の大きさ（名目GDP）の何%か。",
    subPb: "税金などの収入で、借金の利払い以外の支出をどれだけまかなえているか（基礎的財政収支、対GDP比）。プラスは黒字。" },
  national: { name: "国", pb: "pb_national_gdp_pct", debt: "debt_national_gdp_pct", dpb: "debt_change_national_pb", dpol: null,
    drg: "debt_change_national_rate_growth", doth: "debt_change_national_other", other: "つなぎ項目・調整項目など",
    subDebt: "国の借金（普通国債など）が、名目GDPの何%か。",
    subPb: "国の基礎的財政収支（対GDP比）。地方への交付税・補助金を払った後の国の収支です。" },
  local: { name: "地方", pb: "pb_local_gdp_pct", debt: "debt_local_gdp_pct", dpb: "debt_change_local_pb", dpol: null,
    drg: "debt_change_local_rate_growth", doth: "debt_change_local_other", other: "地方の黒字の基金への積み立てなど",
    subDebt: "地方の借金（地方債と交付税特会の借入金のうち地方の負担分）が、名目GDPの何%か。",
    subPb: "地方の基礎的財政収支（対GDP比）。国からの交付税・補助金を受け取った後の地方の収支です。" },
};
const MODE_TEXT = {
  a: "国が受け止める：地方の財源が減るとき（減税など）は国が地方交付税を増やして補い、増えるとき（増税など）は国が地方交付税を減らして受け取ります。地方の収支は政府の見通しのままです。",
  a1: "国と地方で半分ずつ：増減の半分を国が地方交付税で受け止め、残りの半分は地方が受け止めます。減るときは地方の借金（臨時財政対策債）が増え、増えるときは地方の借金が減ります。",
  b: "地方が受け止める：地方交付税は法律で決まった割合（国税の一定割合）のままで、増減はすべて地方が受け止めます。減るときは地方の借金が増え、増えるときは地方の借金が減ります（借金を返し終えた分は基金に積み立てます）。",
};
const TAB_IDS = ["debt", "pb", "dec"];
// 「試してみる例」。値は作成者が置いた仮定で、予測ではない。set にない前提は政府の見通しに戻す（土台は起動時のケース）。
// real・gap はポイント。gap は金利と経済の伸びの差で、成長を下げると金利も同じだけ下がるため、
// 「金利が下がらない」とするには、成長を下げた分だけ gap を上げる。
const EXAMPLES = [
  { id: "low-growth", label: "成長が低い", set: { real: -0.5, gap: 0.5 },
    note: "経済の伸びを年0.5ポイント低くし、金利は下がらないと置いた例です。" },
  { id: "high-rate", label: "金利が高い", set: { gap: 1 },
    note: "経済の伸びはそのままで、新しく借りる借金の金利を年1ポイント高くした例です。" },
  { id: "high-care", label: "医療・介護の費用が伸びる", set: { ss: "high" },
    note: "1人あたりの医療・介護の費用の伸びを「高め」（年1ポイント上乗せ）にした例です。" },
  { id: "severe", label: "厳しいケース", set: { real: -0.5, gap: 1, ss: "high" },
    note: "経済の伸びが年0.5ポイント低く、それでも金利は年0.5ポイント高く、医療・介護の費用の伸びも「高め」と置いた例です。" },
];

const GLUE = `
import json, math, sys
if "." not in sys.path:
    sys.path.insert(0, ".")
import engine
P = json.loads(P_TXT); B = json.loads(B_TXT); D = json.loads(D_TXT)
SC = {k: json.loads(v) for k, v in json.loads(SC_TXT).items()}
KEYS = json.loads(KEYS_TXT)
CAT = json.loads(CAT_TXT)

def _clean(x):
    if isinstance(x, float) and (math.isnan(x) or math.isinf(x)):
        return None
    return x

def run(case, opt_json):
    opt = json.loads(opt_json)
    if opt.get("policies"):
        opt["policy_catalog"] = CAT
    r = engine.project(P, B, D, SC[case], opt)
    s = r["series"]
    out = {"years": r["years"], "period": r["period"], "series": {k: [_clean(v) for v in s[k]] for k in KEYS}}
    if "policy_effects" in s:
        out["policy_effects"] = {pid: {kk: [_clean(x) for x in vv] for kk, vv in pe.items()}
                                 for pid, pe in s["policy_effects"].items()}
    return json.dumps(out, ensure_ascii=False)
`;

const state = { py: null, info: null, scenarios: {}, targets: {}, params: null, catalog: null, charts: {}, defaults: {},
  busy: false, pending: false, lastCalcMs: null, loadMs: null, showExt: false, activeTab: "debt", sector: "total",
  last: null, lastBase: null, compare: null, showCompare: true };

const $ = (id) => document.getElementById(id);
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
// 丸めて0になる値に符号を付けない（「-0.0」と出さない）
const roundTo = (x, d) => (Number(Math.abs(x).toFixed(d)) === 0 ? 0 : x);
const fmt = (x, d = 1) => (x === null || x === undefined || Number.isNaN(x)) ? "—" : roundTo(x, d).toFixed(d);
const sign = (x, d = 1) => { const v = roundTo(x, d); return (v > 0 ? "+" : v < 0 ? "−" : "±") + Math.abs(v).toFixed(d); };

async function fetchText(path) {
  const r = await fetch(path, { cache: "no-cache" });
  if (!r.ok) throw new Error(`${path} を読めませんでした（${r.status}）`);
  return r.text();
}

async function init() {
  try {
    window.__fisccastUI?.loading?.(1);
    const info = JSON.parse(await fetchText(BUILD + "build_info.json"));
    state.info = info;
    const v = info.config.shisan_vintage;
    const files = { P: "params.json", B: "base_year.json", D: "demography.json" };
    const texts = {};
    await Promise.all(Object.entries(files).map(async ([k, f]) => { texts[k] = await fetchText(BUILD + f); }));
    const polPath = info.policies_path || "policies/policies.json";
    const catTxt = await fetchText(BUILD + polPath);
    state.catalog = JSON.parse(catTxt);
    const scTexts = {};
    await Promise.all(info.cases.map(async (c) => {
      scTexts[c.key] = await fetchText(`${BUILD}scenarios/${v}_${c.key}.json`);
      state.scenarios[c.key] = JSON.parse(scTexts[c.key]);
      state.targets[c.key] = JSON.parse(await fetchText(`${BUILD}targets/${v}_${c.key}.json`));
    }));
    state.params = JSON.parse(texts.P);
    const engineSrc = await fetchText(ENGINE_PATH);
    const policySrc = await fetchText("../engine/python/policy.py");

    $("status").textContent = "計算の仕組みを読み込んでいます…";
    window.__fisccastUI?.loading?.(2);
    const py = await loadPyodide();
    py.FS.writeFile("engine.py", engineSrc);
    py.FS.writeFile("policy.py", policySrc);
    py.globals.set("P_TXT", texts.P);
    py.globals.set("B_TXT", texts.B);
    py.globals.set("D_TXT", texts.D);
    py.globals.set("SC_TXT", JSON.stringify(scTexts));
    py.globals.set("KEYS_TXT", JSON.stringify(SERIES_KEYS));
    py.globals.set("CAT_TXT", catTxt);
    py.runPython(GLUE);
    state.py = py;
    window.__fisccastUI?.loading?.(3);
    // 「最初の計算」の段階を一度描かせる（裏のタブでも止まらないように、時間でも進める）
    await new Promise((resolve) => { requestAnimationFrame(() => setTimeout(resolve, 0)); setTimeout(resolve, 100); });

    setupControls();
    if (window.__fisccastUI) window.__fisccastUI.prepareInputs(document);
    setupPolicies();
    if (window.__fisccastUI) window.__fisccastUI.preparePolicies();
    setupTabs();
    for (const c of info.cases) state.defaults[c.key] = runEngine(c.key, {});
    createCharts();
    update();
    state.loadMs = performance.now() - T0;
    $("status").textContent = "";
    renderTiming();
    window.__fisccast = { ready: true, state, runEngine, SECTORS };
    afterUpdateUI();
    finishLoadingUI("done");
  } catch (e) {
    console.error(e);
    $("status").textContent = "読み込みに失敗しました：" + e.message;
    $("status").classList.add("error");
    window.__fisccast = { ready: false, error: String(e) };
    finishLoadingUI("error");
  }
}

function runEngine(caseKey, opt) {
  const t = performance.now();
  const runFn = state.py.globals.get("run");
  const txt = runFn(caseKey, JSON.stringify(opt));
  runFn.destroy();
  const r = JSON.parse(txt);
  r.ms = performance.now() - t;
  return r;
}

const caseLabel = (key) => state.info.cases.find((c) => c.key === key).label;
const startCase = () => state.info.web_start_case || state.info.default_case;
// 並べて見せるケース：起動時のケースが土台のときは比べる相手、ほかが土台のときは起動時のケース
function compareCaseOf(caseKey) {
  return caseKey === startCase() ? state.info.web_compare_case || null : startCase();
}

function avg(arr) { return arr.reduce((a, b) => a + b, 0) / arr.length; }

function govStats(caseKey) {
  const sc = state.scenarios[caseKey];
  const from = state.info.user_shift_start, to = sc.shisan_end;
  const idx = sc.years.map((y, i) => [y, i]).filter(([y]) => y >= from && y <= to).map(([, i]) => i);
  const s = sc.series;
  return {
    from, to,
    real: 100 * avg(idx.map((i) => s.real_growth[i])),
    defl: 100 * avg(idx.map((i) => s.deflator_growth[i])),
    gap: 100 * avg(idx.map((i) => s.new_issue_rate[i] - s.nominal_growth[i])),
  };
}

function readOptions() {
  const o = {};
  const real = parseFloat($("real").value), infl = parseFloat($("infl").value), gap = parseFloat($("gap").value);
  const vat = parseFloat($("vat").value), med = parseFloat($("med").value);
  if (real !== 0) o.real_growth_shift = real / 100;
  if (infl !== 0) o.inflation_shift = infl / 100;
  if (gap !== 0) o.rate_growth_gap_shift = gap / 100;
  if (vat !== 10) o.consumption_tax_rate = vat;
  const medDefault = 100 * state.params["ss.medical_extra_growth"].value;
  if (Math.abs(med - medDefault) > 1e-9) o.medical_extra_growth = med / 100;
  if (!$("add").checked) o.include_additional_spending = false;
  const ss = document.querySelector('input[name="ss"]:checked').value;
  if (ss !== "default") o.ss_growth_mode = ss;
  const gm = document.querySelector('input[name="gm"]:checked').value;
  if (gm !== "a") o.guarantee_mode = gm;
  const policies = readPolicies();
  if (policies.length) o.policies = policies;
  return o;
}

function readPolicies() {
  if (!state.catalog) return [];
  const out = [];
  for (const p of state.catalog.policies) {
    const on = document.getElementById(`pol-on-${p.id}`);
    if (!on || !on.checked) continue;
    const sel = { id: p.id };
    for (const c of p.controls) {
      const el = document.getElementById(`pol-${p.id}-${c.key}`);
      sel[c.key] = c.unit === "%" || c.step < 1 ? parseFloat(el.value) : parseInt(el.value, 10);
    }
    out.push(sel);
  }
  return out;
}

function renderControlTexts() {
  const caseKey = $("case").value;
  const g = govStats(caseKey);
  const period = `${g.from}〜${g.to}年度の平均`;
  const real = parseFloat($("real").value), infl = parseFloat($("infl").value), gap = parseFloat($("gap").value);
  $("real-out").textContent = `政府の見通し ${sign(real)}ポイント（年 ${fmt(g.real + real)}%）`;
  $("real-gov").textContent = `政府の見通し：実質成長率 年 ${fmt(g.real)}%（${period}）`;
  $("infl-out").textContent = `政府の見通し ${sign(infl)}ポイント（年 ${fmt(g.defl + infl)}%）`;
  $("infl-gov").textContent = `政府の見通し：GDPデフレーター上昇率 年 ${fmt(g.defl)}%（${period}）`;
  $("gap-out").textContent = `政府の見通し ${sign(gap)}ポイント（${sign(g.gap + gap)}ポイント）`;
  $("gap-gov").textContent = `政府の見通し：金利が経済の伸びを ${sign(g.gap)}ポイント上回る（${period}）`;
  $("vat-out").textContent = `${fmt(parseFloat($("vat").value), 1)}%`;
  $("med-out").textContent = `年 ${fmt(parseFloat($("med").value), 1)}%`;
  const label = state.info.cases.find((c) => c.key === caseKey).label;
  $("case-now").textContent = `土台：${label}（政府試算 ${state.info.config.shisan_vintage} 版）`;
  $("case-gov").textContent = `最初の設定：${caseLabel(startCase())}`;
  $("gm-help").textContent = MODE_TEXT[document.querySelector('input[name="gm"]:checked').value];
}

function setupControls() {
  const info = state.info;
  const sel = $("case");
  for (const c of info.cases) {
    const o = document.createElement("option");
    o.value = c.key; o.textContent = c.label;
    sel.appendChild(o);
  }
  sel.value = startCase();
  $("vat-desc").textContent = `${info.user_shift_start}年度以降の消費税の税率（いまは10%）`;
  $("add-desc").textContent = `政府の見通しが${info.additional_spending_start}年度以降に毎年置いている、物価を除いて10兆円の追加の支出を含めるか。`
    + `含めない場合は${info.additional_spending_start}年度から外します（政府試算に接続している期間で効く例外のひとつです。もうひとつは下の「政策」です）`;
  $("med").value = 100 * state.params["ss.medical_extra_growth"].value;
  $("show-ext-label").textContent = `${info.config.horizon}年度まで見る`;
  $("show-ext").checked = false;
  state.showExt = false;
  for (const id of ["real", "infl", "gap", "vat", "med"]) $(id).addEventListener("input", schedule);
  for (const id of ["case", "add"]) $(id).addEventListener("change", schedule);
  document.querySelectorAll('input[name="ss"]').forEach((el) => el.addEventListener("change", schedule));
  document.querySelectorAll('input[name="gm"]').forEach((el) => el.addEventListener("change", schedule));
  document.querySelectorAll('input[name="sector"]').forEach((el) => el.addEventListener("change", () => {
    state.sector = document.querySelector('input[name="sector"]:checked').value;
    schedule();
  }));
  $("reset").addEventListener("click", resetAll);
  $("show-compare").checked = true;
  $("show-compare").addEventListener("change", () => { state.showCompare = $("show-compare").checked; schedule(); });
  setupExamples();
  $("show-ext").addEventListener("change", () => { state.showExt = $("show-ext").checked; schedule(); });
  renderControlTexts();
}

function defaultAssumptions() {
  return { case: startCase(), real: 0, infl: 0, gap: 0, vat: 10, med: 100 * state.params["ss.medical_extra_growth"].value,
    ss: "default", add: true, gm: "a" };
}

function currentAssumptions() {
  const num = (id) => parseFloat($(id).value);
  return { case: $("case").value, real: num("real"), infl: num("infl"), gap: num("gap"), vat: num("vat"), med: num("med"),
    ss: document.querySelector('input[name="ss"]:checked').value, add: $("add").checked,
    gm: document.querySelector('input[name="gm"]:checked').value };
}

function setAssumptions(a) {
  for (const id of ["case", "real", "infl", "gap", "vat", "med"]) $(id).value = a[id];
  $("add").checked = a.add;
  for (const name of ["ss", "gm"]) document.querySelector(`input[name="${name}"][value="${a[name]}"]`).checked = true;
}

function matchedExample() {
  const now = currentAssumptions();
  return EXAMPLES.find((ex) => Object.entries({ ...defaultAssumptions(), ...ex.set })
    .every(([k, v]) => (typeof v === "number" ? Math.abs(now[k] - v) < 1e-9 : now[k] === v))) || null;
}

// 例は前提だけを置き換え、選んである政策は残す。選ばれている例をもう一度押すと、前提を政府の見通しに戻す。
function setupExamples() {
  $("examples-list").replaceChildren(...EXAMPLES.map((ex) => {
    const b = document.createElement("button");
    b.type = "button"; b.className = "example-btn"; b.dataset.example = ex.id; b.textContent = ex.label;
    b.setAttribute("aria-pressed", "false");
    b.addEventListener("click", () => {
      const on = matchedExample()?.id === ex.id;
      setAssumptions({ ...defaultAssumptions(), ...(on ? {} : ex.set) });
      window.__fisccastUI?.paintValues?.();
      schedule();
    });
    return b;
  }));
  $("examples").hidden = false;
}

function renderExamples() {
  const ex = matchedExample();
  document.querySelectorAll(".example-btn").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.example === ex?.id)));
  $("example-note").textContent = ex ? `${ex.note}作成者が置いた仮定で、予測ではありません。` : "";
  $("example-note").hidden = !ex;
}

function setupPolicies() {
  const root = $("policy-cards");
  root.innerHTML = "";
  for (const p of state.catalog.policies) {
    const card = document.createElement("div");
    card.className = "policy-card";
    card.dataset.id = p.id;
    const ctrls = p.controls.map((c) => {
      const id = `pol-${p.id}-${c.key}`;
      return `<div class="ctl"><label for="${id}">${c.label}</label>`
        + `<input id="${id}" type="range" min="${c.min}" max="${c.max}" step="${c.step}" value="${c.default}">`
        + `<p class="val"><output id="${id}-out"></output></p></div>`;
    }).join("");
    card.innerHTML = `<div class="policy-head">`
      + `<input type="checkbox" id="pol-on-${p.id}">`
      + `<label for="pol-on-${p.id}">${p.name}</label></div>`
      + `<p class="policy-desc">${p.description}</p>`
      + (p.effect.baseline ? (() => {
        const b = p.effect.baseline;
        return `<p class="policy-desc policy-note">対象：${p.effect.definition_note}。政府の見通しには、${b.anchor_year}年度に約${fmt(b.anchor_trillion, 1)}兆円（その年度のGDPの${fmt(b.anchor_gdp_pct, 2)}%。`
          + `うち防衛力整備計画対象経費${fmt(b.anchor_seibi_trillion, 1)}兆円、補完的な取組${fmt(b.anchor_complement_trillion, 1)}兆円）が入っているとみなします。このカードは、それを超える分だけを加えます。`
          + `国家安全保障戦略の「2%」は${b.strategy_gdp_year}年度のGDPに対する比（${fmt(b.strategy_plan_trillion.total, 0)}兆円程度）で、${b.anchor_year}年度のGDPに対しては約${fmt(b.strategy_plan_gdp_pct, 1)}%にあたります。</p>`;
      })() : "")
      + `<div class="policy-controls" id="pol-ctrls-${p.id}" hidden>${ctrls}</div>`;
    root.appendChild(card);
    const on = card.querySelector(`#pol-on-${p.id}`);
    const box = card.querySelector(`#pol-ctrls-${p.id}`);
    on.addEventListener("change", () => {
      box.hidden = !on.checked;
      card.classList.toggle("is-on", on.checked);
      schedule();
    });
    for (const c of p.controls) {
      const el = card.querySelector(`#pol-${p.id}-${c.key}`);
      const out = card.querySelector(`#pol-${p.id}-${c.key}-out`);
      const paint = () => { out.textContent = `${el.value}${c.unit}`; };
      paint();
      el.addEventListener("input", () => { paint(); schedule(); });
    }
  }
}

function setupTabs() {
  const tabs = [...document.querySelectorAll('.tabs [role="tab"]')];
  tabs.forEach((tab) => {
    tab.addEventListener("click", () => setTab(tab.dataset.tab));
    tab.addEventListener("keydown", (ev) => {
      const i = TAB_IDS.indexOf(tab.dataset.tab);
      let next = null;
      if (ev.key === "ArrowRight" || ev.key === "ArrowDown") next = TAB_IDS[(i + 1) % TAB_IDS.length];
      if (ev.key === "ArrowLeft" || ev.key === "ArrowUp") next = TAB_IDS[(i - 1 + TAB_IDS.length) % TAB_IDS.length];
      if (ev.key === "Home") next = TAB_IDS[0];
      if (ev.key === "End") next = TAB_IDS[TAB_IDS.length - 1];
      if (next) { ev.preventDefault(); setTab(next); $(`tab-${next}`).focus(); }
    });
  });
  setTab("debt", { skipSummary: true });
}

function setTab(name, opts = {}) {
  if (!TAB_IDS.includes(name)) return;
  state.activeTab = name;
  for (const id of TAB_IDS) {
    const selected = id === name;
    const tab = $(`tab-${id}`);
    const panel = $(`panel-${id}`);
    tab.setAttribute("aria-selected", selected ? "true" : "false");
    tab.tabIndex = selected ? 0 : -1;
    panel.hidden = !selected;
  }
  const legend = $("legend-line");
  legend.dataset.mode = name === "dec" ? "dec" : "line";
  if (state.last && !opts.skipSummary) {
    const end = state.scenarios[$("case").value].shisan_end;
    $("summary").textContent = summarize(state.last, end, state.lastBase);
  }
  requestAnimationFrame(() => { const ch = state.charts[name]; if (ch) ch.resize(); });
}

function resetAll() {
  for (const id of ["real", "infl", "gap"]) $(id).value = 0;
  $("vat").value = 10;
  $("med").value = 100 * state.params["ss.medical_extra_growth"].value;
  $("add").checked = true;
  document.querySelector('input[name="ss"][value="default"]').checked = true;
  document.querySelector('input[name="gm"][value="a"]').checked = true;
  $("case").value = startCase();
  for (const p of state.catalog.policies) {
    const on = document.getElementById(`pol-on-${p.id}`);
    on.checked = false;
    document.getElementById(`pol-ctrls-${p.id}`).hidden = true;
    document.querySelector(`.policy-card[data-id="${p.id}"]`).classList.remove("is-on");
    for (const c of p.controls) {
      const el = document.getElementById(`pol-${p.id}-${c.key}`);
      el.value = c.default;
      document.getElementById(`pol-${p.id}-${c.key}-out`).textContent = `${c.default}${c.unit}`;
    }
  }
  schedule();
}

function schedule() {
  renderControlTexts();
  if (state.busy) { state.pending = true; return; }
  state.busy = true;
  requestAnimationFrame(() => {
    try { update(); } finally {
      state.busy = false;
      if (state.pending) { state.pending = false; schedule(); }
    }
  });
}

function hatchPattern(ctx) {
  const c = document.createElement("canvas");
  c.width = 8; c.height = 8;
  const g = c.getContext("2d");
  g.strokeStyle = css("--ext-hatch");
  g.lineWidth = 2;
  g.beginPath(); g.moveTo(0, 8); g.lineTo(8, 0); g.stroke();
  return ctx.createPattern(c, "repeat");
}

const bandsPlugin = {
  id: "periodBands",
  beforeDatasetsDraw(chart, args, opts) {
    const { ctx, chartArea, scales } = chart;
    const x = scales.x;
    const labels = chart.data.labels;
    const step = labels.length > 1 ? (x.getPixelForValue(1) - x.getPixelForValue(0)) : 0;
    const span = (from, to, fill) => {
      const i0 = labels.indexOf(String(from)), i1 = labels.indexOf(String(to));
      if (i0 < 0 || i1 < 0) return;
      const left = Math.max(chartArea.left, x.getPixelForValue(i0) - step / 2);
      const right = Math.min(chartArea.right, x.getPixelForValue(i1) + step / 2);
      ctx.save(); ctx.fillStyle = fill; ctx.fillRect(left, chartArea.top, right - left, chartArea.bottom - chartArea.top); ctx.restore();
    };
    if (opts.link) span(opts.link[0], opts.link[1], css("--link-band"));
    if (opts.ext) span(opts.ext[0], opts.ext[1], hatchPattern(ctx));
    const y = scales.y;
    if (y.min < 0 && y.max > 0) {
      ctx.save(); ctx.strokeStyle = css("--gov"); ctx.globalAlpha = 0.5; ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(chartArea.left, y.getPixelForValue(0)); ctx.lineTo(chartArea.right, y.getPixelForValue(0)); ctx.stroke(); ctx.restore();
    }
  },
};

function baseOptions(yTitle, bands) {
  const text2 = css("--text-2"), line = css("--line");
  return {
    responsive: true, maintainAspectRatio: false, animation: false,
    interaction: { mode: "index", intersect: false },
    plugins: {
      legend: { display: false },
      periodBands: bands,
      tooltip: { backgroundColor: css("--surface"), borderColor: line, borderWidth: 1,
        titleColor: css("--text"), bodyColor: css("--text"), cornerRadius: 8, padding: 10,
        callbacks: { title: (items) => `${items[0].label}年度`,
        label: (it) => `${it.dataset.label}：${fmt(it.parsed.y)}${it.dataset.unit || "%"}` } },
    },
    scales: {
      x: { border: { display: false }, grid: { display: false }, ticks: { color: text2, font: { size: 12 }, maxRotation: 0, autoSkip: true, autoSkipPadding: 12 } },
      y: { border: { color: line }, grid: { color: line, lineWidth: 0.5 }, ticks: { color: text2, font: { size: 12 } }, title: { display: true, text: yTitle, color: text2 } },
    },
  };
}

function createCharts() {
  Chart.register(bandsPlugin);
  const mk = (id, type, yTitle, datasets) => new Chart($(id).getContext("2d"), {
    type, data: { labels: [], datasets }, options: baseOptions(yTitle, {}),
  });
  const gov = css("--gov"), acc = css("--accent");
  const dashSeg = { borderDash: (ctx) => (ctx.p0DataIndex >= state.extStartIndex ? [3, 3] : undefined) };
  const lineSets = () => ([
    { label: "政府の見通し", data: [], borderColor: gov, borderDash: [6, 4], borderWidth: 2, pointRadius: 0, spanGaps: false },
    { label: "経済の前提のみ（政策なし）", data: [], borderColor: gov, borderWidth: 1.5, pointRadius: 0, hidden: true, segment: dashSeg },
    { label: "あなたの前提での計算", data: [], borderColor: acc, borderWidth: 2.5, pointRadius: 0, segment: dashSeg,
      fill: "start", backgroundColor: (context) => window.__fisccastUI?.lineFill(context) ?? css("--chart-fill-top") },
    { label: "", role: "compare", data: [], borderColor: css("--c-compare"), borderWidth: 2, pointRadius: 0, hidden: true, segment: dashSeg },
  ]);
  state.charts.debt = mk("chart-debt", "line", "%（対GDP比）", lineSets());
  state.charts.pb = mk("chart-pb", "line", "%（対GDP比）", lineSets());
  state.charts.dec = mk("chart-dec", "bar", "ポイント", [
    { label: "基礎的財政収支", data: [], backgroundColor: css("--c1"), stack: "s", unit: "ポイント", borderColor: css("--surface"), borderWidth: 1 },
    { label: "政策", data: [], backgroundColor: css("--c-policy"), stack: "s", unit: "ポイント", borderColor: css("--surface"), borderWidth: 1 },
    { label: "金利と経済の伸びの差", data: [], backgroundColor: css("--c2"), stack: "s", unit: "ポイント", borderColor: css("--surface"), borderWidth: 1 },
    { label: OTHER_LABEL, data: [], backgroundColor: css("--c3"), stack: "s", unit: "ポイント", borderColor: css("--surface"), borderWidth: 1 },
  ]);
  state.charts.dec.options.plugins.legend = { display: true, position: "bottom",
    labels: { color: css("--text-2"), boxWidth: 12, filter: (item, data) => !data.datasets[item.datasetIndex].hidden } };
  state.charts.dec.options.scales.x.stacked = true;
  state.charts.dec.options.scales.y.stacked = true;
}

function viewCutoff(years, end) {
  if (state.showExt) return years.length;
  const i = years.indexOf(end);
  return i < 0 ? years.length : i + 1;
}

function clipSeries(arr, n) { return arr.slice(0, n); }

function update() {
  const caseKey = $("case").value;
  const opt = readOptions();
  const optBase = { ...opt };
  delete optBase.policies;
  const r = runEngine(caseKey, opt);
  const baseR = opt.policies ? runEngine(caseKey, optBase) : r;
  // 同じ前提と政策で、土台のケースだけを替えた計算
  const cmpKey = state.showCompare ? compareCaseOf(caseKey) : null;
  const cmp = cmpKey ? runEngine(cmpKey, opt) : null;
  state.compare = cmp ? { key: cmpKey, label: caseLabel(cmpKey), result: cmp } : null;
  state.lastCalcMs = r.ms + (opt.policies ? baseR.ms : 0) + (cmp ? cmp.ms : 0);
  state.last = r;
  state.lastBase = baseR;
  const info = state.info;
  const tg = state.targets[caseKey];
  const end = state.scenarios[caseKey].shisan_end;
  const years = r.years;
  const n = viewCutoff(years, end);
  const labels = years.slice(0, n).map(String);
  state.extStartIndex = state.showExt ? years.indexOf(end) : Infinity;
  const bands = {
    link: [info.config.base_year + 1, info.link_end_year],
    ext: state.showExt ? [end + 1, info.config.horizon] : null,
  };
  const govAt = (key) => years.slice(0, n).map((y) => { const k = tg.years.indexOf(y); return k < 0 ? null : tg.series[key][k]; });
  // 国・地方別の政府試算の値は、金額÷名目GDP で作る
  const govPct = (key) => years.slice(0, n).map((y) => {
    const k = tg.years.indexOf(y);
    return k < 0 ? null : 100 * tg.series[key][k] / tg.series.nominal_gdp[k];
  });
  const hasPol = Boolean(opt.policies && opt.policies.length);
  const SX = SECTORS[state.sector];
  const govLine = { total: { pb: govAt("pb_gdp_pct"), debt: govAt("debt_gdp_pct") },
    national: { pb: govPct("pb_national"), debt: govPct("debt_national") },
    local: { pb: govPct("pb_local"), debt: govPct("debt_local") } }[state.sector];
  $("sub-debt").textContent = SX.subDebt;
  $("sub-pb").textContent = SX.subPb;
  $("sub-dec-text").textContent = state.sector === "total"
    ? "前の年からの変化（ポイント）を、基礎的財政収支、政策、金利と経済の伸びの差、地方の黒字の積み立てなどに分けたもの。"
    : `${SX.name}の借金の比率の前の年からの変化（ポイント）を、${SX.name}の基礎的財政収支（政策を含む）、金利と経済の伸びの差、${SX.other}に分けたもの。`;

  for (const [name, key] of [["pb", SX.pb], ["debt", SX.debt]]) {
    const ch = state.charts[name];
    ch.data.labels = labels;
    ch.data.datasets[0].data = govLine[name];
    ch.data.datasets[1].data = hasPol ? clipSeries(baseR.series[key], n) : labels.map(() => null);
    ch.data.datasets[1].hidden = !hasPol;
    ch.data.datasets[2].data = clipSeries(r.series[key], n);
    ch.data.datasets[2].label = hasPol ? "政策を加えた場合" : "あなたの前提での計算";
    ch.data.datasets[2].borderWidth = hasPol ? 3 : 2.5;
    const cmpSet = ch.data.datasets.find((d) => d.role === "compare");
    cmpSet.data = cmp ? clipSeries(cmp.series[key], n) : [];
    cmpSet.label = cmp ? `土台が${caseLabel(cmpKey)}の場合` : "";
    cmpSet.hidden = !cmp;
    ch.options.plugins.periodBands = bands;
    ch.update();
  }
  const dec = state.charts.dec;
  const decN = Math.max(0, n - 1);
  dec.data.labels = years.slice(1, n).map(String);
  dec.data.datasets[0].data = clipSeries(r.series[SX.dpb].slice(1), decN);
  dec.data.datasets[0].label = SX.dpol ? "基礎的財政収支" : "基礎的財政収支（政策を含む）";
  dec.data.datasets[1].data = SX.dpol ? clipSeries(r.series[SX.dpol].slice(1), decN) : [];
  dec.data.datasets[1].hidden = !SX.dpol;
  dec.data.datasets[2].data = clipSeries(r.series[SX.drg].slice(1), decN);
  dec.data.datasets[3].data = clipSeries(r.series[SX.doth].slice(1), decN);
  dec.data.datasets[3].label = SX.other;
  dec.options.plugins.periodBands = bands;
  dec.update();

  $("ext-note").hidden = !state.showExt;
  const legend = $("legend-line");
  legend.dataset.ext = state.showExt ? "on" : "off";
  legend.dataset.mode = state.activeTab === "dec" ? "dec" : "line";
  legend.dataset.policy = hasPol ? "on" : "off";
  $("legend-user-label").textContent = hasPol ? "政策を加えた場合" : "あなたの前提での計算";

  $("legend-gov-label").textContent = `政府の見通し（${caseLabel(caseKey)}）`;
  $("legend-compare").hidden = !cmp;
  $("legend-compare-label").textContent = cmp ? `土台が${caseLabel(cmpKey)}の場合` : "";
  $("show-compare-label").textContent = `土台が${caseLabel(compareCaseOf(caseKey) || caseKey)}の場合も並べる`;
  renderExamples();

  $("summary").textContent = summarize(r, end, baseR);
  renderPolicyContrib(r, baseR, end, opt);
  renderNotes(r, caseKey, opt, end);
  renderTable(r, tg, end);
  renderFooter();
  renderTiming();
  requestAnimationFrame(() => { const ch = state.charts[state.activeTab]; if (ch) ch.resize(); });
  afterUpdateUI();
}

// ui.js が古い版のまま読み込まれても止まらないように、ある方を呼ぶ
function finishLoadingUI(kind) {
  const ui = window.__fisccastUI;
  if (ui?.loading) { ui.loading(kind); return; }
  if ($("loading")) $("loading").hidden = true;
  document.body.classList.remove("is-loading");
  // ui.js が読めず結論の数字を描けないときは、光ったままの枠を隠し、そのことを伝える（古い版で描けたときは残す）
  if (!ui?.renderKpis && $("kpis")) {
    $("kpis").hidden = true;
    if (kind === "done") $("status").textContent = "画面の部品（ui.js）を読み込めなかったため、結論の数字を省いています。再読み込みしてください。";
  }
}

function afterUpdateUI() {
  const ui = window.__fisccastUI;
  if (ui?.afterUpdate) ui.afterUpdate();
  else if (ui?.renderKpis) ui.renderKpis();
}

function debtParts(r, end) {
  const a = state.info.link_end_year;
  const y = r.years, s = r.series;
  const SX = SECTORS[state.sector];
  const ia = y.indexOf(a), ib = y.indexOf(end);
  const sum = (k) => (k ? s[k].slice(ia + 1, ib + 1).reduce((p, q) => p + (q || 0), 0) : 0);
  return {
    a, ia, ib,
    dd: s[SX.debt][ib] - s[SX.debt][ia],
    parts: { pb: sum(SX.dpb), pol: sum(SX.dpol), rg: sum(SX.drg), other: sum(SX.doth) },
  };
}

function policySplitText(r, baseR, end) {
  const ib = r.years.indexOf(end);
  const dn = r.series.debt_national_gdp_pct[ib] - baseR.series.debt_national_gdp_pct[ib];
  const dl = r.series.debt_local_gdp_pct[ib] - baseR.series.debt_local_gdp_pct[ib];
  return `この政策で、${end}年度の国の借金の比率は${sign(dn, 1)}ポイント、地方は${sign(dl, 1)}ポイントです（地方の財源の増減を誰が受け止めるかで変わります）。`;
}

function summarize(r, end, baseR) {
  const tab = state.activeTab;
  let t = tab === "pb" ? summarizePb(r, end) : tab === "dec" ? summarizeDec(r, end) : summarizeDebt(r, end);
  if (baseR && r !== baseR) {
    const ib = r.years.indexOf(end);
    const dDebt = r.series.debt_gdp_pct[ib] - baseR.series.debt_gdp_pct[ib];
    let cum = 0;
    for (let i = 0; i < r.years.length; i++) {
      if (r.years[i] > end) break;
      cum += -(r.series.policy_pb_delta[i] || 0);
    }
    t += ` 選んだ政策で、${end}年度の借金の比率は${sign(dDebt, 1)}ポイント。期間中の追加の借金は合計で約${fmt(cum, 1)}兆円。`;
    t += " " + policySplitText(r, baseR, end);
  }
  return t;
}

function summarizeDebt(r, end) {
  const h = state.info.config.horizon;
  const y = r.years, s = r.series;
  const SX = SECTORS[state.sector];
  const D = s[SX.debt];
  const { a, ia, ib, dd, parts } = debtParts(r, end);
  const ih = y.indexOf(h);
  const down = { pb: "基礎的財政収支が黒字になる", pol: "選んだ政策が借金を減らす", rg: "経済の伸びが借金の金利を上回る",
    other: state.sector === "national" ? "つなぎ項目などが借金を減らす" : "地方の黒字が返済に回らず基金へ積み立てられる" };
  const up = { pb: "基礎的財政収支の赤字が続く", pol: "選んだ政策が借金を増やす", rg: "借金の金利が経済の伸びを上回る",
    other: state.sector === "national" ? "つなぎ項目などが借金を増やす" : "地方の黒字の積み立てなど" };
  let main;
  if (dd < 0) main = Object.entries(parts).sort((p, q) => p[1] - q[1])[0][0];
  else main = Object.entries(parts).sort((p, q) => q[1] - p[1])[0][0];
  const dir = Math.abs(dd) < 0.5 ? null : dd < 0 ? "下がり" : "上がり";
  const who = state.sector === "total" ? "" : `${SX.name}の`;
  let t = dir
    ? `${a + 1}〜${end}年度にかけて、${who}借金の比率は${Math.abs(dd).toFixed(0)}ポイント${dir}、${end}年度には${fmt(D[ib], 0)}%になります。主な理由は、${(dd < 0 ? down : up)[main]}ためです。`
    : `${a + 1}〜${end}年度にかけて、${who}借金の比率はほぼ横ばいで、${end}年度には${fmt(D[ib], 0)}%になります。`;
  let cross = null;
  for (let i = ia + 1; i <= ib; i++) if (s[SX.drg][i] > 0) { cross = y[i]; break; }
  if (cross !== null && cross > a + 1) t += ` ${cross}年度ごろから、借金の金利が経済の伸びを上回り始めます。`;
  if (state.showExt) {
    const de = D[ih] - D[ib];
    const ext = de < -5 ? "さらに下がっていきます" : de > 5 ? "上がっていきます" : "ほぼ横ばいです";
    t += ` ${end + 1}年度以降（この推計の独自の延長）は、${ext}（${h}年度に${fmt(D[ih], 0)}%）。`;
  }
  return t;
}

function summarizePb(r, end) {
  const a = state.info.link_end_year, h = state.info.config.horizon;
  const y = r.years, s = r.series;
  const SX = SECTORS[state.sector];
  const PB = s[SX.pb];
  const ia = y.indexOf(a), ib = y.indexOf(end), ih = y.indexOf(h);
  const start = PB[ia], last = PB[ib];
  const d = last - start;
  let t;
  if (Math.abs(d) < 0.3) t = `${a + 1}〜${end}年度にかけて、基礎的財政収支はほぼ横ばいで、${end}年度には${fmt(last, 1)}%（対GDP）です。`;
  else if (d > 0) t = `${a + 1}〜${end}年度にかけて、基礎的財政収支は${fmt(d, 1)}ポイント改善し、${end}年度には${fmt(last, 1)}%（対GDP）になります。`;
  else t = `${a + 1}〜${end}年度にかけて、基礎的財政収支は${fmt(Math.abs(d), 1)}ポイント悪化し、${end}年度には${fmt(last, 1)}%（対GDP）になります。`;
  if (state.showExt) t += ` ${end + 1}年度以降（この推計の独自の延長）は、${h}年度に${fmt(PB[ih], 1)}%です。`;
  if (state.sector !== "total") t = `${SX.name}：` + t;
  return t;
}

function summarizeDec(r, end) {
  const { a, dd, parts } = debtParts(r, end);
  const labels = { pb: "基礎的財政収支", pol: "政策", rg: "金利と経済の伸びの差", other: SECTORS[state.sector].other };
  const ranked = Object.entries(parts).filter(([, v]) => Math.abs(v) > 1e-9).sort((p, q) => Math.abs(q[1]) - Math.abs(p[1]));
  if (!ranked.length) return `${a + 1}〜${end}年度の借金の比率の変化の内訳はほぼありません。`;
  const [k1, v1] = ranked[0];
  const dirDebt = Math.abs(dd) < 0.5 ? "ほぼ横ばい" : dd < 0 ? "下がる" : "上がる";
  const push = v1 < 0 ? "押し下げ" : "押し上げ";
  let t = `${a + 1}〜${end}年度の借金の比率の変化（${dirDebt}）のうち、寄与が大きいのは「${labels[k1]}」です（合計 ${sign(v1, 1)}ポイントの${push}）。`;
  if (ranked[1]) t += ` 次いで「${labels[ranked[1][0]]}」（${sign(ranked[1][1], 1)}ポイント）。`;
  return t;
}

function renderPolicyContrib(r, baseR, end, opt) {
  const box = $("policy-contrib");
  if (!opt.policies || opt.policies.length < 1) { box.hidden = true; box.innerHTML = ""; return; }
  const ib = r.years.indexOf(end);
  const rows = [];
  for (const sel of opt.policies) {
    const alone = runEngine($("case").value, { ...Object.fromEntries(Object.entries(opt).filter(([k]) => k !== "policies")), policies: [sel] });
    const dDebt = alone.series.debt_gdp_pct[ib] - baseR.series.debt_gdp_pct[ib];
    let cum = 0;
    for (let i = 0; i < alone.years.length; i++) {
      if (alone.years[i] > end) break;
      cum += -(alone.series.policy_pb_delta[i] || 0);
    }
    const name = state.catalog.policies.find((p) => p.id === sel.id).name;
    const dN = alone.series.debt_national_gdp_pct[ib] - baseR.series.debt_national_gdp_pct[ib];
    const dL = alone.series.debt_local_gdp_pct[ib] - baseR.series.debt_local_gdp_pct[ib];
    rows.push(`<tr><td>${name}</td><td>${sign(dDebt, 1)}</td><td>${sign(dN, 1)}</td><td>${sign(dL, 1)}</td><td>${fmt(cum, 1)}</td></tr>`);
  }
  if (opt.policies.length >= 2) {
    const dDebt = r.series.debt_gdp_pct[ib] - baseR.series.debt_gdp_pct[ib];
    let cum = 0;
    for (let i = 0; i < r.years.length; i++) {
      if (r.years[i] > end) break;
      cum += -(r.series.policy_pb_delta[i] || 0);
    }
    const dN = r.series.debt_national_gdp_pct[ib] - baseR.series.debt_national_gdp_pct[ib];
    const dL = r.series.debt_local_gdp_pct[ib] - baseR.series.debt_local_gdp_pct[ib];
    rows.push(`<tr><th>合計（同時）</th><th>${sign(dDebt, 1)}</th><th>${sign(dN, 1)}</th><th>${sign(dL, 1)}</th><th>${fmt(cum, 1)}</th></tr>`);
  }
  box.hidden = false;
  box.innerHTML = `<p><strong>政策ごとの寄与（${end}年度）</strong></p>`
    + `<table><thead><tr><th>政策</th><th>借金の比率（ポイント）</th><th>うち国</th><th>うち地方</th><th>累計の追加の借金（兆円）</th></tr></thead>`
    + `<tbody>${rows.join("")}</tbody></table>`
    + `<p class="split">${policySplitText(r, baseR, end)}</p>`;
}

function renderNotes(r, caseKey, opt, end) {
  const notes = [];
  const info = state.info;
  const y = r.years, s = r.series;
  const hit = y.filter((yy, i) => s.rate_floor_binding[i] === 1);
  if (hit.length) {
    notes.push(`新しく借りる借金の金利が0%を下回る計算になった年度（${hit[0]}〜${hit[hit.length - 1]}年度のうち${hit.length}年度）は、0%として計算しています。`);
  }
  notes.push(`${info.config.base_year + 1}〜${info.link_end_year}年度は政府試算の値を使っています（政府試算に接続）。前提の変更は${info.user_shift_start}年度から効きます。`
    + (opt.include_additional_spending === false || (opt.policies && opt.policies.length)
      ? `ただし「追加の支出」の除外と「政策」は、開始年度の${info.additional_spending_start}年度から効きます。` : ""));
  const d = state.defaults[caseKey];
  const tg = state.targets[caseKey];
  const ie = d.years.indexOf(end), ke = tg.years.indexOf(end);
  const gpb = d.series.pb_gdp_pct[ie] - tg.series.pb_gdp_pct[ke];
  const gdebt = d.series.debt_gdp_pct[ie] - tg.series.debt_gdp_pct[ke];
  notes.push(`前提を変えない状態でも、この推計と政府試算には差があります（${end}年度で、基礎的財政収支 ${sign(gpb)}ポイント、借金の比率 ${sign(gdebt)}ポイント）。この推計が政府の計算を簡略化しているためです。`);
  notes.push("政策による景気への波及は計算に入れていません。");
  const gm = opt.guarantee_mode || "a";
  let gmNote = `地方の財源の増減の受け止め方：${MODE_TEXT[gm]} 増減は、政府の見通しの前提で計算した地方の収支を基準に測ります（政府の見通しの前提では増減は0です）。`
    + "どの扱いでも、国・地方の合計の基礎的財政収支は同じです。借金の合計は少し違って見えます（地方の借金は20年で返済され、その分、地方の基金への積み立てが減るため）。";
  const sf = s.local_shortfall.map((v, i) => [y[i], v]).filter(([yy, v]) => yy <= end && Math.abs(v) > 0.05);
  if (sf.length) {
    const big = sf.reduce((p, q) => (Math.abs(q[1]) > Math.abs(p[1]) ? q : p));
    gmNote += ` この前提では、地方の財源の${big[1] > 0 ? "減少" : "増加"}が最も大きいのは${big[0]}年度で、約${fmt(Math.abs(big[1]), 1)}兆円です。`;
  }
  notes.push(gmNote);
  $("notes").innerHTML = notes.map((n) => `<p>${n}</p>`).join("");
}

function tableYears(r, end) {
  const by = state.info.config.base_year, le = state.info.link_end_year, h = state.info.config.horizon;
  const cand = state.showExt
    ? [by, le, le + 3, end - 5, end, end + 10, h]
    : [by, le, le + 3, end - 5, end];
  const ys = cand.filter((y) => r.years.includes(y));
  return [...new Set(ys)].sort((a, b) => a - b);
}

function renderTable(r, tg, end) {
  const ys = tableYears(r, end);
  const g = (key, y) => { const k = tg.years.indexOf(y); return k < 0 ? null : tg.series[key][k]; };
  const rows = ys.map((y) => {
    const i = r.years.indexOf(y);
    return `<tr data-year="${y}"><td>${y}年度</td><td>${r.period[i]}</td>`
      + `<td id="cell-pb-${y}">${fmt(r.series.pb_gdp_pct[i], 2)}</td><td>${fmt(g("pb_gdp_pct", y), 2)}</td>`
      + `<td id="cell-debt-${y}">${fmt(r.series.debt_gdp_pct[i], 1)}</td><td>${fmt(g("debt_gdp_pct", y), 1)}</td>`
      + `<td id="cell-eff-${y}">${fmt(100 * r.series.effective_rate[i], 2)}</td>`
      + `<td id="cell-pbn-${y}">${fmt(r.series.pb_national_gdp_pct[i], 2)}</td><td id="cell-pbl-${y}">${fmt(r.series.pb_local_gdp_pct[i], 2)}</td>`
      + `<td id="cell-debtn-${y}">${fmt(r.series.debt_national_gdp_pct[i], 1)}</td><td id="cell-debtl-${y}">${fmt(r.series.debt_local_gdp_pct[i], 1)}</td></tr>`;
  });
  $("table").innerHTML = `<colgroup><col><col></colgroup><colgroup span="2"></colgroup><colgroup span="2"></colgroup>`
    + `<colgroup span="1"></colgroup><colgroup span="4"></colgroup><thead><tr><th rowspan="2" scope="col">年度</th><th rowspan="2" scope="col">区分</th>`
    + `<th colspan="2" scope="colgroup">基礎的財政収支（対GDP比、%）</th><th colspan="2" scope="colgroup">借金の比率（対GDP比、%）</th>`
    + `<th scope="col">実効金利（%）</th><th colspan="4" scope="colgroup">あなたの前提での国と地方の内訳（対GDP比、%）</th></tr>`
    + `<tr><th scope="col">あなた</th><th scope="col">政府</th><th scope="col">あなた</th><th scope="col">政府</th><th scope="col">あなた</th>`
    + `<th scope="col">国の収支</th><th scope="col">地方の収支</th><th scope="col">国の借金の比率</th><th scope="col">地方の借金の比率</th></tr></thead><tbody>${rows.join("")}</tbody>`;
}

function renderFooter() {
  const L = state.info.labels;
  $("attribution").textContent = L.attribution;
  const items = [["政府試算の版", L.shisan], ["GDPの版", L.gdp], ["人口推計", L.population], ["起点の年度", L.base_year],
    ["その他の出典", "財務省（一般会計税収の推移、債務管理リポート、財政統計、租税及び印紙収入予算）、総務省（地方財政計画、地方財政白書、地方財政対策、地方財政の借入金残高の状況）、"
      + "内閣府（国民経済計算 年次推計 付表6、経済財政モデル資料集）、国立社会保障・人口問題研究所（社会保障費用統計）、地方交付税法（e-Gov）ほか"]];
  $("meta").innerHTML = items.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("");
}

function renderTiming() {
  const a = state.loadMs === null ? "—" : (state.loadMs / 1000).toFixed(1);
  const b = state.lastCalcMs === null ? "—" : state.lastCalcMs.toFixed(0);
  $("timing").textContent = `読み込みにかかった時間：${a}秒（計算の準備を含む）。直近の再計算：${b}ミリ秒。`;
}

init();
