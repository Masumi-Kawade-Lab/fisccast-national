"""政府試算との比較（設計書8.2節）。3ケースについて、表・図・差の要因分解を build/reports/ に書き出す。

書き出すもの（build/reports/）
  compare_{版}_{ケース}.csv       年ごとの本モデルと政府試算、差、PB差・残高比の差の要因分解、国・地方別の残高
  compare_{版}_summary.csv        目安（N2）の判定と、試算の最終年度の残高比の差の要因分解
  compare_{版}_sensitivity.csv    前提を1つずつ変えた計算の、試算の最終年度の値
  slider_check_{版}.csv           利用者の前提を端の値にしたときの、接続の最終年度とその前後の動き
  results_{版}_{ケース}.csv        本モデルの結果（起点〜終了年度、区分の列つき）
  mode_examples_{版}.csv          財源保障の方式による国と地方への配分の違い（既定のケース）
  national_sfa_check_{版}.csv     国の調整項目の検討（決算と政府試算の「国の残高の増加－一般会計の収支」）
  fig_compare_{版}.png、fig_pb_gap_{版}.png、fig_debt_gap_{版}.png、fig_debt_split_{版}.png、fig_slider_{版}.png、
  fig_sector_pb_{版}.png、fig_sector_gap_{版}.png（第2段階：国と地方）

使い方:  uv run python engine/python/compare.py
"""
from __future__ import annotations

import csv
import math
from pathlib import Path

from common import MODEL_DIR, build_dir, load_config, read_json
from engine import project
from shisan_components import gov_components

PB_TOL = 0.3      # %pt（決定N2）
DEBT_TOL = 5.0    # %pt（決定N2、試算の最終年度で判定）

COMPONENTS = [("tax", "税収"), ("ntr", "その他収入（税外収入）"), ("ss", "社会保障"),
              ("oe", "その他の歳出（追加財政支出を含む）"), ("bridge", "つなぎ項目")]
COLORS = {"tax": "#257de0", "ntr": "#f47230", "ss": "#00b894", "oe": "#f2a600", "bridge": "#ee7fac",
          "int_rate": "#6a4ce2", "int_stock": "#9887ef", "sfa": "#008a17", "other": "#999999"}
DEBT_PARTS = [("pb_tax", "PB：税収", "tax"), ("pb_ntr", "PB：その他収入", "ntr"), ("pb_ss", "PB：社会保障", "ss"),
              ("pb_oe", "PB：その他の歳出", "oe"), ("pb_bridge", "PB：つなぎ項目", "bridge"),
              ("int_rate", "利払い：金利の差", "int_rate"), ("int_stock", "利払い：残高の差による", "int_stock"),
              ("sfa", "残高の調整項目（地方の基金等への積立てを含む）", "sfa"), ("other", "その他（GDPの端数）", "other")]

SENSITIVITY = [
    ("既定", {}),
    ("雇用者報酬＝賃金×15〜64歳人口", {"compensation_rule": "wage_x_pop15_64"}),
    ("追加財政支出を含めない", {"include_additional_spending": False}),
    ("医療の上乗せ0%", {"medical_extra_growth": 0.0}),
]

# 画面の基本の5項目と付随の項目の端の値（設計書6章の範囲）
SLIDERS = [
    ("経済の伸び −1.5%pt", {"real_growth_shift": -0.015}),
    ("経済の伸び +1.5%pt", {"real_growth_shift": 0.015}),
    ("物価の上がり方 −2%pt", {"inflation_shift": -0.02}),
    ("物価の上がり方 +2%pt", {"inflation_shift": 0.02}),
    ("金利と成長率の差 −2%pt", {"rate_growth_gap_shift": -0.02}),
    ("金利と成長率の差 +3%pt", {"rate_growth_gap_shift": 0.03}),
    ("消費税率 8%", {"consumption_tax_rate": 8.0}),
    ("消費税率 20%", {"consumption_tax_rate": 20.0}),
    ("医療の上乗せ 0%", {"medical_extra_growth": 0.0}),
    ("医療の上乗せ 2%", {"medical_extra_growth": 0.02}),
    ("追加財政支出を含めない", {"include_additional_spending": False}),
    ("組合せ：低成長・低物価・金利差−2%pt", {"real_growth_shift": -0.015, "inflation_shift": -0.02, "rate_growth_gap_shift": -0.02}),
    ("組合せ：低成長・高物価・金利差+3%pt", {"real_growth_shift": -0.015, "inflation_shift": 0.02, "rate_growth_gap_shift": 0.03}),
]


def load_inputs(cfg, bdir):
    v = cfg["shisan_vintage"]
    P = read_json(bdir / "params.json")
    B = read_json(bdir / "base_year.json")
    D = read_json(bdir / "demography.json")
    cases = {c: (read_json(bdir / "scenarios" / f"{v}_{c}.json"), read_json(bdir / "targets" / f"{v}_{c}.json"))
             for c in cfg["shisan"]["cases"]}
    return P, B, D, cases


