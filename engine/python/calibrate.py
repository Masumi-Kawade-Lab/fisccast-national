"""較正：raw/ を読み、build/ に JSON を書き出す（第1段階：国・地方の合計）。

書き出すもの
  build/params.json              モデルの係数と仮定。各値に「種類（公表値／較正／仮置き）」「出典」「説明」を付ける
  build/base_year.json           起点の年度の値（政府試算の詳細計数表を正とする）と、その内訳
  build/demography.json          年齢区分別の人口（起点の年の実績に合わせたもの）
  build/scenarios/{版}_{ケース}.json   マクロの前提（政府試算＋独自の延長）
  build/targets/{版}_{ケース}.json     再現の目標（政府試算の結果）
  build/build_info.json          入力ファイルのハッシュ値（時刻は入れない。毎回同じ build/ にするため）

使い方:  uv run python engine/python/calibrate.py [--out DIR]
"""
from __future__ import annotations

import argparse
import json
import sys
import tomllib
from pathlib import Path

from common import MODEL_DIR, build_dir, find_raw, load_config, write_json
from shisan_components import gov_components
from readers import (norm, read_esri_gfs, read_esri_s6, read_gbb_general_bonds, read_ipss_benefit_by_function,
                     read_ipss_pop, read_ipss_revenue, read_ipss_syukei2, read_manual_csv, read_mof_stat04, read_qe_fy,
                     read_shisan_detail, read_shisan_macro, read_stat_pop, read_zeisyu)

OKU = 1e-4      # 億円 → 兆円
NONPERSONNEL_WAGE_WEIGHT = 0.4   # 人件費以外のその他の歳出の伸び＝0.6×物価＋0.4×賃金（政府試算 令和8年1月 BOX3）
BILLION = 1e-3  # 10億円 → 兆円

# 年齢区分（第1段階は4区分）。年齢の数字であって年ではない
AGE_GROUPS = {"a00_19": (0, 19), "a20_64": (20, 64), "a65_74": (65, 74), "a75p": (75, 200)}
AUX_GROUPS = {"a15_64": (15, 64), "total": (0, 200)}


def P(value, unit, kind, source, desc):
    """params.json の1項目。kind は '公表値'・'較正'・'仮置き' のいずれか。"""
    assert kind in ("公表値", "較正", "仮置き")
    return {"value": value, "unit": unit, "kind": kind, "source": source, "description": desc}


# ------------------------------------------------------------------ 人口
def build_demography(cfg, sources):
    by, hz = cfg["base_year"], cfg["horizon"]
    p_ipss, r1 = find_raw(cfg, "S1-11")
    p_stat, r2 = find_raw(cfg, "S1-12")
    sources += [r1, r2]
    proj = read_ipss_pop(p_ipss)
    actual = read_stat_pop(p_stat)
    top = max(actual)                      # 実績の最上位（100歳以上）

    def fold(ages: dict[int, float]) -> dict[int, float]:
        out = {a: v for a, v in ages.items() if a < top}
        out[top] = sum(v for a, v in ages.items() if a >= top)
        return out

    base_proj = fold(proj[by])
    ratio = {a: actual[a] / base_proj[a] for a in base_proj}   # 年齢ごとの実績/推計の比（将来に一定で引き継ぐ）
    years = [y for y in range(by, hz + 1)]
    missing = [y for y in years if y not in proj]
    if missing:
        raise ValueError(f"将来推計人口に年がない: {missing}")
    groups = {g: [] for g in [*AGE_GROUPS, *AUX_GROUPS]}
    for y in years:
        aligned = {a: v * ratio[a] for a, v in fold(proj[y]).items()}
        for g, (lo, hi) in {**AGE_GROUPS, **AUX_GROUPS}.items():
            groups[g].append(round(sum(v for a, v in aligned.items() if lo <= a <= hi), 6))
    return {
        "unit": "千人（10月1日現在の総人口）",
        "years": years,
        "groups": groups,
        "age_groups": {g: list(v) for g, v in AGE_GROUPS.items()},
        "method": "社人研 令和5年推計（出生中位・死亡中位）の男女計各歳人口に、起点の年の統計局「人口推計」との比を年齢ごとに掛けた（設計書3章・決定D7）。"
                  f"最上位は{top}歳以上にまとめた。",
        "base_year_check": {"ipss_total": round(sum(base_proj.values()), 3),
                            "stat_total": round(sum(actual.values()), 3)},
    }


# ------------------------------------------------------------------ 政府試算
def read_shisan(cfg, sources):
    cases = cfg["shisan"]["cases"]
    path, row = find_raw(cfg, "S1-01", cfg["shisan_vintage"])
    sources.append(row)
    macro = read_shisan_macro(path, {k: v["label"] for k, v in cases.items()})
    detail = {k: read_shisan_detail(path, v["detail_key"]) for k, v in cases.items()}
    return macro, detail


def M(macro_case, name):
    """計数表(長期)の系列を名前（の先頭）で探す。"""
    exact = [k for k in macro_case if norm(k) == norm(name)]
    hits = exact or [k for k in macro_case if norm(k).startswith(norm(name))]
    if len(hits) != 1:
        raise KeyError(f"{name}: {hits}")
    return macro_case[hits[0]]


def build_targets(cfg, case, macro_c, det, years):
    def series(d):
        return [d.get(y) for y in years]

    t = {
        "case": case, "label": cfg["shisan"]["cases"][case]["label"], "years": years,
        "unit": "兆円、％",
        "source": f"内閣府「中長期の経済財政に関する試算」計数表（版 {cfg['shisan_vintage']}）。"
                  "復旧・復興対策、GX対策及びAI・半導体支援の経費及び財源を除いたベース",
        "series": {
            "nominal_gdp": series(M(macro_c, "名目GDP")),
            "effective_rate_pct": series(M(macro_c, "実効金利")),
            "long_rate_pct": series(M(macro_c, "名目長期金利")),
            "pb_gdp_published_pct": series(M(macro_c, "国・地方の基礎的財政収支")),
            "net_interest_gdp_published_pct": series(M(macro_c, "国・地方の純利払費")),
            "fb_gdp_published_pct": series(M(macro_c, "国・地方の財政収支")),
            "debt_gdp_published_pct": series(M(macro_c, "国・地方の公債等残高")),
            "pb": series(det["nl/基礎的財政収支"]),
            "pb_national": series(det["nl/基礎的財政収支/国"]),
            "pb_local": series(det["nl/基礎的財政収支/地方"]),
            "fb": series(det["nl/財政収支"]),
            "debt": series(det["nl/公債等残高"]),
            "debt_national": series(det["nl/公債等残高/国"]),
            "debt_local": series(det["nl/公債等残高/地方"]),
            "ga_tax": series(det["ga/税収等/税収"]),
            "ga_other_revenue": series(det["ga/税収等/その他収入"]),
            "ga_primary_exp": series(det["ga/歳出/基礎的財政収支対象経費"]),
            "ga_social_security": series(det["ga/歳出/社会保障関係費"]),
            "ga_local_allocation": series(det["ga/歳出/地方交付税等"]),
            "ga_other_exp": series(det["ga/歳出/その他"]),
            "ga_interest": series(det["ga/歳出/国債費/うち利払費"]),
            "ga_pb": series(det["ga/一般会計における基礎的財政収支"]),
            "local_tax": series(det["local/税収等/税収"]),
            "local_revenue": series(det["local/税収等"]),
            "local_exp": series(det["local/歳出"]),
            "local_debt_service": series(det["local/歳出/公債費"]),
            "local_pb": series(det["local/普通会計における基礎的財政収支"]),
            "pb_incl_special": series(det["nl_incl/基礎的財政収支"]),
            "debt_incl_special": series(det["nl_incl/公債等残高"]),
        },
    }
    s = t["series"]
    # 対GDP比は、四捨五入された比率でなく、金額÷名目GDP で作り直したものも持つ（比較にはこちらを使う）
    s["pb_gdp_pct"] = [None if (a is None or g is None) else 100 * a / g for a, g in zip(s["pb"], s["nominal_gdp"])]
    s["debt_gdp_pct"] = [None if (a is None or g is None) else 100 * a / g for a, g in zip(s["debt"], s["nominal_gdp"])]
    return t


