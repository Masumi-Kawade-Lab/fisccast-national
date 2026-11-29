/* このサイトについて：版・年度・出典を build/build_info.json から埋める（年の数字はここに書かない）。 */
"use strict";

(async function () {
  try {
    const r = await fetch("../build/build_info.json", { cache: "no-cache" });
    const info = await r.json();
    const v = info.config.shisan_vintage;
    const sc = await (await fetch(`../build/scenarios/${v}_${info.default_case}.json`, { cache: "no-cache" })).json();
    const by = info.config.base_year;
    const years = {
      base_year: by, link_first: by + 1, link_end: info.link_end_year, shift_start: info.user_shift_start,
      shisan_end: sc.shisan_end, ext_first: sc.shisan_end + 1, horizon: info.config.horizon,
    };
    document.querySelectorAll("[data-y]").forEach((el) => { el.textContent = years[el.dataset.y]; });
    document.querySelectorAll("[data-label]").forEach((el) => { el.textContent = info.labels[el.dataset.label]; });
    document.getElementById("attribution").textContent = info.labels.attribution;
    document.getElementById("author").textContent = info.labels.attribution;
    document.getElementById("version").textContent = `政府試算の版：${info.labels.shisan}。GDPの版：${info.labels.gdp}。`;
    const seen = new Set();
    const rows = [];
    for (const [path, s] of Object.entries(info.inputs)) {
      const key = s.url || path;
      if (seen.has(key)) continue;
      seen.add(key);
      const name = s.note || path;
      const link = s.url ? `<a href="${s.url}" rel="noopener">${s.url}</a>` : "手作業の転記（各行に出典の頁を記載）";
      rows.push(`<tr><td>${name}</td><td>${link}</td></tr>`);
    }
    document.querySelector("#sources tbody").innerHTML = rows.join("");
  } catch (e) {
    document.getElementById("attribution").textContent = "読み込みに失敗しました：" + e.message;
  }
})();