def mine_components(R, i):
    s = R["series"]
    return {"tax": s["tax_total"][i], "ntr": s["non_tax_revenue"][i], "ss": s["ss_total"][i],
            "oe": s["other_exp"][i] + s["additional_spending"][i], "bridge": s["bridge"][i], "pb": s["pb"][i],
            "gdp": s["nominal_gdp"][i], "debt": s["debt"][i], "eff": s["effective_rate"][i],
            "G": s["gross_interest"][i], "debt_national": s["debt_national"][i], "debt_local": s["debt_local"][i],
            "pb_local": s["pb_local"][i], "pb_national": s["pb_national"][i]}


def compare_case(R, T, B):
    gov = gov_components(T["series"], B["ss_total"])
    rows = []
    sign = {"tax": 1, "ntr": 1, "ss": -1, "oe": -1, "bridge": 1}
    cum = {k: 0.0 for k in ["tax", "ntr", "ss", "oe", "bridge", "int_rate", "int_stock", "sfa"]}
    for k, y in enumerate(T["years"]):
        i = R["years"].index(y)
        m, g = mine_components(R, i), gov[k]
        row = {"year": y, "period": R["period"][i]}
        row["pb_gdp_model"] = 100 * m["pb"] / m["gdp"]
        row["pb_gdp_shisan"] = 100 * g["pb"] / g["gdp"]
        row["pb_gdp_gap"] = row["pb_gdp_model"] - row["pb_gdp_shisan"]
        row["debt_gdp_model"] = 100 * m["debt"] / m["gdp"]
        row["debt_gdp_shisan"] = 100 * g["debt"] / g["gdp"]
        row["debt_gdp_gap"] = row["debt_gdp_model"] - row["debt_gdp_shisan"]
        row["eff_rate_model"] = 100 * m["eff"]
        row["eff_rate_shisan"] = 100 * g["eff"]
        row["eff_rate_gap"] = row["eff_rate_model"] - row["eff_rate_shisan"]
        for part in ("national", "local"):
            row[f"debt_{part}_gdp_model"] = 100 * m[f"debt_{part}"] / m["gdp"]
            row[f"debt_{part}_gdp_shisan"] = 100 * g[f"debt_{part}"] / g["gdp"]
            row[f"debt_{part}_gdp_gap"] = row[f"debt_{part}_gdp_model"] - row[f"debt_{part}_gdp_shisan"]
            row[f"pb_{part}_gdp_model"] = 100 * m[f"pb_{part}"] / m["gdp"]
            row[f"pb_{part}_gdp_shisan"] = 100 * g[f"pb_{part}"] / g["gdp"]
            row[f"pb_{part}_gdp_gap"] = row[f"pb_{part}_gdp_model"] - row[f"pb_{part}_gdp_shisan"]
        row.update(sector_rows(R, T, i, k, g))
        for c, _ in COMPONENTS:
            row[f"pbgap_{c}"] = sign[c] * 100 * (m[c] / m["gdp"] - g[c] / g["gdp"])
            row[f"model_{c}"] = m[c]
            row[f"shisan_{c}"] = g[c]
        if k > 0:
            gp, mp = gov[k - 1], mine_components(R, i - 1)
            G_gov = g["eff"] * gp["debt"]
            adj_gov = (g["debt"] - gp["debt"]) - G_gov + g["pb"]
            adj_mod = (m["debt"] - mp["debt"]) - m["G"] + m["pb"]
            for c, _ in COMPONENTS:
                cum[c] += sign[c] * (m[c] - g[c])
            cum["int_rate"] += (m["eff"] - g["eff"]) * gp["debt"]
            cum["int_stock"] += m["eff"] * (mp["debt"] - gp["debt"])
            cum["sfa"] += adj_mod - adj_gov
            row["shisan_gross_interest"], row["shisan_adjustment"] = G_gov, adj_gov
            row["model_gross_interest"], row["model_adjustment"] = m["G"], adj_mod
        for c in ("tax", "ntr", "ss", "oe", "bridge"):
            row[f"debtgap_pb_{c}"] = -100 * cum[c] / m["gdp"]     # PBが良いと残高は減る
        for c in ("int_rate", "int_stock", "sfa"):
            row[f"debtgap_{c}"] = 100 * cum[c] / m["gdp"]
        explained = sum(row[f"debtgap_{x}"] for x, _, _ in DEBT_PARTS[:-1])
        row["debtgap_other"] = row["debt_gdp_gap"] - explained
        rows.append(row)
    return rows