def build_scenario(cfg, case, macro_c, qe, years_out, target, base, nat_tax_shares):
    by, hz = cfg["base_year"], cfg["horizon"]
    link_end = cfg["link"]["end_year"]
    gdp = M(macro_c, "名目GDP")
    shisan_years = sorted(y for y, v in gdp.items() if v is not None)
    end = max(shisan_years)
    real = M(macro_c, "実質GDP成長率")
    defl = M(macro_c, "GDPデフレーター変化率")
    wage = M(macro_c, "賃金上昇率")
    cpi = M(macro_c, "消費者物価上昇率")
    longr = M(macro_c, "名目長期金利")
    nom = {y: gdp[y] / gdp[y - 1] - 1 for y in shisan_years if y - 1 in gdp and y > by}
    spread_end = longr[end] / 100 - nom[end]
    rows = {k: [] for k in ["nominal_growth", "real_growth", "deflator_growth", "wage_growth",
                            "cpi_growth", "new_issue_rate", "compensation_growth", "period"]}
    for y in years_out:
        src = y if y <= end else end
        rows["nominal_growth"].append(nom[src])
        rows["real_growth"].append(real[src] / 100)
        rows["deflator_growth"].append(defl[src] / 100)
        rows["wage_growth"].append(wage[src] / 100)
        rows["cpi_growth"].append(cpi[src] / 100)
        rows["new_issue_rate"].append(longr[y] / 100 if y <= end else nom[end] + spread_end)
        comp = qe["compensation"]
        rows["compensation_growth"].append(comp[y] / comp[y - 1] - 1 if (y in comp and y - 1 in comp) else None)
        rows["period"].append("政府試算に接続" if y <= link_end else ("モデルの推計（政府試算の範囲）" if y <= end else "独自の延長"))
    # 接続期間の値（政府試算の公表値を本モデルの区分に組み替えたもの）
    gc = gov_components(target["series"], base["ss_total"])
    add_start = cfg["shisan"]["additional_spending_start"]
    add_first = cfg["shisan"]["additional_spending_first_year_trillion"]
    link = {k: [] for k in ["tax", "tax_national", "tax_local", "tax_national_shares", "ntr", "ss", "oe_incl_add",
                            "additional_spending", "bridge", "pb", "pb_local", "pb_local_ordinary", "debt_local", "debt_national"]}
    link_years = [y for y in years_out if y <= link_end]
    for y in link_years:
        g = gc[target["years"].index(y)]
        link["tax"].append(g["tax"])
        link["tax_national"].append(g["tax_national"])
        link["tax_local"].append(g["tax_local"])
        link["tax_national_shares"].append(nat_tax_shares.get(y))     # 税目の構成（決算・予算がない年度は None）
        link["pb_local_ordinary"].append(g["pb_local_ordinary"])
        link["ntr"].append(g["ntr"])
        link["ss"].append(g["ss"])
        link["oe_incl_add"].append(g["oe"])
        # 追加財政支出：開始年度は名目でこの額。接続期間に2年度目以降が入る場合は engine がその他の歳出と同率で伸ばす（None）
        link["additional_spending"].append(0.0 if y < add_start else (add_first if y == add_start else None))
        link["bridge"].append(g["bridge"])
        link["pb"].append(g["pb"])
        link["pb_local"].append(g["pb_local"])
        link["debt_local"].append(g["debt_local"])
        link["debt_national"].append(g["debt_national"])
    return {
        "case": case, "label": cfg["shisan"]["cases"][case]["label"],
        "shisan_vintage": cfg["shisan_vintage"], "gdp_vintage": cfg["gdp_vintage"],
        "shisan_end": end, "years": years_out, "series": rows,
        "link": {"end_year": link_end, "years": link_years, "values": link,
                 "note": "政府試算の公表値を本モデルの区分に組み替えた値（engine/python/shisan_components.py）。"
                         "社会保障は、地方の公費も国の社会保障関係費と同率で伸びると仮定して作った。"},
        "additional_spending": {"start": cfg["shisan"]["additional_spending_start"],
                                "first_year_trillion": cfg["shisan"]["additional_spending_first_year_trillion"],
                                "growth": "その他の歳出と同じ（物価・賃金上昇率並み）"},
        "notes": [
            "名目成長率は、政府試算の名目GDPの金額の比から作った（四捨五入された成長率でなく）。",
            "新発債の金利は、政府試算の範囲では名目長期金利そのもの。独自の延長では、最終年度の「名目長期金利－名目成長率」を一定とした。",
            "独自の延長では、最終年度の成長率・物価・賃金を一定とした（設計書3章）。",
            "雇用者報酬の伸びは、GDP速報に値がある年だけ入れた（それ以外は params の compensation_rule による）。",
        ],
    }


# ------------------------------------------------------------------ 起点の年度
def build_base_and_params(cfg, detail_any, macro_any, qe, sources):
    CIT = tomllib.loads((MODEL_DIR / "citations.toml").read_text(encoding="utf-8"))
    by = cfg["base_year"]
    d = {k: v.get(by) for k, v in detail_any.items()}
    d_prev = {k: v.get(by - 1) for k, v in detail_any.items()}
    gdp = qe["nominal_gdp"][by]
    shisan_gdp = M(macro_any, "名目GDP")[by]

    # --- 税収（国：一般会計税収の推移、地方：付表6の地方政府の税の構成比で、計数表の地方税収を按分）
    p_z, rz = find_raw(cfg, "S1-17"); sources.append(rz)
    z = read_zeisyu(p_z)
    zb = {k: v * OKU for k, v in z[by].items()}
    ga_tax = d["ga/税収等/税収"]
    if abs(zb["total"] - ga_tax) > 0.06:
        raise ValueError(f"一般会計税収が計数表と合わない: {zb['total']} vs {ga_tax}")
    scale_n = ga_tax / zb["total"]
    p_s6, r6 = find_raw(cfg, "S1-09"); sources.append(r6)
    s6 = read_esri_s6(p_s6, by)
    loc = s6["地方政府"]
    cen = s6["中央政府"]

    def pick(sec, prefix):
        hits = [k for k in sec if norm(k).startswith(norm(prefix))]
        if not hits:
            raise KeyError(prefix)
        return sec[hits[0]]

    l_prod = pick(loc, "1.生産・輸入品に課される税") * BILLION
    l_vat = pick(loc, "a.付加価値型税") * BILLION
    l_curr = pick(loc, "8.所得・富等に課される経常税") * BILLION
    l_inc = pick(loc, "(1)所得に課される税") * BILLION
    l_total = l_prod + l_curr
    local_tax = d["local/税収等/税収"]
    sl = local_tax / l_total
    tax_lines = {
        "income_national": {"sector": "national", "category": "所得課税", "level": zb["income"] * scale_n, "base": "compensation",
                            "elasticity": 1.172349, "consumption_tax": False,
                            "label": "所得税（国）"},
        "income_local": {"sector": "local", "category": "所得課税", "level": l_inc * sl, "base": "compensation",
                         "elasticity": 1.0, "consumption_tax": False,
                         "label": "地方の所得に課される税（個人住民税・法人住民税・事業税所得割など）"},
        "corporate_national": {"sector": "national", "category": "法人課税", "level": zb["corporate"] * scale_n, "base": "nominal_gdp",
                               "elasticity": 1.0, "consumption_tax": False, "label": "法人税（国）"},
        "consumption_national": {"sector": "national", "category": "消費課税", "level": zb["consumption"] * scale_n, "base": "nominal_gdp",
                                 "elasticity": 1.0, "consumption_tax": True, "label": "消費税（国）"},
        "consumption_local": {"sector": "local", "category": "消費課税", "level": l_vat * sl, "base": "nominal_gdp",
                              "elasticity": 1.0, "consumption_tax": True, "label": "地方消費税"},
        "other_national": {"sector": "national", "category": "その他", "level": (zb["total"] - zb["income"] - zb["corporate"] - zb["consumption"]) * scale_n,
                           "base": "nominal_gdp", "elasticity": 1.0, "consumption_tax": False,
                           "label": "その他の国税（酒税・揮発油税・相続税・印紙など）"},
        "other_local": {"sector": "local", "category": "その他", "level": (l_total - l_vat - l_inc) * sl, "base": "nominal_gdp",
                        "elasticity": 1.0, "consumption_tax": False,
                        "label": "その他の地方税（固定資産税・自動車税など）"},
    }
    tax_total = sum(v["level"] for v in tax_lines.values())

    # --- 社会保障（公費負担）。機能別の給付費の構成で5つの制度に分け、年齢区分の重みを付ける
    p13, r13 = find_raw(cfg, "S1-13"); sources.append(r13)
    p14, r14 = find_raw(cfg, "S1-14"); sources.append(r14)
    ben = {k: v * OKU for k, v in read_ipss_benefit_by_function(p13, by).items()}
    rev = {k: v * OKU for k, v in read_ipss_revenue(p14, by).items()}
    public_total = rev["国庫負担"] + rev["他の公費負担"]
    care_share = 0.18
    programs_benefit = {
        "pension": ben["高齢"] * (1 - care_share) + ben["遺族"],
        "care": ben["高齢"] * care_share,
        "medical": ben["保健医療"],
        "family": ben["家族"],
        "other": ben["障害"] + ben["労働災害"] + ben["失業"] + ben["住宅"] + ben["生活保護その他"],
    }
    public_share_assumed = {"pension": 0.22, "care": 0.50, "medical": 0.38, "family": 0.60, "other": 0.70}
    raw_public = sum(programs_benefit[p] * public_share_assumed[p] for p in programs_benefit)
    public_scale = public_total / raw_public
    ss_levels = {p: programs_benefit[p] * public_share_assumed[p] * public_scale for p in programs_benefit}
    age_weights = {
        "pension": {"a00_19": 0, "a20_64": 0, "a65_74": 1, "a75p": 1},
        "care": {"a00_19": 0, "a20_64": 0, "a65_74": 1, "a75p": 6},
        "medical": {"a00_19": 0.5, "a20_64": 1, "a65_74": 2.5, "a75p": 4.5},
        "family": {"a00_19": 1, "a20_64": 0, "a65_74": 0, "a75p": 0},
        "other": {"a00_19": 1, "a20_64": 1, "a65_74": 1, "a75p": 1},
    }
    unit_growth = {
        "pension": "cpi", "care": "care_mix", "medical": "medical_mix", "family": "cpi", "other": "cpi",
    }

    # --- 制度ベースの国・地方の合計（交付税・国庫支出金などの国から地方への移転は相殺される）
    ga_ntr = d["ga/税収等/その他収入"]
    ga_pexp = d["ga/歳出/基礎的財政収支対象経費"]
    local_pb = d["local/普通会計における基礎的財政収支"]
    local_net_exp = local_tax - local_pb       # 地方の歳出（公債費・積立金を除く）から、地方税以外の収入（移転を含む）を引いた額
    primary_exp = ga_pexp + local_net_exp
    ss_total = sum(ss_levels.values())
    other_exp = primary_exp - ss_total
    # その他の歳出のうち人件費（SNAの雇用者報酬のうち中央政府・地方政府。付表6(2) GFS形式）
    p_s62, r62 = find_raw(cfg, "S1-10"); sources.append(r62)
    gfs = read_esri_gfs(p_s62, by)
    coe = (gfs["中央政府"]["21雇用者報酬"] + gfs["地方政府"]["21雇用者報酬"]) * BILLION
    oe_lines = {"personnel": coe, "nonpersonnel": other_exp - coe}
    pb_inst = tax_total + ga_ntr - primary_exp
    pb_sna = d["nl/基礎的財政収支"]
    bridge = pb_sna - pb_inst

    # --- 利払い・残高
    debt = d["nl/公債等残高"]
    debt_prev = d_prev["nl/公債等残高"]
    debt_prev2 = detail_any["nl/公債等残高"][by - 2]
    eff = M(macro_any, "実効金利")[by] / 100
    gross_int = eff * debt_prev
    fb = d["nl/財政収支"]
    net_int = pb_sna - fb
    received = gross_int - net_int
    sfa = (debt - debt_prev) - gross_int + pb_sna

    # 国と地方の債務（政府試算の公債等残高の国・地方の内訳）
    dn, dn_prev = d["nl/公債等残高/国"], d_prev["nl/公債等残高/国"]
    dl, dl_prev = d["nl/公債等残高/地方"], d_prev["nl/公債等残高/地方"]
    pb_l = d["nl/基礎的財政収支/地方"]
    pb_n = d["nl/基礎的財政収支"] - pb_l                    # 国 ＝ 合計 － 地方（公表値の国は四捨五入で0.1ずれることがある）
    fb_l = d["nl/財政収支/地方"]
    g_l = pick(loc, "(参考)支払利子") * BILLION           # 地方政府の支払利子（付表6、FISIM調整前）
    g_n = gross_int - g_l
    r_l = g_l - (pb_l - fb_l)                              # 地方の受取利子 ＝ 支払利子 － 純利払費
    r_n = received - r_l
    local_ds = d["local/歳出/公債費"]
    principal_l = local_ds - g_l                           # 地方の元金償還（普通会計の公債費 － 利子）
    issue_l = (dl - dl_prev) + principal_l                 # 地方債の発行（残高の増加 ＋ 元金償還）
    sfa_n = (dn - dn_prev) - g_n + pb_n
    fund_l = fb_l + (dl - dl_prev)                         # 地方の黒字のうち債務の返済に回らない分（基金等への積立て）

    p_m, rm = find_raw(cfg, "manual", "mof_debt"); sources.append(rm)
    man = {int(r["fiscal_year"]): r for r in read_manual_csv(p_m)}
    maturity = float(man[by]["remaining_maturity_years"])

    # 参考：過去10年の「明示した調整項目」（政府試算の実効金利で計算）
    hist = []
    eff_s = M(macro_any, "実効金利")
    for y in range(by - 9, by + 1):
        dd = detail_any["nl/公債等残高"]
        g = M(macro_any, "名目GDP")[y]
        sf = dd[y] - dd[y - 1] - eff_s[y] / 100 * dd[y - 1] + detail_any["nl/基礎的財政収支"][y]
        hist.append({"year": y, "sfa_trillion": round(sf, 3), "sfa_gdp_pct": round(100 * sf / g, 3)})

    # 参考：国の残高の増加と一般会計の収支（利払費－一般会計のPB）の差（国の調整項目の検討。決算は財政統計 第4表の公債金）
    p_s4, rs4 = find_raw(cfg, "S2-02"); sources.append(rs4)
    st4 = read_mof_stat04(p_s4, cfg["calendar"]["era_offsets"])
    sources.append(find_raw(cfg, "S2-01")[1])
    hist_n = []
    dn_s = detail_any["nl/公債等残高/国"]
    for y in range(by - 14, by + 1):
        g = M(macro_any, "名目GDP")[y]
        ga_def = detail_any["ga/歳出/国債費/うち利払費"][y] - detail_any["ga/一般会計における基礎的財政収支"][y]
        dd = dn_s[y] - dn_s[y - 1]
        bonds = st4[y]["公債金"] * 1e-6 if y in st4 else None
        hist_n.append({"year": y, "debt_national_increase": round(dd, 3), "ga_interest_minus_ga_pb": round(ga_def, 3),
                       "sfa_vs_ga": round(dd - ga_def, 3), "sfa_vs_ga_gdp_pct": round(100 * (dd - ga_def) / g, 3),
                       "ga_bonds_settled": None if bonds is None else round(bonds, 3),
                       "ga_debt_redemption": detail_any["ga/歳出/国債費/うち債務償還費"][y],
                       "ga_bonds_minus_redemption": None if bonds is None else round(bonds - detail_any["ga/歳出/国債費/うち債務償還費"][y], 3)})

    comp = qe["compensation"]
    comp_last_year = max(comp)
    comp_share = comp[comp_last_year] / qe["nominal_gdp"][comp_last_year]

    # 参考：普通国債の残高（財務省の四半期末の表）と政府試算の国の公債等残高
    p_g, rg = find_raw(cfg, "S1-16"); sources.append(rg)
    gbb = read_gbb_general_bonds(p_g)

    DETAIL_ANY[:] = [detail_any]
    split, split_params = build_split(cfg, CIT, sources, by, gdp, d, macro_any, tax_lines, ss_levels, oe_lines,
                                      gfs, pb_inst, bridge)

    base = {
        "split": split,
        "year": by,
        "unit": "兆円",
        "source": "政府試算の詳細計数表（成長戦略実現ケース①。起点の年度は全ケース共通）を正とし、内訳は台帳の各資料で按分した",
        "nominal_gdp": gdp, "nominal_gdp_shisan": shisan_gdp,
        "compensation": comp[by],
        "tax_lines": {k: v["level"] for k, v in tax_lines.items()},
        "tax_total": tax_total,
        "non_tax_revenue": ga_ntr,
        "ss_programs": ss_levels,
        "ss_total": ss_total,
        "other_exp": other_exp,
        "other_exp_lines": oe_lines,
        "additional_spending": 0.0,
        "primary_exp": primary_exp,
        "pb_institutional": pb_inst,
        "bridge": bridge,
        "pb": pb_sna,
        "fb": fb,
        "gross_interest": gross_int,
        "received_interest": received,
        "net_interest": net_int,
        "sfa": sfa,
        "debt": debt,
        "debt_prev": debt_prev,
        "debt_prev2": debt_prev2,
        "average_rate": eff,
        "national": {"debt": dn, "debt_prev": dn_prev, "debt_prev2": detail_any["nl/公債等残高/国"][by - 2],
                     "pb": pb_n, "gross_interest": g_n, "received_interest": r_n, "sfa": sfa_n,
                     "average_rate": g_n / dn_prev},
        "local": {"debt": dl, "debt_prev": dl_prev, "pb": pb_l, "fb": fb_l, "gross_interest": g_l,
                  "received_interest": r_l, "debt_service": local_ds, "principal": principal_l,
                  "issuance": issue_l, "fund_accumulation": fund_l, "average_rate": g_l / dl_prev},
        "breakdown_institutional": {
            "ga_tax": ga_tax, "ga_other_revenue": ga_ntr, "ga_primary_exp": ga_pexp,
            "ga_pb": d["ga/一般会計における基礎的財政収支"],
            "local_tax": local_tax, "local_pb": local_pb, "local_net_exp": local_net_exp,
            "ga_social_security": d["ga/歳出/社会保障関係費"],
            "ipss_public_burden": {"国庫負担": rev["国庫負担"], "他の公費負担": rev["他の公費負担"]},
            "ipss_benefit_by_function": ben,
        },
        "checks": {
            "pb_sna_national": d["nl/基礎的財政収支/国"], "pb_sna_local": d["nl/基礎的財政収支/地方"],
            "bridge_national_vs_ga": d["nl/基礎的財政収支/国"] - d["ga/一般会計における基礎的財政収支"],
            "bridge_local_vs_ordinary": d["nl/基礎的財政収支/地方"] - local_pb,
            "esri_s6_pb_central": pick(cen, "(参考)プライマリーバランス") * BILLION,
            "esri_s6_pb_local": pick(loc, "(参考)プライマリーバランス") * BILLION,
            "esri_s6_interest_paid_central_local": (pick(cen, "(参考)支払利子") + pick(loc, "(参考)支払利子")) * BILLION,
            "esri_s6_interest_received_central_local": (pick(cen, "(参考)受取利子") + pick(loc, "(参考)受取利子")) * BILLION,
            "esri_s6_local_tax_total": l_total,
            "mof_general_bonds_fy_end_quarterly_table": {k: v * OKU for k, v in gbb.items() if k.endswith(".3末")},
            "mof_debt_report_jgb_outstanding": float(man[by]["jgb_outstanding_trillion"]),
            "mof_debt_report_ga_interest": float(man[by]["ga_interest_trillion"]),
            "shisan_ga_interest": d["ga/歳出/国債費/うち利払費"],
            "sfa_history": hist,
            "national_sfa_history": hist_n,
        },
    }

    params = {
        # 税
        **{f"tax.{k}.elasticity": P(v["elasticity"], "倍", "公表値" if k == "income_national" else "仮置き",
                                     CIT["cao_model_income_tax"] if k == "income_national"
                                     else "設計書4章（第1段階は1.0）",
                                     f"{v['label']}の弾性値（課税ベース：{'雇用者報酬' if v['base'] == 'compensation' else '名目GDP'}）")
           for k, v in tax_lines.items()},
        "tax.lines": P({k: {kk: vv for kk, vv in v.items() if kk not in ("level", "elasticity")} for k, v in tax_lines.items()},
                       "-", "仮置き", "設計書4章", "税目の区分・課税ベース・消費税率に連動するか"),
        "tax.national_scale": P(scale_n, "倍", "較正", "S1-17と計数表", "一般会計税収の推移（億円）を計数表の税収に合わせる倍率（1に近いことの確認用）"),
        "tax.local_scale_sna_to_institutional": P(sl, "倍", "較正", "S1-09と計数表",
                                                  "付表6の地方政府の税（SNA）を計数表の地方税収に合わせる倍率。地方税の税目構成は付表6の構成比による"),
        "tax.consumption_rate_base": P(10.0, "%", "公表値", "消費税法（標準税率）", "起点の消費税率（標準）"),
        "compensation_rule": P("gdp_share", "-", "仮置き", "本報告書",
                               "雇用者報酬の延ばし方。gdp_share＝GDP速報の最終年度の雇用者報酬/名目GDPを一定。"
                               "wage_x_pop15_64＝賃金上昇率×15〜64歳人口"),
        "compensation_share": P(comp_share, "比", "較正", f"GDP速報（{cfg['gdp_vintage']}）最終年度", "雇用者報酬/名目GDP"),
        # その他の収入・歳出
        "non_tax_revenue.gdp_elasticity": P(1.0, "倍", "仮置き", "本報告書", "一般会計のその他収入（税外収入等）は名目GDPと同率で伸びる"),
        "other_exp.personnel_share": P(coe / other_exp, "比", "較正", "S1-10 付表6(2) 21雇用者報酬（中央政府＋地方政府）",
                                       "その他の歳出のうち人件費の割合（起点の年度）。人件費は賃金上昇率並みで伸びる"),
        "other_exp.nonpersonnel_wage_weight": P(NONPERSONNEL_WAGE_WEIGHT, "比", "公表値", CIT["box3"],
                                                "人件費以外のその他の歳出の伸び＝0.6×消費者物価上昇率＋0.4×賃金上昇率"),
        "link.end_year": P(cfg["link"]["end_year"], "年度", "仮置き", "config.toml [link]",
                           "政府試算に接続する期間の最終年度。起点の翌年度からこの年度までは、税収・その他収入・社会保障・"
                           "その他の歳出・つなぎ項目・追加財政支出・地方の公債等残高を政府試算の値にそろえ、利用者の前提を効かせない。"
                           "翌年度以降はこの年度の水準からモデルの規則で延ばす"),
        "local.pb_gdp_ratio_after_link": P("接続の最終年度の値", "比", "仮置き", "本報告書",
                                           "地方のPB（SNA）の対GDP比。接続期間は政府試算の値、その後は接続の最終年度の値で一定。"
                                           "国・地方のPBは変えず、国と地方への配分にだけ使う"),
        "local.existing_repayment_rate": P(principal_l / dl_prev, "年率", "較正", "計数表（普通会計の公債費）・付表6（地方の支払利子）",
                                           "起点の年度末の地方の残高（既発分）は、毎年この割合で元金を償還する"),
        "local.existing_rate": P(g_l / dl_prev, "年率", "較正", "付表6 地方政府の支払利子（FISIM調整前）",
                                 "地方の既発分の平均金利（一定）"),
        "local.term_years": P(cfg["local_debt"]["term"], "年", "公表値", CIT["cao_model_local_debt"], "新規の地方債の償還年限（元利均等）"),
        "local.grace_years": P(cfg["local_debt"]["grace"], "年", "公表値", CIT["cao_model_local_debt"], "元金の据置期間"),
        "local.new_issue_premium": P(cfg["local_debt"]["new_issue_premium"], "年率", "仮置き", CIT["cao_model_local_debt"],
                                     "新規の地方債の金利－名目長期金利"),
        "local.issuance_rule": P("その他の歳出と同率", "-", "仮置き", CIT["cao_model_local_debt"],
                                 "接続期間後の地方債の発行額は、接続の最終年度の発行額からその他の歳出と同率で伸びる"
                                 "（内閣府モデルでは投資的経費などに連動）"),
        "local.received_interest_gdp_ratio": P(r_l / gdp, "比", "較正", "計数表・付表6", "地方の受取利子の対GDP比（一定。財政収支だけに効く）"),
        "national.average_rate_base": P(g_n / dn_prev, "年率", "較正", "計数表（実効金利）－付表6（地方の支払利子）",
                                        "国の公債等残高の起点の平均金利"),
        "national.debt_rule": P("制度ベース", "-", "仮置き", "本報告書（政府試算の国の残高の動きから）",
                                "国の残高の増加 ＝ 国の利払費 －（国のPB － つなぎ項目）＋ 調整項目。"
                                "国債の発行は制度ベースの収支で決まり、つなぎ項目（SNAと制度の差）は国債を増やさないとみなす"),
        "national.sfa_gdp_ratio": P(0.0, "比", "仮置き", "本報告書",
                                    "接続期間の後の、国の残高の調整項目の対GDP比。起点の年度の値（national.sfa_base_year_gdp_ratio）は"
                                    "単年度の要因に左右されるため延ばさず、0と置く"),
        "national.sfa_base_year_gdp_ratio": P((sfa_n - bridge) / gdp, "比", "較正", "計数表（起点の年度）",
                                              "参考：起点の年度の国の調整項目（national.debt_rule の定義）の対GDP比。将来の計算には使わない"),
        "national.received_interest_gdp_ratio": P(r_n / gdp, "比", "較正", "計数表・付表6", "国の受取利子の対GDP比（一定。財政収支だけに効く）"),
        "additional_spending.include": P(True, "-", "公表値", "政府試算 本体 p.1 脚注6",
                                         "追加財政支出を含めるか（既定は含める。決定D3）。含めない場合は開始年度（接続期間内）から外す。"
                                         "接続期間に効く例外のひとつ（もうひとつは政策）。このときも接続のための調整は既定の前提で求めた値を使う"),
        # 社会保障
        "ss.care_share_of_old_age": P(care_share, "比", "仮置き", "本報告書（社会保障費用統計の部門別「介護対策」で確かめる）",
                                      "機能別「高齢」のうち介護の割合"),
        "ss.public_share_assumed": P(public_share_assumed, "比", "仮置き", "本報告書（第3段階で社会保障費用統計 集計表2に置き換える）",
                                     "制度ごとの給付費のうち公費の割合（仮の値）"),
        "ss.public_share_scale": P(public_scale, "倍", "較正", "S1-13・S1-14",
                                   "仮の公費割合で計算した公費の合計を、第14表の公費負担（国庫負担＋他の公費負担）に合わせる倍率"),
        "ss.age_weights": P(age_weights, "相対値", "仮置き", "本報告書（第3段階で国民医療費・介護給付費の年齢別の値に置き換える）",
                            "制度ごとの1人あたり費用の年齢区分間の比"),
        "ss.unit_growth_rule": P(unit_growth, "-", "公表値", CIT["ss_unit_growth"],
                                 "単価の伸び。medical_mix＝(賃金+物価)/2＋上乗せ、care_mix＝0.65×賃金＋0.35×物価、cpi＝物価"),
        "ss.medical_extra_growth": P(0.007, "年率", "公表値", CIT["ss_medical_extra"], "医療の単価の上乗せ分"),
        "ss.high_growth_extra": P(0.01, "年率", "仮置き", "本報告書（画面の試作用）",
                                  "「医療・介護の費用の伸び」で「高め」を選んだときに、医療と介護の単価に加える伸び"),
        # 利払い・残高
        "debt.average_maturity_years": P(maturity, "年", "公表値", CIT["debt_maturity"],
                                         "平均残存期間。毎年 1/M ＋ 残高の増加分 が新発債の金利で借り換わる"),
        "debt.average_rate_base": P(eff, "年率", "公表値", "政府試算 計数表「実効金利」（0.1%刻み）", "起点の年度の実効金利（利払費/前年度末残高）"),
        "debt.new_issue_spread_vs_long_rate": P(0.0, "年率", "仮置き", "本報告書", "新発債の平均金利－名目長期金利"),
        "debt.new_issue_rate_floor": P(0.0, "年率", "仮置き", "依頼（第1段階の仕上げ A-2）",
                                       "新発債の金利の下限（国債・地方債とも）。下限が効いた年は結果の rate_floor_binding に1を記録する"),
        "bridge.gdp_ratio": P(bridge / gdp, "比", "較正", "計数表（起点の年度）",
                              "起点の年度のつなぎ項目（SNAベースのPB－制度ベースのPB、国・地方の合計）の対GDP比（参考）。"
                              "将来の計算では、接続期間は政府試算の値。その後は「その他収入＋つなぎ項目」の純額を"
                              "接続の最終年度の対GDP比で一定とし、その他収入との差をつなぎ項目とする（決定N3を修正）"),
        # 期間
        "years.base_year": P(by, "年度", "公表値", "config.toml", "起点の年度"),
        "years.horizon": P(cfg["horizon"], "年度", "公表値", "config.toml", "推計の終了年度"),
        "years.user_shift_start": P(cfg["options"]["user_shift_start"], "年度", "仮置き", "設計書6章", "利用者の前提変更を効かせ始める年度"),
        "years.consumption_tax_change_start": P(cfg["options"]["consumption_tax_change_start"], "年度", "仮置き", "設計書6章", "消費税率の変更を効かせ始める年度"),
        **split_params,
    }
    return base, params