def sector_rows(R, T, i, k, g):
    """国と地方それぞれの制度ベースの値と、PBの差の要因分解（対GDP比、%pt。正＝本モデルのPBが良い）。

    社会保障の「政府試算の値」は、接続の最終年度の本モデルの国と地方の割合で、政府試算の社会保障（gov_components）を分けたもの
    （政府試算は地方の社会保障を公表していないため。第1段階の接続と同じ仮定）。
    """
    s, ts = R["series"], T["series"]
    il = max(j for j, p in enumerate(R["period"]) if p == "政府試算に接続")     # 接続の最終年度
    share_n = s["ss_national"][il] / s["ss_total"][il]
    Y = s["nominal_gdp"][i]
    Yg = g["gdp"]
    pct = lambda x, gdp: 100 * x / gdp
    out = {
        "pb_national_inst_model": s["pb_national_inst"][i], "pb_national_inst_shisan": ts["ga_pb"][k],
        "pb_local_inst_model": s["pb_local_inst"][i], "pb_local_inst_shisan": ts["local_pb"][k],
        "bridge_national_model": s["bridge_national"][i], "bridge_national_shisan": g["pb_national"] - ts["ga_pb"][k],
        "bridge_local_model": s["bridge_local"][i], "bridge_local_shisan": g["pb_local"] - ts["local_pb"][k],
        "tax_national_model": s["tax_national"][i], "tax_national_shisan": ts["ga_tax"][k],
        "tax_local_model": s["tax_local"][i], "tax_local_shisan": ts["local_tax"][k],
        "kofuzei_model": s["kofuzei"][i], "ga_local_allocation_shisan": ts["ga_local_allocation"][k],
        "kofu_pool_model": s["kofu_pool"][i], "kofu_statutory_model": s["kofu_statutory"][i],
        "ss_national_model": s["ss_national"][i], "ss_national_shisan_implied": share_n * g["ss"],
        "ss_local_model": s["ss_local"][i], "ss_local_shisan_implied": (1 - share_n) * g["ss"],
        "local_revenue_model": s["local_revenue_inst"][i], "local_revenue_shisan": ts["local_revenue"][k],
        "local_primary_exp_model": s["local_primary_exp_inst"][i],
        "local_primary_exp_shisan": ts["local_revenue"][k] - ts["local_pb"][k],
        "gross_interest_national_model": s["gross_interest_national"][i], "ga_interest_shisan": ts["ga_interest"][k],
    }
    for sec, inst_m, inst_g, br_m, br_g, tax_m, tax_g, ss_m, ss_g in (
            ("national", s["pb_national_inst"][i], ts["ga_pb"][k], out["bridge_national_model"], out["bridge_national_shisan"],
             s["tax_national"][i], ts["ga_tax"][k], s["ss_national"][i], out["ss_national_shisan_implied"]),
            ("local", s["pb_local_inst"][i], ts["local_pb"][k], out["bridge_local_model"], out["bridge_local_shisan"],
             s["tax_local"][i], ts["local_tax"][k], s["ss_local"][i], out["ss_local_shisan_implied"])):
        gap_inst = pct(inst_m, Y) - pct(inst_g, Yg)
        out[f"{sec}_gap_inst"] = gap_inst
        out[f"{sec}_gap_bridge"] = pct(br_m, Y) - pct(br_g, Yg)
        out[f"{sec}_gap_tax"] = pct(tax_m, Y) - pct(tax_g, Yg)
        out[f"{sec}_gap_ss"] = -(pct(ss_m, Y) - pct(ss_g, Yg))          # 第3段階（社会保障の細分化）で直る見込みの部分
        out[f"{sec}_gap_rest"] = gap_inst - out[f"{sec}_gap_tax"] - out[f"{sec}_gap_ss"]
    return out


def write_csv(path: Path, rows: list[dict]):
    keys = []
    for r in rows:
        for k in r:
            if k not in keys:
                keys.append(k)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        for r in rows:
            w.writerow({k: (f"{v:.6g}" if isinstance(v, float) else v) for k, v in r.items()})


def results_rows(R):
    s = R["series"]
    rows = []
    for i, y in enumerate(R["years"]):
        r = {"year": y, "period": R["period"][i]}
        for k, v in s.items():
            if isinstance(v, list):
                x = v[i]
                r[k] = None if (isinstance(x, float) and math.isnan(x)) else x
        rows.append(r)
    return rows


def judge(rows, link_end):
    fut = [r for r in rows if r["period"] != "実績"]
    model = [r for r in fut if r["year"] > link_end]
    return {
        "pb_years_within_tol": f"{sum(abs(r['pb_gdp_gap']) <= PB_TOL for r in fut)}/{len(fut)}",
        "pb_years_within_tol_model_period": f"{sum(abs(r['pb_gdp_gap']) <= PB_TOL for r in model)}/{len(model)}",
        "pb_gap_mean_model_period": sum(r["pb_gdp_gap"] for r in model) / len(model),
        "pb_gap_max_abs_model_period": max(abs(r["pb_gdp_gap"]) for r in model),
        "pb_gap_last": rows[-1]["pb_gdp_gap"],
        "debt_gdp_model_last": rows[-1]["debt_gdp_model"], "debt_gdp_shisan_last": rows[-1]["debt_gdp_shisan"],
        "debt_gap_last": rows[-1]["debt_gdp_gap"], "debt_within_tol": abs(rows[-1]["debt_gdp_gap"]) <= DEBT_TOL,
        "debt_national_gap_last": rows[-1]["debt_national_gdp_gap"], "debt_local_gap_last": rows[-1]["debt_local_gdp_gap"],
        "eff_rate_gap_last": rows[-1]["eff_rate_gap"],
        "eff_rate_gap_max_abs": max(abs(r["eff_rate_gap"]) for r in fut),
        **{f"{sec}_{k}": v for sec in ("national", "local") for k, v in judge_sector(rows, link_end, sec).items()},
    }