# ------------------------------------------------------------------ 第2段階：国と地方への分け方
# 社会保障費用統計 集計表2 の制度を、第1段階の5つの制度区分に対応させる（制度名の先頭の番号・記号で指定）。
# 家族とその他は、集計表2の「社会福祉」に両方が入っているため、まとめて1つの負担率にする
DETAIL_ANY: list = []      # build_split に詳細計数表の全年度を渡すための入れ物（較正の実行中だけ使う）
SS_SCHEME_MAP = {
    "medical": ("(A)", "(B)", "2.", "3.", "26."),
    "care": ("4.",),
    "pension": ("5.", "6.", "7.", "8.", "9.", "10.", "11.", "12.", "13.", "17.", "18.", "19.", "20.", "21.", "22.",
                "23.", "24.", "25.", "30."),
    "family_other": ("14.", "15.", "16.", "27.", "28.", "29.", "他の社会保障制度"),
}


def build_split(cfg, CIT, sources, by, gdp, d, macro_any, tax_lines, ss_levels, oe_lines, gfs, pb_inst, bridge):
    """起点の年度の国と地方の内訳と、その係数（params）を作る。合計（第1段階の値）は変えない。"""
    p_c, rc = find_raw(cfg, "manual", "soumu_chizai_plan"); sources.append(rc)
    rows = read_manual_csv(p_c)
    MV = {}
    for r in rows:
        MV.setdefault(r["key"], {})[int(r["fiscal_year"])] = float(r["value_oku"]) * OKU
    p_s2, rs2 = find_raw(cfg, "S3-06"); sources.append(rs2)
    sy = read_ipss_syukei2(p_s2)
    for sid in ("S2-06", "S2-07", "S2-08", "S2-09", "S2-10", "S2-12", "S2-16"):
        sources.append(find_raw(cfg, sid)[1])

    def one(key, year=None):
        v = MV[key]
        if year is None:
            if len(v) != 1:
                raise KeyError(f"{key} は複数年ある")
            return next(iter(v.values()))
        return v[year]

    # --- 社会保障の国の実効負担率（集計表2）
    def scheme_sum(prefixes, col):
        tot = 0.0
        for name, vals in sy.items():
            if any(name.startswith(pf) for pf in prefixes) and not name.startswith("地方単独"):
                tot += vals[col]
        return tot * 1e-6          # 百万円 → 兆円
    nat_total = sy["総計"]["国庫負担"] * 1e-6
    loc_total = sy["総計"]["他の公費負担"] * 1e-6
    theta_raw = {}
    for grp, pf in SS_SCHEME_MAP.items():
        n_, l_ = scheme_sum(pf, "国庫負担"), scheme_sum(pf, "他の公費負担")
        theta_raw[grp] = n_ / (n_ + l_)
    mapped_n = sum(scheme_sum(pf, "国庫負担") for pf in SS_SCHEME_MAP.values())
    mapped_l = sum(scheme_sum(pf, "他の公費負担") for pf in SS_SCHEME_MAP.values())
    if abs(mapped_n - nat_total) > 1e-3 or abs(mapped_l - loc_total) > 1e-3:
        raise ValueError(f"集計表2の制度の対応に漏れがある: {mapped_n} vs {nat_total}, {mapped_l} vs {loc_total}")
    theta0 = {"pension": theta_raw["pension"], "care": theta_raw["care"], "medical": theta_raw["medical"],
              "family": theta_raw["family_other"], "other": theta_raw["family_other"]}
    ss_total = sum(ss_levels.values())
    # 第1段階の制度別の公費（仮の割合で作ったもの）に負担率を掛けた国の合計が、集計表2の国庫負担に合うよう、
    # 地方の負担の割合（1－負担率）に同じ倍率を掛ける
    loc0 = sum((1 - theta0[p]) * ss_levels[p] for p in ss_levels)
    k_loc = (ss_total - nat_total * ss_total / (nat_total + loc_total)) / loc0
    theta = {p: 1 - (1 - theta0[p]) * k_loc for p in ss_levels}
    ss_n = sum(theta[p] * ss_levels[p] for p in ss_levels)
    ss_l = ss_total - ss_n

    # --- 地方の普通会計（起点の年度の決算）
    R_L = d["local/税収等"]
    pb_l_ord = d["local/普通会計における基礎的財政収支"]
    X_L = R_L - pb_l_ord
    T_L = sum(v["level"] for v in tax_lines.values() if v["sector"] == "local")
    T_N = sum(v["level"] for v in tax_lines.values() if v["sector"] == "national")
    K = one("settle.kofuzei", by)
    SP = one("settle.special_grant", by)
    SUB = one("settle.subsidy", by)
    O_L = R_L - T_L - K - SP - SUB
    plan_year = max(MV["plan.subsidy_total"])
    sub_ss_share = one("plan.subsidy_ss", plan_year) / one("plan.subsidy_total", plan_year)
    SUB_ss = sub_ss_share * SUB
    SUB_oe = SUB - SUB_ss
    sub_progs = ["family", "other"]
    sub_ss_ratio = SUB_ss / sum(theta[p] * ss_levels[p] for p in sub_progs)
    OEL = X_L - ss_l - SUB_ss - O_L           # その他の歳出のうち地方の分（その他の収入を差し引いた純額）
    sub_oe_ratio = SUB_oe / OEL
    pers_l = gfs["地方政府"]["21雇用者報酬"] * BILLION
    pers_share = pers_l / oe_lines["personnel"]
    np_share = (OEL - pers_l) / oe_lines["nonpersonnel"]
    if not (0 < np_share < 1 and 0 < pers_share < 1):
        raise ValueError(f"地方の歳出の割合が範囲外: {pers_share} {np_share}")

    # --- 交付税の原資
    rates = {"income": 0.331, "corporate": 0.331, "liquor": 0.50, "consumption": 0.195, "local_corporate": 1.0}
    bud = {k: one(f"mof.budget.{k}", plan_year) for k in ("income", "corporate", "liquor", "consumption", "total")}
    liquor_share = bud["liquor"] / (bud["total"] - bud["income"] - bud["corporate"] - bud["consumption"])
    lct_ratio = one("kofu.local_corporate_tax", plan_year) / one("kofu.base.corporate", plan_year)
    stat_check = (rates["income"] * one("kofu.base.income", plan_year) + rates["corporate"] * one("kofu.base.corporate", plan_year)
                  + rates["liquor"] * one("kofu.base.liquor", plan_year) + rates["consumption"] * one("kofu.base.consumption", plan_year))
    lv = {k: v["level"] for k, v in tax_lines.items()}

    def kofu_parts(tx):
        stat = (rates["income"] * tx["income_national"] + rates["corporate"] * tx["corporate_national"]
                + rates["liquor"] * liquor_share * tx["other_national"] + rates["consumption"] * tx["consumption_national"])
        return stat, rates["local_corporate"] * lct_ratio * tx["corporate_national"]
    st_b, lct_b = kofu_parts(lv)
    adj_table = {by: K - st_b - lct_b}
    for y in sorted(MV["kofu.total"]):
        adj_table[y] = one("kofu.total", y) - one("kofu.statutory_4taxes", y) - one("kofu.local_corporate_tax", y)
    bal_year = max(MV["tokkai.balance"])
    bal = one("tokkai.balance", bal_year)
    repay_rows = {y: v for y, v in MV["tokkai.repay"].items() if y > bal_year}
    if abs(sum(repay_rows.values()) - bal) > 1e-6:
        raise ValueError(f"交付税特会借入金の償還の合計が残高と合わない: {sum(repay_rows.values())} vs {bal}")
    sched = {str(y): v for y, v in sorted(repay_rows.items())}
    sched["default"] = 0.0
    # 令和8年度の算定基礎より後の交付税の加減算（償還・利子を除く）：地方交付税法 附則第四条の二と覚書
    law_adj = {}
    hz = cfg["horizon"]
    y_from = min(MV["law.kofu.add_from"])
    for y in range(y_from, hz + 1):
        law_adj[y] = MV["law.kofu.add_from"][y_from]
    for key in ("law.kofu.add_table", "law.kofu.deduct", "law.kofu.seisan", "oboegaki.kofu.add"):
        for y, v in MV[key].items():
            law_adj[y] = law_adj.get(y, 0.0) + v
    shisan_gdp = M(macro_any, "名目GDP")
    sp_year = max(MV["plan.special_grant"])
    sp_ratio = one("plan.special_grant", sp_year) / shisan_gdp[sp_year]

    # --- 参考：地方のつなぎ項目（SNAの地方PB－普通会計のPB）の過去10年（決算）の対GDP比
    hist_brl = []
    for y in range(by - 9, by + 1):
        dd = {k: v.get(y) for k, v in DETAIL_ANY[0].items()}
        hist_brl.append({"year": y, "bridge_local": dd["nl/基礎的財政収支/地方"] - dd["local/普通会計における基礎的財政収支"],
                         "gdp_pct": 100 * (dd["nl/基礎的財政収支/地方"] - dd["local/普通会計における基礎的財政収支"])
                         / shisan_gdp[y]})
    brl_hist_mean = sum(r["gdp_pct"] for r in hist_brl) / len(hist_brl) / 100

    # --- 起点の年度の国と地方のPB
    pb_l_sna = d["nl/基礎的財政収支/地方"]
    br_l = pb_l_sna - pb_l_ord
    pb_n_inst = pb_inst - pb_l_ord
    nat_rev = T_N + d["ga/税収等/その他収入"]
    split = {
        "ss_national": ss_n, "ss_local": ss_l, "kofuzei": K, "special_grant": SP, "subsidy": SUB, "subsidy_ss": SUB_ss,
        "local_other_revenue": O_L, "local_other_exp": OEL, "local_other_exp_share_np": np_share,
        "local_revenue": R_L, "local_primary_exp": X_L, "pb_local_inst": pb_l_ord, "pb_national_inst": pb_n_inst,
        "national_revenue": nat_rev, "national_primary_exp": nat_rev - pb_n_inst,
        "bridge_local": br_l, "bridge_national": bridge - br_l, "tax_national": T_N, "tax_local": T_L,
        "checks": {
            "kofu_statutory_plan_recomputed": stat_check, "kofu_statutory_plan_published": one("kofu.statutory_4taxes", plan_year),
            "kofu_consumption_statutory_base_model": rates["consumption"] * lv["consumption_national"],
            "kofu_consumption_statutory_base_published": one("settle.kofu_consumption_statutory", by),
            "kofu_statutory_base_model": st_b, "kofu_local_corporate_base_model": lct_b,
            "ss_national_published": nat_total, "ss_local_published": loc_total,
            "ga_pb_published": d["ga/一般会計における基礎的財政収支"],
            "pb_national_sna_model": pb_n_inst + bridge - br_l, "pb_national_sna_published": d["nl/基礎的財政収支/国"],
            "pb_local_sna_model": pb_l_ord + br_l, "pb_local_sna_published": pb_l_sna,
            "ga_local_allocation_published": d["ga/歳出/地方交付税等"],
            "plan_shortfall_base_year": one("plan.shortfall", by),
            "plan_fill_base_year": {k: one(f"plan.fill.{k}", by) for k in ("zaitai_bond", "kofuzei", "rinzai_bond")},
            "settle_local_revenue_excl_bonds_reserves": one("settle.total", by) - one("settle.local_bond", by),
            "shisan_local_tax": d["local/税収等/税収"], "settle_local_tax_plus_joyo": one("settle.local_tax", by) + one("settle.joyo_tax", by),
            "bridge_local_history": hist_brl,
        },
    }
    src_ss = CIT["ss_burden"]
    params = {
        "tax.consumption_national_share": P(cfg["local_finance"]["consumption_national_share"], "比", "公表値", CIT["consumption_split"],
                                            "消費税の変更（税率の変更・政策による減収）のうち国の消費税の割合。残りは地方消費税"),
        "kofuzei.statutory_rates": P(rates, "比", "公表値", CIT["kofu_law"], "交付税の法定率（国税の税目ごと）"),
        "kofuzei.liquor_share_of_other_national": P(liquor_share, "比", "較正", "財務省「令和8年度租税及び印紙収入予算」（S2-06）",
                                                    "その他の国税のうち酒税の割合（予算額の比で一定）"),
        "kofuzei.local_corporate_tax_ratio": P(lct_ratio, "比", "較正", CIT["kofu_plan"],
                                               "地方法人税の収入額／法人税の収入額（令和8年度の見込額の比で一定）"),
        "kofuzei.adjust_table": P({str(k): v for k, v in sorted(adj_table.items())}, "兆円", "較正", CIT["kofu_plan"],
                                  "交付税の加減算（精算分、法定加算、交付税特会借入金の償還・利子、剰余金など）。"
                                  "地方交付税の総額 －（国税4税の法定率分＋地方法人税）。起点の年度は決算の交付税から求めた"),
        "kofuzei.tokkai_balance_start": P({"year": bal_year, "balance": bal}, "兆円", "公表値", CIT["kofu_tokkai"],
                                          "交付税特会借入金（地方負担分）の残高の起点"),
        "kofuzei.tokkai_repay_schedule": P(sched, "兆円", "公表値", CIT["kofu_tokkai_law"],
                                           "交付税特会借入金の元金償還。特別会計に関する法律 附則第四条の借入金の限度額の年度ごとの減少額"
                                           "（令和9年度0.8兆円、令和10年度0.9兆円、令和11〜30年度は毎年度1兆円）と、覚書の令和31年度の残額。"
                                           "利子は新発債の金利×残高【仮置き】。償還と利子は交付税の加減算として交付税を減らす"),
        "kofuzei.adjust_law_table": P({str(k): v for k, v in sorted(law_adj.items())}, "兆円", "公表値", CIT["kofu_law_adj"],
                                      "算定基礎の表（adjust_table）より後の年度の交付税の加減算のうち、償還と利子以外のもの。地方交付税法 附則第四条の二の加算（毎年度154億円、"
                                      "令和9〜18年度の表）・減額（令和9〜26年度）・精算（令和9〜18年度）と、令和8年度の覚書で加算することとしている額"
                                      "（令和12〜20年度）"),
        "local.special_grant_gdp_ratio": P(sp_ratio, "比", "仮置き", "総務省「令和8年度地方団体の歳入歳出総額の見込額」p.31–32",
                                           "地方特例交付金等の対GDP比（令和8年度の見込額で一定）"),
        "ss.national_share": P(theta, "比", "較正", src_ss + "。対応は calibrate.py の SS_SCHEME_MAP",
                               "制度ごとの社会保障の公費のうち国の負担の割合（実効負担率）。集計表2の制度別の国庫負担／（国庫負担＋他の公費負担）を、"
                               "第1段階の公費の制度別の金額に合わせて地方の割合に同じ倍率を掛けた（第3段階で細分化する前提の仮の値）"),
        "ss.national_share_unscaled": P(theta0, "比", "公表値", src_ss, "参考：集計表2の制度別の国の負担の割合（倍率を掛ける前）"),
        "ss.local_share_scale": P(k_loc, "倍", "較正", src_ss, "地方の負担の割合に掛けた倍率（1に近いことの確認用）"),
        "local.subsidy_ss_ratio": P(sub_ss_ratio, "比", "較正", CIT["local_settle"] + "、" + CIT["local_plan_subsidy"],
                                    "社会保障の国庫支出金（生活保護・児童手当・障害者自立支援など）／家族・その他の制度の国の負担。地方の歳入と歳出の両方に入る（素通り）"),
        "local.subsidy_ss_programs": P(sub_progs, "-", "仮置き", CIT["local_plan_subsidy"], "社会保障の国庫支出金が対応する制度区分"),
        "local.subsidy_oe_ratio": P(sub_oe_ratio, "比", "較正", CIT["local_settle"] + "、" + CIT["local_plan_subsidy"],
                                    "社会保障以外の国庫支出金（義務教育・公共事業など）／その他の歳出のうち地方の分"),
        "local.personnel_share": P(pers_share, "比", "較正", "S1-10 付表6(2) 21雇用者報酬（地方政府）",
                                   "その他の歳出の人件費のうち地方の割合"),
        "local.other_exp_share_np_base": P(np_share, "比", "較正", CIT["local_settle"] + "・政府試算 p.30",
                                           "その他の歳出の人件費以外のうち地方の割合（起点の年度）。接続期間は普通会計のPBを政府試算にそろえるよう"
                                           "毎年決め、その後は接続の最終年度の値で一定（結果の local_other_exp_share_np）"),
        "local.other_revenue_gdp_ratio": P(O_L / gdp, "比", "較正", CIT["local_settle"],
                                           "地方のその他の収入（使用料・手数料、諸収入など）の対GDP比（一定）。地方の歳出と相殺され、PBには効かない（表示用）"),
        "local.bridge_gdp_ratio_after_link": P(brl_hist_mean if cfg["local_finance"]["bridge_after_link"] == "history_mean" else None,
                                               "比", "較正", "政府試算の詳細計数表（実績の部分）。config.toml [local_finance] bridge_after_link",
                                               "地方のつなぎ項目（SNAの地方PB－普通会計のPB）の、接続期間の後の対GDP比。"
                                               "既定は過去10年（起点の年度まで、決算）の平均（第2段階で決定）。"
                                               "null のときは接続の最終年度の値で一定"),
        "local.bridge_history_mean_gdp_ratio": P(brl_hist_mean, "比", "較正", "政府試算の詳細計数表（実績の部分）",
                                                 "参考：地方のつなぎ項目の過去10年（起点の年度まで、決算）の対GDP比の平均。"
                                                 "local.bridge_gdp_ratio_after_link の候補（感度分析に使う）"),
        "local.guarantee_mode": P(cfg["local_finance"]["guarantee_mode"], "-", "仮置き", "設計書2.3節（決定D4）",
                                  "財源保障の方式。a＝国が補塡、a1＝折半（半分は臨時財政対策債）、b＝法定率で固定（不足は地方債）。"
                                  "財源不足は既定の前提での地方の不足額との差で測る"),
        "additional_spending.local_burden_ratio": P(cfg["shisan"]["additional_spending_local_burden_first_year_trillion"]
                                                    / cfg["shisan"]["additional_spending_first_year_trillion"],
                                                    "比", "公表値", CIT["local_add_burden"],
                                                    "追加財政支出に伴う地方負担の割合（1.3兆円／10兆円）。地方の歳出に入る"),
    }
    return split, params


def read_qe(cfg, sources):
    v = cfg["gdp_vintage"]
    out = {}
    for sid, key in (("S1-04", "nominal_gdp"), ("S1-05", "real_gdp"), ("S1-06", "deflator"), ("S1-07", "compensation")):
        p, r = find_raw(cfg, sid, v)
        sources.append(r)
        out[key] = {y: x * BILLION if key != "deflator" else x for y, x in read_qe_fy(p).items()}
    return out


def defense_baseline(cfg, macro_c):
    """政府試算の既定の線に含まれる防衛費（防衛力整備計画対象経費）の、計画の最終年度の額。

    計画の総額 －（計画の最終年度より前の各年度の補正後予算・当初予算）。転記は raw/soumu_chizai_plan/manual_chizai.csv。
    """
    p_c, _ = find_raw(cfg, "manual", "soumu_chizai_plan")
    MV = {}
    for r in read_manual_csv(p_c):
        MV.setdefault(r["key"], {})[int(r["fiscal_year"])] = float(r["value_oku"]) * OKU
    (anchor, total), = MV["shisan.defense.plan_total"].items()
    known = MV["shisan.defense.year"]
    first = min(known)
    if sorted(known) != list(range(first, anchor)):
        raise ValueError(f"防衛費の年度がそろっていない: {sorted(known)}")
    seibi = total - sum(known.values())
    # 補完的な取組：国家安全保障戦略の定義の経費のうち、内訳が公表されている最新の当初予算の年度の合計
    comp_keys = [k for k in MV if k.startswith("anpo.comp.")]
    comp_years = {y for k in comp_keys for y in MV[k]}
    if len(comp_years) != 1:
        raise ValueError(f"補完的な取組の年度がそろっていない: {comp_years}")
    (cy,) = comp_years
    comp = sum(MV[k][cy] for k in comp_keys)
    # 表示用：計画の最終年度の合計（既定のケースの物価・賃金で延ばす。年ごとの計算は engine が前提に応じて行う）
    w = NONPERSONNEL_WAGE_WEIGHT
    cpi, wage = M(macro_c, "消費者物価上昇率"), M(macro_c, "賃金上昇率")
    idx = 1.0
    for y in range(cy + 1, anchor + 1):
        idx *= 1 + (1 - w) * cpi[y] / 100 + w * wage[y] / 100
    total_disp = seibi + comp * idx
    gdp = M(macro_c, "名目GDP")[anchor]
    plan = {k.split(".")[-1]: MV[k][anchor] for k in MV if k.startswith("anpo.plan.")}
    return {
        "components": [
            {"name": "防衛力整備計画対象経費", "anchor_year": anchor, "anchor_trillion": round(seibi, 6), "kind": "較正",
             "derivation": "政府試算の想定（本体 p.37）：計画の総額 －（各年度の補正後予算・令和8年度予算）"},
            {"name": "補完的な取組（SACO・米軍再編の地元負担軽減分、海上保安庁・PKO等の関係省庁分、研究開発・公共インフラ整備・"
                     "サイバー安全保障・国際協力）", "anchor_year": cy, "anchor_trillion": round(comp, 6), "kind": "仮置き",
             "derivation": "内訳が公表されている最新の当初予算の合計（参議院調査室『立法と調査』481号 p.75の脚注）。政府試算は"
                           "これらを一般歳出として物価・賃金上昇率並みで延ばしているとみなす。令和8年度予算の総額は未公表"},
        ],
        "anchor_year": anchor, "anchor_trillion": round(total_disp, 6), "anchor_gdp_pct": round(100 * total_disp / gdp, 6),
        "anchor_seibi_trillion": round(seibi, 6), "anchor_complement_trillion": round(comp * idx, 6),
        "plan_first_year": first, "plan_total_trillion": total,
        "strategy_plan_trillion": plan, "strategy_gdp_year": cfg["security"]["strategy_gdp_year"],
        "strategy_plan_gdp_pct": round(100 * plan["total"] / gdp, 6),
    }