def judge_sector(rows, link_end, sec):
    model = [r for r in rows if r["year"] > link_end]
    return {
        "pb_years_within_tol_model_period": f"{sum(abs(r[f'pb_{sec}_gdp_gap']) <= PB_TOL for r in model)}/{len(model)}",
        "pb_gap_mean_model_period": sum(r[f"pb_{sec}_gdp_gap"] for r in model) / len(model),
        "pb_gap_max_abs_model_period": max(abs(r[f"pb_{sec}_gdp_gap"]) for r in model),
        "pb_gap_last": rows[-1][f"pb_{sec}_gdp_gap"],
        "debt_gap_last": rows[-1][f"debt_{sec}_gdp_gap"],
        "debt_within_tol": abs(rows[-1][f"debt_{sec}_gdp_gap"]) <= DEBT_TOL,
        **{f"gap_{x}_mean_model_period": sum(r[f"{sec}_gap_{x}"] for r in model) / len(model)
           for x in ("inst", "bridge", "tax", "ss", "rest")},
        **{f"gap_{x}_last": rows[-1][f"{sec}_gap_{x}"] for x in ("inst", "bridge", "tax", "ss", "rest")},
    }


# ------------------------------------------------------------------ 図
def setup_mpl():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    names = {f.name for f in font_manager.fontManager.ttflist}
    for cand in ("Yu Gothic", "Meiryo", "MS Gothic", "Noto Sans CJK JP", "IPAexGothic"):
        if cand in names:
            plt.rcParams["font.family"] = cand
            break
    plt.rcParams.update({"axes.axisbelow": True, "axes.spines.top": False, "axes.spines.right": False,
                         "axes.grid": True, "grid.color": "#e6e6e6", "grid.linewidth": 0.6,
                         "axes.edgecolor": "#999999", "axes.labelcolor": "#666666", "xtick.color": "#666666",
                         "ytick.color": "#666666", "text.color": "#191919", "figure.facecolor": "#ffffff",
                         "axes.facecolor": "#ffffff"})
    return plt


def year_ticks(ax):
    from matplotlib.ticker import MaxNLocator
    ax.xaxis.set_major_locator(MaxNLocator(integer=True, nbins=6))


def shade_link(ax, by, link_end):
    ax.axvspan(by + 0.5, link_end + 0.5, color="#f2f2f2", linewidth=0, zorder=0)