def national_tax_shares(cfg, by, sources):
    """接続期間の国税（一般会計）の税目の構成。決算（一般会計税収の推移）があればそれ、なければ予算（租税及び印紙収入予算）。"""
    le = cfg["link"]["end_year"]
    p_z, _ = find_raw(cfg, "S1-17")
    z = read_zeisyu(p_z)
    p_c, _ = find_raw(cfg, "manual", "soumu_chizai_plan")
    MV = {}
    for r in read_manual_csv(p_c):
        MV.setdefault(r["key"], {})[int(r["fiscal_year"])] = float(r["value_oku"])
    out = {}
    for y in range(by + 1, le + 1):
        if y in z and all(z[y].get(k) is not None for k in ("total", "income", "corporate", "consumption")):
            v = z[y]
        elif all(y in MV.get(f"mof.budget.{k}", {}) for k in ("total", "income", "corporate", "consumption")):
            v = {k: MV[f"mof.budget.{k}"][y] for k in ("total", "income", "corporate", "consumption")}
        else:
            continue
        out[y] = {"income_national": v["income"] / v["total"], "corporate_national": v["corporate"] / v["total"],
                  "consumption_national": v["consumption"] / v["total"],
                  "other_national": (v["total"] - v["income"] - v["corporate"] - v["consumption"]) / v["total"]}
    return out


def run(out_dir: Path | None = None, model_dir: Path = MODEL_DIR) -> Path:
    cfg = load_config(model_dir)
    out = out_dir or build_dir(cfg, model_dir)
    by, hz = cfg["base_year"], cfg["horizon"]
    le = cfg["link"]["end_year"]
    if not (by < le < hz):
        raise ValueError("link.end_year は base_year と horizon の間に置く")
    for k in ("user_shift_start", "consumption_tax_change_start"):
        if cfg["options"][k] <= le:
            raise ValueError(f"options.{k} は link.end_year より後に置く（接続期間に利用者の前提を効かせないため）")
    sources: list[dict] = []
    qe = read_qe(cfg, sources)
    macro, detail = read_shisan(cfg, sources)
    first_case = next(iter(cfg["shisan"]["cases"]))
    base, params = build_base_and_params(cfg, detail[first_case], macro[first_case], qe, sources)
    demo = build_demography(cfg, sources)

    # 起点の年度の値が全ケースで同じであることを確かめる（政府試算の約束）
    for c in cfg["shisan"]["cases"]:
        for k in ("nl/基礎的財政収支", "nl/公債等残高", "ga/税収等/税収", "local/税収等/税収"):
            if detail[c][k][by] != detail[first_case][k][by]:
                raise ValueError(f"起点の年度の値がケースで異なる: {c} {k}")

    # 政策の表：engine/python/data/policies_catalog.json を写す（raw に依存しないが、同じ入力から同じ build/）
    catalog_src = Path(__file__).resolve().parent / "data" / "policies_catalog.json"
    catalog = json.loads(catalog_src.read_text(encoding="utf-8"))
    # 開始年度のプレースホルダを較正結果で埋める（画面・engine がそのまま使えるように）
    starts = {"additional_spending_start": cfg["shisan"]["additional_spending_start"],
              "user_shift_start": cfg["options"]["user_shift_start"]}
    for pol in catalog["policies"]:
        key = pol["timing"].get("start_year_key")
        if pol["timing"].get("start_year") is None and key in starts:
            pol["timing"]["start_year"] = starts[key]
        if pol["effect"]["type"] == "gdp_path_above_baseline":
            pol["effect"]["baseline"].update(defense_baseline(cfg, macro[cfg["shisan"]["default_case"]]))
            for sid, part in (("S2-18", "20.pdf"), ("S2-19", ""), ("S2-20", "")):
                # S2-20（参議院PDF）は公開配布しない。無いときは検証を飛ばし、台帳の行だけ残す
                _path, row = find_raw(cfg, sid, part, allow_missing=(sid == "S2-20"))
                sources.append(row)
    (out / "policies").mkdir(parents=True, exist_ok=True)
    write_json(out / "policies" / "policies.json", catalog)

    write_json(out / "params.json", params)
    write_json(out / "base_year.json", base)
    write_json(out / "demography.json", demo)
    years_out = list(range(by + 1, hz + 1))
    nat_tax_shares = national_tax_shares(cfg, by, sources)
    for c in cfg["shisan"]["cases"]:
        end = max(y for y, v in M(macro[c], "名目GDP").items() if v is not None)
        tg = build_targets(cfg, c, macro[c], detail[c], list(range(by, end + 1)))
        sc = build_scenario(cfg, c, macro[c], qe, years_out, tg, base, nat_tax_shares)
        write_json(out / "scenarios" / f"{cfg['shisan_vintage']}_{c}.json", sc)
        write_json(out / "targets" / f"{cfg['shisan_vintage']}_{c}.json", tg)

    CIT2 = tomllib.loads((model_dir / "citations.toml").read_text(encoding="utf-8"))
    uniq = {}
    for r in sources:
        uniq[r["path"]] = {"id": r["id"], "sha256": r["sha256"], "url": r["url"], "note": r.get("note", "")}
    write_json(out / "build_info.json", {
        "config": {k: cfg[k] for k in ("base_year", "horizon", "gdp_vintage", "shisan_vintage")},
        "cases": [{"key": c, "label": v["label"]} for c, v in cfg["shisan"]["cases"].items()],
        "default_case": cfg["shisan"]["default_case"],
        "web_start_case": cfg["shisan"]["web_start_case"],
        "web_compare_case": cfg["shisan"]["web_compare_case"],
        "link_end_year": cfg["link"]["end_year"],
        "user_shift_start": cfg["options"]["user_shift_start"],
        "additional_spending_start": cfg["shisan"]["additional_spending_start"],
        "policies_path": "policies/policies.json",
        "labels": {k: CIT2[f"web_{k}"] for k in ("shisan", "gdp", "population", "base_year", "attribution")},
        "inputs": uniq,
        "license": "加工データ：CC BY 4.0。出典の各資料は公共データ利用規約（第1.0版）による。本データは中長期試算に準拠した独自推計の入力であり、政府が作成したものではない（作成者の名義は未定：決定N7）。",
    })
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=None)
    a = ap.parse_args()
    print("build:", run(a.out))
    sys.exit(0)