def plot_compare(plt, all_rows, labels, path, by, link_end):
    fig, axes = plt.subplots(3, 3, figsize=(13, 10), sharex=True)
    metrics = [("pb_gdp", "国・地方PB（対GDP比、%）", PB_TOL), ("debt_gdp", "公債等残高（対GDP比、%）", None),
               ("eff_rate", "実効金利（%）", None)]
    for ci, (case, rows) in enumerate(all_rows.items()):
        ys = [r["year"] for r in rows]
        for mi, (m, title, tol) in enumerate(metrics):
            ax = axes[mi][ci]
            shade_link(ax, by, link_end)
            gov = [r[f"{m}_shisan"] for r in rows]
            mod = [r[f"{m}_model"] for r in rows]
            if tol is not None:
                ax.fill_between(ys, [v - tol for v in gov], [v + tol for v in gov], color="#d9d9d9", alpha=0.7,
                                linewidth=0, label=f"目安 ±{tol}%pt")
            if m == "debt_gdp":
                ax.errorbar([ys[-1]], [gov[-1]], yerr=[[DEBT_TOL], [DEBT_TOL]], color="#999999", capsize=4,
                            linewidth=1.2, label=f"目安 ±{DEBT_TOL:.0f}%pt（最終年度）")
            ax.plot(ys, gov, color="#666666", linestyle="--", linewidth=2, label="政府試算")
            ax.plot(ys, mod, color="#257de0", linewidth=2, label="本モデル")
            year_ticks(ax)
            if mi == 0:
                ax.set_title(labels[case], fontsize=12)
            if ci == 0:
                ax.set_ylabel(title)
            if mi in (0, 1) and ci == 0:
                ax.legend(fontsize=8, frameon=False, loc="lower right" if mi == 0 else "lower left")
    fig.suptitle(f"政府試算（令和8年7月）と本モデルの比較。薄い灰色の期間は政府試算に接続（〜{link_end}年度）", fontsize=12)
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def plot_pb_gap(plt, all_rows, labels, path, link_end):
    fig, axes = plt.subplots(1, 3, figsize=(14, 4.6), sharey=True)
    for ci, (case, rows) in enumerate(all_rows.items()):
        ax = axes[ci]
        rows = [r for r in rows if r["year"] > link_end]
        ys = [r["year"] for r in rows]
        pos, neg = [0.0] * len(ys), [0.0] * len(ys)
        ax.axhspan(-PB_TOL, PB_TOL, color="#d9d9d9", alpha=0.5, linewidth=0, zorder=0)
        for c, lab in COMPONENTS:
            vals = [r[f"pbgap_{c}"] for r in rows]
            bottoms = [p if v >= 0 else q for v, p, q in zip(vals, pos, neg)]
            ax.bar(ys, vals, bottom=bottoms, color=COLORS[c], width=0.75, edgecolor="#ffffff", linewidth=1, label=lab)
            pos = [p + max(v, 0) for p, v in zip(pos, vals)]
            neg = [q + min(v, 0) for q, v in zip(neg, vals)]
        ax.plot(ys, [r["pb_gdp_gap"] for r in rows], color="#191919", marker="o", markersize=4, linewidth=1.5,
                label="PBの差（合計）")
        ax.axhline(0, color="#999999", linewidth=0.8)
        year_ticks(ax)
        ax.set_title(labels[case], fontsize=12)
        if ci == 0:
            ax.set_ylabel("本モデル－政府試算（対GDP比、%pt）")
    axes[-1].legend(fontsize=8, frameon=False, loc="upper left", bbox_to_anchor=(1.01, 1))
    fig.suptitle(f"PB対GDP比の差の要因分解（{link_end + 1}年度以降。正＝本モデルのPBが良い）。灰色の帯は目安 ±0.3%pt",
                 fontsize=12)
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def plot_debt_gap(plt, all_rows, labels, path):
    fig, ax = plt.subplots(figsize=(10, 4.8))
    cases = list(all_rows)
    x = list(range(len(cases)))
    pos, neg = [0.0] * len(cases), [0.0] * len(cases)
    ax.axvspan(-DEBT_TOL, DEBT_TOL, color="#d9d9d9", alpha=0.5, linewidth=0, zorder=0)
    for key, lab, col in DEBT_PARTS:
        vals = [all_rows[c][-1][f"debtgap_{key}"] for c in cases]
        bottoms = [p if v >= 0 else q for v, p, q in zip(vals, pos, neg)]
        ax.barh(x, vals, left=bottoms, color=COLORS[col], height=0.55, edgecolor="#ffffff", linewidth=1, label=lab)
        pos = [p + max(v, 0) for p, v in zip(pos, vals)]
        neg = [q + min(v, 0) for q, v in zip(neg, vals)]
    tot = [all_rows[c][-1]["debt_gdp_gap"] for c in cases]
    ax.scatter(tot, x, color="#191919", zorder=5, s=36, label="残高比の差（合計）")
    for xi, t in zip(x, tot):
        ax.annotate(f"{t:+.1f}", (t, xi), xytext=(6, 8), textcoords="offset points", fontsize=9)
    ax.axvline(0, color="#999999", linewidth=0.8)
    ax.set_yticks(x, [labels[c] for c in cases])
    ax.invert_yaxis()
    ax.set_xlabel("本モデル－政府試算（試算の最終年度の公債等残高対GDP比、%pt）")
    ax.legend(fontsize=8, frameon=False, loc="upper left", bbox_to_anchor=(1.01, 1))
    ax.set_title("公債等残高対GDP比の差の要因分解（灰色の帯は目安 ±5%pt）", fontsize=12)
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def plot_debt_split(plt, all_rows, labels, path, by, link_end):
    fig, axes = plt.subplots(2, 3, figsize=(13, 6.8), sharex=True)
    for ci, (case, rows) in enumerate(all_rows.items()):
        ys = [r["year"] for r in rows]
        for mi, (part, title) in enumerate((("national", "国の公債等残高（対GDP比、%）"),
                                            ("local", "地方の公債等残高（対GDP比、%）"))):
            ax = axes[mi][ci]
            shade_link(ax, by, link_end)
            ax.plot(ys, [r[f"debt_{part}_gdp_shisan"] for r in rows], color="#666666", linestyle="--", linewidth=2,
                    label="政府試算")
            ax.plot(ys, [r[f"debt_{part}_gdp_model"] for r in rows], color="#257de0", linewidth=2, label="本モデル")
            year_ticks(ax)
            if mi == 0:
                ax.set_title(labels[case], fontsize=12)
            if ci == 0:
                ax.set_ylabel(title)
                ax.legend(fontsize=8, frameon=False)
    fig.suptitle("公債等残高の国・地方の内訳（薄い灰色の期間は政府試算に接続）", fontsize=12)
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def plot_sliders(plt, slider_runs, base_run, path, by, link_end, shisan_end):
    fig, axes = plt.subplots(1, 2, figsize=(13, 5))
    cols = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
    pick = [r for r in slider_runs if not r[0].startswith("組合せ") and "医療" not in r[0]][:8]
    ys = [y for y in base_run["years"] if y <= shisan_end]
    for mi, (key, title) in enumerate((("pb_gdp_pct", "国・地方PB（対GDP比、%）"),
                                       ("debt_gdp_pct", "公債等残高（対GDP比、%）"))):
        ax = axes[mi]
        shade_link(ax, by, link_end)
        for si, (name, R) in enumerate(pick):
            ax.plot(ys, R["series"][key][:len(ys)], color=cols[si], linewidth=1.5, label=name)
        ax.plot(ys, base_run["series"][key][:len(ys)], color="#191919", linewidth=2.2, label="既定")
        year_ticks(ax)
        ax.set_title(title, fontsize=12)
    axes[1].legend(fontsize=8, frameon=False, loc="upper left", bbox_to_anchor=(1.01, 1))
    fig.suptitle("利用者の前提を端の値にしたとき（成長戦略実現②）。薄い灰色の期間は政府試算に接続", fontsize=12)
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def plot_sector_pb(plt, all_rows, labels, path, by, link_end):
    fig, axes = plt.subplots(2, 3, figsize=(13, 6.8), sharex=True)
    for ci, (case, rows) in enumerate(all_rows.items()):
        ys = [r["year"] for r in rows]
        for mi, (part, title) in enumerate((("national", "国のPB（対GDP比、%）"), ("local", "地方のPB（対GDP比、%）"))):
            ax = axes[mi][ci]
            shade_link(ax, by, link_end)
            gov = [r[f"pb_{part}_gdp_shisan"] for r in rows]
            ax.fill_between(ys, [v - PB_TOL for v in gov], [v + PB_TOL for v in gov], color="#d9d9d9", alpha=0.7,
                            linewidth=0, label=f"目安 ±{PB_TOL}%pt")
            ax.plot(ys, gov, color="#666666", linestyle="--", linewidth=2, label="政府試算")
            ax.plot(ys, [r[f"pb_{part}_gdp_model"] for r in rows], color="#257de0", linewidth=2, label="本モデル")
            year_ticks(ax)
            if mi == 0:
                ax.set_title(labels[case], fontsize=12)
            if ci == 0:
                ax.set_ylabel(title)
                ax.legend(fontsize=8, frameon=False)
    fig.suptitle("国と地方それぞれの基礎的財政収支（SNAベース。薄い灰色の期間は政府試算に接続）", fontsize=12)
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


SECTOR_PARTS = [("tax", "税収", "#257de0"), ("ss", "社会保障（第3段階で直る見込み）", "#00b894"),
                ("rest", "その他の歳出・移転など", "#f2a600"), ("bridge", "つなぎ項目（SNAと制度の差）", "#ee7fac")]


def plot_sector_gap(plt, all_rows, labels, path, link_end):
    fig, axes = plt.subplots(2, 3, figsize=(14, 7), sharey="row")
    for ci, (case, rows) in enumerate(all_rows.items()):
        rows = [r for r in rows if r["year"] > link_end]
        ys = [r["year"] for r in rows]
        for mi, (sec, title) in enumerate((("national", "国"), ("local", "地方"))):
            ax = axes[mi][ci]
            ax.axhspan(-PB_TOL, PB_TOL, color="#d9d9d9", alpha=0.5, linewidth=0, zorder=0)
            pos, neg = [0.0] * len(ys), [0.0] * len(ys)
            for key, lab, col in SECTOR_PARTS:
                vals = [r[f"{sec}_gap_{key}"] for r in rows]
                bottoms = [pp if v >= 0 else q for v, pp, q in zip(vals, pos, neg)]
                ax.bar(ys, vals, bottom=bottoms, color=col, width=0.75, edgecolor="#ffffff", linewidth=1, label=lab)
                pos = [pp + max(v, 0) for pp, v in zip(pos, vals)]
                neg = [q + min(v, 0) for q, v in zip(neg, vals)]
            ax.plot(ys, [r[f"pb_{sec}_gdp_gap"] for r in rows], color="#191919", marker="o", markersize=3.5,
                    linewidth=1.4, label="PBの差（合計）")
            ax.axhline(0, color="#999999", linewidth=0.8)
            year_ticks(ax)
            if mi == 0:
                ax.set_title(labels[case], fontsize=12)
            if ci == 0:
                ax.set_ylabel(f"{title}：本モデル－政府試算（%pt）")
    axes[0][-1].legend(fontsize=8, frameon=False, loc="upper left", bbox_to_anchor=(1.01, 1))
    fig.suptitle(f"国と地方のPB対GDP比の差の要因分解（{link_end + 1}年度以降。正＝本モデルのPBが良い）", fontsize=12)
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


# 方式による違いの数値例（政策と前提）
MODE_EXAMPLES = [
    ("食料品の消費税を時限的に下げる（既定：2年間0%）", {"policies": [{"id": "food_vat_cut"}]}),
    ("防衛費をさらに増やす（既定：5年で防衛力整備計画対象経費を対GDP比2%に）", {"policies": [{"id": "defense_gdp_path"}]}),
    ("消費税率12%", {"consumption_tax_rate": 12.0}),
    ("経済の伸び −1%pt", {"real_growth_shift": -0.01}),
    ("医療・介護の費用の伸び「高め」", {"ss_growth_mode": "high"}),
]
MODE_LABELS = {"a": "(a) 国が受け止める", "a1": "(a1) 半分ずつ", "b": "(b) 地方が受け止める"}


def mode_examples(P, B, D, S, catalog, link_end):
    end = S["shisan_end"]
    base = project(P, B, D, S, {})
    bs, yi = base["series"], {y: i for i, y in enumerate(base["years"])}
    rows = []
    for name, o in MODE_EXAMPLES:
        if "policies" in o:
            o = {**o, "policy_catalog": catalog}
        for m in ("a", "a1", "b"):
            R = project(P, B, D, S, {**o, "guarantee_mode": m})
            s = R["series"]
            ie = yi[end]
            first = next((y for y in R["years"] if abs(s["pb"][yi[y]] - bs["pb"][yi[y]]) > 1e-9), None)
            i1 = yi[first] if first else ie
            rows.append({
                "example": name, "mode": MODE_LABELS[m], "first_year": first,
                "pb_diff_first_year_trillion": s["pb"][i1] - bs["pb"][i1],
                "pb_national_diff_first_year_trillion": s["pb_national"][i1] - bs["pb_national"][i1],
                "pb_local_diff_first_year_trillion": s["pb_local"][i1] - bs["pb_local"][i1],
                "kofu_pool_diff_first_year_trillion": s["kofu_pool"][i1] - bs["kofu_pool"][i1],
                "kofuzei_diff_first_year_trillion": s["kofuzei"][i1] - bs["kofuzei"][i1],
                "shortfall_first_year_trillion": s["local_shortfall"][i1],
                f"debt_diff_{end}_pt": s["debt_gdp_pct"][ie] - bs["debt_gdp_pct"][ie],
                f"debt_national_diff_{end}_pt": s["debt_national_gdp_pct"][ie] - bs["debt_national_gdp_pct"][ie],
                f"debt_local_diff_{end}_pt": s["debt_local_gdp_pct"][ie] - bs["debt_local_gdp_pct"][ie],
                f"local_fund_cum_diff_{end}_trillion": s["local_fund_cumulative"][ie] - bs["local_fund_cumulative"][ie],
                f"local_extra_bonds_cum_{end}_trillion": s["local_extra_bonds_cumulative"][ie],
            })
    return rows


def national_sfa_check(B, cases, link_end):
    """国の調整項目の検討：決算（起点の年度まで）と政府試算（接続期間の後）の「国の残高の増加－（一般会計の利払費－一般会計のPB）」。"""
    rows = [{"source": "決算（政府試算の詳細計数表の実績部分、公債金は財政統計 第4表）", **r}
            for r in B["checks"]["national_sfa_history"]]
    means = {}
    for c, (S, T) in cases.items():
        ts, ty = T["series"], T["years"]
        vals = []
        for k, y in enumerate(ty):
            if y <= link_end:
                continue
            dd = ts["debt_national"][k] - ts["debt_national"][k - 1]
            ga_def = ts["ga_interest"][k] - ts["ga_pb"][k]
            ratio = 100 * (dd - ga_def) / ts["nominal_gdp"][k]
            vals.append(ratio)
            rows.append({"source": f"政府試算（{c}）", "year": y, "debt_national_increase": dd,
                         "ga_interest_minus_ga_pb": ga_def, "sfa_vs_ga": dd - ga_def, "sfa_vs_ga_gdp_pct": ratio})
        means[c] = sum(vals) / len(vals) / 100
    return rows, means


# ------------------------------------------------------------------ 実行
def slider_check(P, B, D, S, link_end):
    base = project(P, B, D, S, {})
    rows, runs = [], []
    yi = {y: i for i, y in enumerate(base["years"])}
    end = S["shisan_end"]
    for name, o in SLIDERS:
        R = project(P, B, D, S, o)
        runs.append((name, R))
        s, b = R["series"], base["series"]
        row = {"variant": name,
               "identical_up_to_link_end": all(abs(s[k][yi[y]] - b[k][yi[y]]) < 1e-9
                                               for y in range(base["years"][0], link_end + 1)
                                               for k in ("pb", "debt", "tax_total", "ss_total", "gross_interest"))}
        for y in (link_end, link_end + 1, link_end + 3, end):
            row[f"pb_gdp_diff_{y}"] = s["pb_gdp_pct"][yi[y]] - b["pb_gdp_pct"][yi[y]]
            row[f"debt_gdp_diff_{y}"] = s["debt_gdp_pct"][yi[y]] - b["debt_gdp_pct"][yi[y]]
        row["new_issue_rate_min_pct"] = 100 * min(x for x in s["new_issue_rate"] if not math.isnan(x))
        row["new_issue_rate_unfloored_min_pct"] = 100 * min(x for x in s["new_issue_rate_unfloored"] if not math.isnan(x))
        hit = [y for y, f in zip(R["years"], s["rate_floor_binding"]) if f == 1.0]
        row["rate_floor_years"] = f"{hit[0]}〜{hit[-1]}（{len(hit)}年）" if hit else "なし"
        row["effective_rate_end_pct"] = 100 * s["effective_rate"][yi[end]]
        rows.append(row)
    return rows, runs, base


def run(model_dir: Path = MODEL_DIR):
    cfg = load_config(model_dir)
    bdir = build_dir(cfg, model_dir)
    rdir = bdir / "reports"
    v = cfg["shisan_vintage"]
    link_end = cfg["link"]["end_year"]
    P, B, D, cases = load_inputs(cfg, bdir)
    labels = {c: cfg["shisan"]["cases"][c]["label"] for c in cases}
    all_rows, summary, sens = {}, [], []
    sfa_rows, sfa_means = national_sfa_check(B, cases, link_end)
    write_csv(rdir / f"national_sfa_check_{v}.csv", sfa_rows)
    for c, (S, T) in cases.items():
        R = project(P, B, D, S, {})
        rows = compare_case(R, T, B)
        all_rows[c] = rows
        write_csv(rdir / f"compare_{v}_{c}.csv", rows)
        write_csv(rdir / f"results_{v}_{c}.csv", results_rows(R))
        last = rows[-1]
        nm = sum(1 for r in rows if r["year"] > link_end)
        summary.append({"case": c, "label": labels[c], **judge(rows, link_end),
                        **{f"debtgap_{k}": last[f"debtgap_{k}"] for k, _, _ in DEBT_PARTS},
                        **{f"pbgap_{k}_mean_model_period": sum(r[f"pbgap_{k}"] for r in rows if r["year"] > link_end) / nm
                           for k, _ in COMPONENTS},
                        **{f"pbgap_{k}_last": last[f"pbgap_{k}"] for k, _ in COMPONENTS},
                        "local_fund_cumulative_last": R["series"]["local_fund_cumulative"][R["years"].index(T["years"][-1])]})
        li = R["years"].index(link_end)
        alt = [("国の調整項目＝起点の年度の対GDP比", {"national_sfa_gdp_ratio": P["national.sfa_base_year_gdp_ratio"]["value"]}),
               ("国の調整項目＝接続の最終年度の対GDP比", {"national_sfa_gdp_ratio": R["series"]["sfa_national"][li] / R["series"]["nominal_gdp"][li]})]
        alt.append(("国の調整項目＝政府試算の接続期間の後の平均の対GDP比", {"national_sfa_gdp_ratio": sfa_means[c]}))
        for name, o in SENSITIVITY + alt:
            r2 = compare_case(project(P, B, D, S, o), T, B)
            sens.append({"case": c, "variant": name, "options": str(o), **judge(r2, link_end)})
        # 地方のつなぎ項目の延ばし方（params を差し替える）
        P2 = {**P, "local.bridge_gdp_ratio_after_link": {**P["local.bridge_gdp_ratio_after_link"], "value": None}}
        r2 = compare_case(project(P2, B, D, S, {}), T, B)
        sens.append({"case": c, "variant": "地方のつなぎ項目＝接続の最終年度の対GDP比で一定", "options": "params",
                     **judge(r2, link_end)})
    write_csv(rdir / f"compare_{v}_summary.csv", summary)
    write_csv(rdir / f"compare_{v}_sensitivity.csv", sens)
    dc = cfg["shisan"]["default_case"]
    srows, sruns, sbase = slider_check(P, B, D, cases[dc][0], link_end)
    write_csv(rdir / f"slider_check_{v}.csv", srows)
    catalog = read_json(bdir / "policies" / "policies.json")
    write_csv(rdir / f"mode_examples_{v}.csv", mode_examples(P, B, D, cases[dc][0], catalog, link_end))
    plt = setup_mpl()
    plot_compare(plt, all_rows, labels, rdir / f"fig_compare_{v}.png", cfg["base_year"], link_end)
    plot_pb_gap(plt, all_rows, labels, rdir / f"fig_pb_gap_{v}.png", link_end)
    plot_debt_gap(plt, all_rows, labels, rdir / f"fig_debt_gap_{v}.png")
    plot_debt_split(plt, all_rows, labels, rdir / f"fig_debt_split_{v}.png", cfg["base_year"], link_end)
    plot_sliders(plt, sruns, sbase, rdir / f"fig_slider_{v}.png", cfg["base_year"], link_end, cases[dc][0]["shisan_end"])
    plot_sector_pb(plt, all_rows, labels, rdir / f"fig_sector_pb_{v}.png", cfg["base_year"], link_end)
    plot_sector_gap(plt, all_rows, labels, rdir / f"fig_sector_gap_{v}.png", link_end)
    return summary, sens, srows


if __name__ == "__main__":
    summ, sens, srows = run()
    for s in summ + sens + srows:
        print({k: (round(v, 2) if isinstance(v, float) else v) for k, v in s.items()})
