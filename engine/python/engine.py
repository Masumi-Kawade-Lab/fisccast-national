"""将来の計算（参照実装）。第2段階：国と地方に分ける。

    project(params, base, demography, scenario, options) -> results

純粋な関数：ファイルの入出力、グローバル変数の書き換え、乱数を使わない。入力の辞書も書き換えない。
年の数字はコードに書かず、params（config.toml 由来）と scenario から受け取る。
標準ライブラリ（math、copy）と policy.py だけを使う（画面では Pyodide でそのまま動かすため）。

期間
  起点の年度            実績（base の値）
  接続期間              税収（国・地方それぞれ）・その他収入・社会保障・その他の歳出・つなぎ項目・追加財政支出・
                        国と地方の残高・地方のPB（普通会計とSNA）を政府試算の値にそろえる。内訳（税目・制度・人件費）は
                        規則で延ばしてから合計に合わせて同じ倍率でそろえる。利用者の前提は効かない。
                        接続期間の例外        「追加財政支出を含めない」および「政策」は開始年度（接続期間内）から効く。
                        このときも接続のための調整（国の調整項目、地方の歳出の割合、地方債の発行）は既定の前提で
                        求めた値を使い、PBの変化が残高に表れるようにする
  接続期間の後          接続の最終年度の水準から規則で延ばす

国・地方の合計（第1段階と同じ）
  制度ベースのPB = 税収 ＋ その他収入 － 社会保障（公費） － その他の歳出（人件費＋それ以外） － 追加財政支出（国＋地方負担）
  PB             = 制度ベースのPB ＋ つなぎ項目
                   （接続期間の後は「その他収入＋つなぎ項目」の純額を接続の最終年度の対GDP比で一定）

国と地方への分け方（第2段階。合計は変えずに内訳を分ける）
  税収           税目ごとに国・地方。消費税の変更（税率・政策）は国7.8：地方2.2で分ける
  交付税の原資   法定率（所得税・法人税33.1%、酒税50%、消費税19.5%、地方法人税全額）× 国税 ＋ 加減算（年次の表）
  社会保障       制度ごとの公費を、国の実効負担率で国と地方に分ける
  地方の歳出     社会保障の地方負担 ＋ 社会保障の国庫支出金（素通り）＋ その他の歳出のうち地方の分
                 ＋ 追加財政支出に伴う地方負担
  地方の制度ベースのPB（普通会計） = 地方税 ＋ 交付税 ＋ 特例交付金 ＋ 国庫支出金 ＋ その他の収入 － 地方の歳出
  国の制度ベースのPB = 合計の制度ベースのPB － 地方の制度ベースのPB（国から地方への移転は国の支出・地方の収入の両方に入る）
  地方のPB（SNA）= 地方の制度ベースのPB ＋ 地方のつなぎ項目。国のPB（SNA）＝ PB － 地方のPB（SNA）

財源保障の方式（guarantee_mode）
  財源不足 S は、既定の前提（政府試算の前提・政策なし）で計算した地方の収支を基準に測る：
     S = 地方の不足額（このときの前提）－ 地方の不足額（既定の前提）      （負は余剰）
     地方の不足額 = 地方の歳出 －（地方税 ＋ 交付税の原資 ＋ 特例交付金 ＋ 国庫支出金 ＋ その他の収入）
  (a)  国が補塡：交付税 ＝ 原資 ＋ S（不足も余剰も国が引き受ける）。補塡後の財源不足は0
  (a1) 折半    ：交付税 ＝ 原資 ＋ S/2、残りの S/2 は地方の臨時財政対策債。補塡後の財源不足は0
  (b)  法定率で固定：交付税 ＝ 原資。S は地方の赤字として残り、地方債の発行が S だけ増える（余剰なら減る）
  既定の前提では S＝0 なので、3つの方式の結果は同じ。前提や政策を変えたときの国と地方への配分が変わる

国の残高
  利払費 = 平均金利 × 前年度末残高、平均金利は平均残存期間 M で新発債の金利に近づく
  新発債の金利には下限（0%）を置き、下限が効いた年を rate_floor_binding に記録する
  残高   = 前年度末残高 ＋ 利払費 － 国の制度ベースのPB ＋ 調整項目
  接続期間は政府試算の残高にそろえ、その差を調整項目（接続のための調整）として明示する

地方の残高（20年元利均等、据置あり）
  既発分は毎年一定の割合で元金を償還。新規分は発行年度ごとに元利均等で償還
  発行額 = 接続期間は「政府試算の残高の増加 ＋ 元金償還」、その後は接続の最終年度の額からその他の歳出と同率。
           これに財源保障の方式による追加の発行（(a1)の臨時財政対策債、(b)の赤字）を加える
  地方の基金等への積立て = 地方の財政収支 ＋ 地方の残高の増加（黒字のうち債務の返済に回らない分）
"""
from __future__ import annotations

import math
from copy import deepcopy

import policy as policy_mod

DEFAULT_OPTIONS = {
    "include_additional_spending": None,   # None なら params の既定
    "real_growth_shift": 0.0,              # 実質成長率の平行移動（小数。0.01 = 1%pt）
    "inflation_shift": 0.0,                # 物価上昇率（デフレーター・CPI・賃金）の平行移動
    "rate_growth_gap_shift": 0.0,          # 金利と成長率の差の平行移動
    "consumption_tax_rate": None,          # 消費税率（%）。None なら起点の税率のまま
    "medical_extra_growth": None,          # 医療の単価の上乗せ分。None なら params の値
    "ss_growth_mode": None,                # 医療・介護の単価の伸び方：'price'（物価並み）/'default'（政府推計の仮定）/'high'（高め）
    "compensation_rule": None,             # 'gdp_share' / 'wage_x_pop15_64'。None なら params
    "national_sfa_gdp_ratio": None,        # 接続期間の後の国の調整項目の対GDP比。None なら params
    "guarantee_mode": None,                # 財源保障の方式 'a'（国が補塡）/'a1'（折半）/'b'（法定率で固定）。None なら params
    "policies": None,                      # 選んだ政策の一覧 [{id, ...controls}]。None／[] なら政策なし
    "policy_catalog": None,                # 政策の定義（build/policies/policies.json）。policies を使うとき必須
}
# 接続期間に効く利用者の前提（開始年度から効く。接続のための調整は既定の前提で求める）
LINK_EXCEPTIONS = ("include_additional_spending", "policies")
# 基準の計算（既定の前提）と比べなくてよい項目：方式は既定の前提では結果を変えない。政策の定義は政策がなければ使わない
_NOT_ASSUMPTIONS = ("guarantee_mode", "policy_catalog")
GUARANTEE_MODES = ("a", "a1", "b")

SERIES = [
    "nominal_gdp", "nominal_growth", "real_growth", "deflator_growth", "cpi_growth", "wage_growth", "compensation",
    "tax_total", "tax_income", "tax_corporate", "tax_consumption", "tax_other", "non_tax_revenue",
    "ss_total", "other_exp", "other_exp_personnel", "other_exp_nonpersonnel", "additional_spending",
    "primary_exp", "revenue_total", "expenditure_total", "pb_institutional", "bridge", "pb", "pb_national", "pb_local",
    "new_issue_rate", "gross_interest", "received_interest", "net_interest", "fb", "effective_rate",
    "debt", "debt_national", "debt_local", "average_rate_national", "average_rate_local",
    "gross_interest_national", "gross_interest_local", "received_interest_national", "received_interest_local",
    "sfa_national", "fb_national", "fb_local", "local_issuance", "local_principal", "local_fund_accumulation",
    "local_fund_cumulative", "pb_gdp_pct", "debt_gdp_pct", "fb_gdp_pct", "debt_national_gdp_pct", "debt_local_gdp_pct",
    "new_issue_rate_unfloored", "rate_floor_binding", "non_tax_revenue_and_bridge",
    "debt_change_pct", "debt_change_pb", "debt_change_rate_growth", "debt_change_other", "debt_change_policy",
    "policy_revenue_delta", "policy_spend_delta", "policy_pb_delta",
    # ---- 第2段階：国と地方
    "tax_national", "tax_local", "kofu_statutory", "kofu_local_corporate", "kofu_adjust", "kofu_pool",
    "kofu_fill", "kofuzei", "special_grant", "subsidy", "subsidy_ss", "transfer_to_local",
    "ss_national", "ss_local", "local_other_exp", "local_other_exp_share_np", "local_additional_burden",
    "local_revenue_inst", "local_primary_exp_inst", "national_revenue_inst", "national_primary_exp_inst",
    "pb_national_inst", "pb_local_inst", "bridge_national", "bridge_local",
    "local_gap", "local_shortfall", "local_shortfall_after", "local_extra_bonds", "local_extra_bonds_cumulative",
    "tokkai_balance", "pb_national_gdp_pct", "pb_local_gdp_pct",
    "debt_change_national_pct", "debt_change_national_pb", "debt_change_national_rate_growth", "debt_change_national_other",
    "debt_change_local_pct", "debt_change_local_pb", "debt_change_local_rate_growth", "debt_change_local_other",
]


def _v(params, key):
    return params[key]["value"]


def _annuity_payment(amount: float, rate: float, n: int) -> float:
    if n <= 0:
        return amount
    if abs(rate) < 1e-12:
        return amount / n
    return amount * rate * (1 + rate) ** n / ((1 + rate) ** n - 1)


def _needs_reference(opt: dict) -> bool:
    """既定の前提と違う前提があるか（あれば、基準の計算を1回行う）。"""
    for k, dv in DEFAULT_OPTIONS.items():
        if k in _NOT_ASSUMPTIONS:
            continue
        v = opt.get(k)
        if k == "policies":
            if v:
                return True
        elif v != dv:
            return True
    return False


def project(params: dict, base: dict, demography: dict, scenario: dict, options: dict | None = None) -> dict:
    opt = {**DEFAULT_OPTIONS, **(options or {})}
    unknown = set(opt) - set(DEFAULT_OPTIONS)
    if unknown:
        raise KeyError(f"未知の options: {unknown}")
    if opt.get("policies") and not opt.get("policy_catalog"):
        raise ValueError("policies を使うときは policy_catalog が必要")
    mode = opt["guarantee_mode"] or _v(params, "local.guarantee_mode")
    if mode not in GUARANTEE_MODES:
        raise ValueError(f"guarantee_mode は {GUARANTEE_MODES} のいずれか: {mode}")
    ref = None
    if _needs_reference(opt):
        # 基準の計算（既定の前提）。接続のための調整と、財源不足を測る基準（地方の不足額）をここから取る
        r0 = _project(params, base, demography, scenario, dict(DEFAULT_OPTIONS), None, "a")
        s0 = r0["series"]
        ref = {k: s0[k] for k in ("sfa_national", "local_other_exp_share_np", "local_gap")}
    return _project(params, base, demography, scenario, opt, ref, mode)


def _project(params, base, demography, scenario, opt, ref, mode):
    params = deepcopy(params)
    by = _v(params, "years.base_year")
    link_end = _v(params, "link.end_year")
    shift_start = _v(params, "years.user_shift_start")
    vat_start = _v(params, "years.consumption_tax_change_start")
    if shift_start <= link_end or vat_start <= link_end:
        raise ValueError("利用者の前提を効かせ始める年度が接続期間に入っている")
    include_add = _v(params, "additional_spending.include") if opt["include_additional_spending"] is None else opt["include_additional_spending"]
    med_default = _v(params, "ss.medical_extra_growth")
    med_extra = med_default if opt["medical_extra_growth"] is None else opt["medical_extra_growth"]
    comp_rule = _v(params, "compensation_rule") if opt["compensation_rule"] is None else opt["compensation_rule"]
    ss_mode = opt["ss_growth_mode"] or "default"
    if ss_mode not in ("price", "default", "high"):
        raise ValueError(ss_mode)
    high_extra = _v(params, "ss.high_growth_extra")
    vat_base = _v(params, "tax.consumption_rate_base")
    vat_new = vat_base if opt["consumption_tax_rate"] is None else float(opt["consumption_tax_rate"])
    vat_nat_share = _v(params, "tax.consumption_national_share")
    np_wage_w = _v(params, "other_exp.nonpersonnel_wage_weight")
    M = _v(params, "debt.average_maturity_years")
    spread_new = _v(params, "debt.new_issue_spread_vs_long_rate")
    rate_floor = _v(params, "debt.new_issue_rate_floor")
    sfa_n_ratio = _v(params, "national.sfa_gdp_ratio") if opt["national_sfa_gdp_ratio"] is None else opt["national_sfa_gdp_ratio"]
    recv_n_ratio = _v(params, "national.received_interest_gdp_ratio")
    recv_l_ratio = _v(params, "local.received_interest_gdp_ratio")
    ntr_el = _v(params, "non_tax_revenue.gdp_elasticity")
    lines = _v(params, "tax.lines")
    elast = {k: _v(params, f"tax.{k}.elasticity") for k in lines}
    age_w = _v(params, "ss.age_weights")
    unit_rule = _v(params, "ss.unit_growth_rule")
    rho_exist = _v(params, "local.existing_repayment_rate")
    r_exist = _v(params, "local.existing_rate")
    term = int(_v(params, "local.term_years"))
    grace = int(_v(params, "local.grace_years"))
    l_prem = _v(params, "local.new_issue_premium")
    # ---- 第2段階の係数
    kofu_rates = _v(params, "kofuzei.statutory_rates")
    liquor_share = _v(params, "kofuzei.liquor_share_of_other_national")
    lct_ratio = _v(params, "kofuzei.local_corporate_tax_ratio")
    kofu_adj_table = {int(y): v for y, v in _v(params, "kofuzei.adjust_table").items()}
    kofu_law_table = {int(y): v for y, v in _v(params, "kofuzei.adjust_law_table").items()}
    tokkai_sched = {(y if y == "default" else int(y)): v for y, v in _v(params, "kofuzei.tokkai_repay_schedule").items()}
    tokkai_start = _v(params, "kofuzei.tokkai_balance_start")
    sp_ratio = _v(params, "local.special_grant_gdp_ratio")
    theta = _v(params, "ss.national_share")
    sub_ss_ratio = _v(params, "local.subsidy_ss_ratio")
    sub_ss_programs = _v(params, "local.subsidy_ss_programs")
    sub_oe_ratio = _v(params, "local.subsidy_oe_ratio")
    loc_pers_share = _v(params, "local.personnel_share")
    ol_ratio = _v(params, "local.other_revenue_gdp_ratio")
    add_l_ratio = _v(params, "additional_spending.local_burden_ratio")
    brl_fixed = _v(params, "local.bridge_gdp_ratio_after_link")      # None なら接続の最終年度の値
    add_cfg = scenario["additional_spending"]
    timing_defaults = {
        "additional_spending_start": add_cfg["start"],
        "user_shift_start": shift_start,
        "link_end_year": link_end,
        "base_year": by,
    }
    active_policies = policy_mod.resolve_active(
        opt["policy_catalog"] or {"policies": []}, opt.get("policies"), timing_defaults)

    years_s = scenario["years"]
    if years_s[0] != by + 1:
        raise ValueError("scenario の最初の年が起点の翌年度でない")
    sc = scenario["series"]
    link = scenario["link"]
    if link["end_year"] != link_end:
        raise ValueError("scenario と params の接続の最終年度が違う")
    lv = link["values"]
    li = {y: k for k, y in enumerate(link["years"])}
    groups, demo_years = demography["groups"], demography["years"]

    def pop(g, y):
        return groups[g][demo_years.index(y)]

    years = [by] + list(years_s)
    n = len(years)
    out = {k: [float("nan")] * n for k in SERIES}
    out["ss_programs"] = {p: [0.0] * n for p in base["ss_programs"]}
    out["tax_lines"] = {k: [0.0] * n for k in lines}

    nat_keys = [k for k, ln in lines.items() if ln["sector"] == "national"]
    loc_keys = [k for k, ln in lines.items() if ln["sector"] == "local"]

    # ---- 状態
    Y = base["nominal_gdp"]
    comp = base["compensation"]
    tax = dict(base["tax_lines"])
    ntr = base["non_tax_revenue"]
    ss = dict(base["ss_programs"])
    oe = dict(base["other_exp_lines"])
    add = 0.0
    unit = {p: 1.0 for p in ss}
    demo0 = {p: sum(age_w[p][g] * pop(g, by) for g in age_w[p]) for p in ss}
    nat, loc = base["national"], base["local"]
    split = base["split"]
    Dn_prev, Dn = nat["debt_prev"], nat["debt"]
    rbar_n = nat["average_rate"]
    E = loc["debt"]                  # 地方の既発分の残高
    vintages = []                    # 新規の地方債：[発行年度, 年間の返済額, 金利, 残高]
    issuance = loc["issuance"]
    rule_issuance = None
    pb_local_ratio = None           # 接続の最終年度の地方のつなぎ項目の対GDP比
    net_ratio = None
    np_share = split["local_other_exp_share_np"]
    fund_cum = 0.0
    extra_cum = 0.0
    pw_hist = {by: 1.0}
    tokkai = None

    def cat_sum(tx, cat):
        return sum(v for k, v in tx.items() if lines[k]["category"] == cat)

    def put(i, **kv):
        for k, v in kv.items():
            out[k][i] = v

    def kofu_parts(tx):
        """交付税の法定率分（国税4税）と地方法人税（国税の税目から求める）。"""
        stat = (kofu_rates["income"] * tx["income_national"] + kofu_rates["corporate"] * tx["corporate_national"]
                + kofu_rates["liquor"] * liquor_share * tx["other_national"]
                + kofu_rates["consumption"] * tx["consumption_national"])
        lct = kofu_rates["local_corporate"] * lct_ratio * tx["corporate_national"]
        return stat, lct

    # ---- 起点の年度（実績）
    st0, lct0 = kofu_parts(tax)
    put(0, nominal_gdp=Y, compensation=comp, tax_total=sum(tax.values()),
        tax_income=cat_sum(tax, "所得課税"), tax_corporate=cat_sum(tax, "法人課税"),
        tax_consumption=cat_sum(tax, "消費課税"), tax_other=cat_sum(tax, "その他"), non_tax_revenue=ntr,
        ss_total=sum(ss.values()), other_exp=sum(oe.values()), other_exp_personnel=oe["personnel"],
        other_exp_nonpersonnel=oe["nonpersonnel"], additional_spending=0.0,
        primary_exp=sum(ss.values()) + sum(oe.values()), revenue_total=sum(tax.values()) + ntr,
        expenditure_total=sum(ss.values()) + sum(oe.values()),
        pb_institutional=base["pb_institutional"], bridge=base["bridge"], pb=base["pb"],
        pb_national=nat["pb"], pb_local=loc["pb"],
        gross_interest=base["gross_interest"], received_interest=base["received_interest"],
        net_interest=base["net_interest"], fb=base["fb"], effective_rate=base["gross_interest"] / (Dn_prev + loc["debt_prev"]),
        debt=Dn + E, debt_national=Dn, debt_local=E, average_rate_national=rbar_n, average_rate_local=loc["average_rate"],
        gross_interest_national=nat["gross_interest"], gross_interest_local=loc["gross_interest"],
        received_interest_national=nat["received_interest"], received_interest_local=loc["received_interest"],
        sfa_national=nat["sfa"] - base["bridge"], fb_national=nat["pb"] - nat["gross_interest"] + nat["received_interest"],
        fb_local=loc["fb"], local_issuance=loc["issuance"], local_principal=loc["principal"],
        local_fund_accumulation=loc["fund_accumulation"], local_fund_cumulative=0.0,
        policy_revenue_delta=0.0, policy_spend_delta=0.0, policy_pb_delta=0.0,
        tax_national=sum(tax[k] for k in nat_keys), tax_local=sum(tax[k] for k in loc_keys),
        kofu_statutory=st0, kofu_local_corporate=lct0, kofu_adjust=split["kofuzei"] - st0 - lct0,
        kofu_pool=split["kofuzei"], kofu_fill=0.0, kofuzei=split["kofuzei"], special_grant=split["special_grant"],
        subsidy=split["subsidy"], subsidy_ss=split["subsidy_ss"],
        transfer_to_local=split["kofuzei"] + split["special_grant"] + split["subsidy"],
        ss_national=split["ss_national"], ss_local=split["ss_local"], local_other_exp=split["local_other_exp"],
        local_other_exp_share_np=np_share, local_additional_burden=0.0,
        local_revenue_inst=split["local_revenue"], local_primary_exp_inst=split["local_primary_exp"],
        national_revenue_inst=split["national_revenue"], national_primary_exp_inst=split["national_primary_exp"],
        pb_national_inst=split["pb_national_inst"], pb_local_inst=split["pb_local_inst"],
        bridge_national=split["bridge_national"], bridge_local=split["bridge_local"],
        local_gap=-split["pb_local_inst"], local_shortfall=0.0, local_shortfall_after=0.0,
        local_extra_bonds=0.0, local_extra_bonds_cumulative=0.0, tokkai_balance=float("nan"))
    for p in ss:
        out["ss_programs"][p][0] = ss[p]
    for k in tax:
        out["tax_lines"][k][0] = tax[k]
    out["policy_effects"] = {p["id"]: {"revenue_delta": [0.0] * n, "spend_delta": [0.0] * n, "pb_delta": [0.0] * n,
                                       "baseline": [0.0] * n}
                             for p in active_policies}

    # ---- 将来
    for j, y in enumerate(years_s):
        i = j + 1
        linked = y <= link_end
        shift = y >= shift_start
        dr = opt["real_growth_shift"] if shift else 0.0
        dp = opt["inflation_shift"] if shift else 0.0
        dgap = opt["rate_growth_gap_shift"] if shift else 0.0
        g_base = sc["nominal_growth"][j]
        g = (1 + g_base) * (1 + dr) * (1 + dp) - 1
        cpi = sc["cpi_growth"][j] + dp
        wage = sc["wage_growth"][j] + dp + dr            # 実質賃金は実質成長と同じだけ動くと置く
        r_raw = sc["new_issue_rate"][j] + (g - g_base) + dgap + spread_new   # 金利と成長率の差を保つ
        r_new = max(rate_floor, r_raw)                   # 新発債の金利の下限（国債・地方債とも）
        floor_hit = r_raw < rate_floor or (r_raw + l_prem) < rate_floor
        Y_prev, Y = Y, Y * (1 + g)

        # 雇用者報酬
        cg = sc["compensation_growth"][j]
        comp_prev = comp
        if cg is not None:
            comp = comp * (1 + cg) * (1 + dr) * (1 + dp)
        elif comp_rule == "gdp_share":
            comp = comp * Y / Y_prev
        elif comp_rule == "wage_x_pop15_64":
            comp = comp * (1 + wage) * pop("a15_64", y) / pop("a15_64", y - 1)
        else:
            raise ValueError(comp_rule)

        # 税収（弾性値）
        for k, ln in lines.items():
            b_ratio = (comp / comp_prev) if ln["base"] == "compensation" else (Y / Y_prev)
            tax[k] = tax[k] * b_ratio ** elast[k]
        ntr = ntr * (Y / Y_prev) ** ntr_el
        # 社会保障：制度ごとに「年齢区分の人口×重み」×単価
        if ss_mode == "price" and shift:          # 物価並み：医療・介護の単価も物価で伸びる（上乗せなし）
            unit_g = {"cpi": cpi, "care_mix": cpi, "medical_mix": cpi}
        else:
            extra = high_extra if (ss_mode == "high" and shift) else 0.0
            med = med_extra if shift else med_default   # 接続期間は利用者の前提を効かせない（制度の構成も既定のまま）
            unit_g = {"cpi": cpi, "care_mix": 0.65 * wage + 0.35 * cpi + extra,
                      "medical_mix": 0.5 * (wage + cpi) + med + extra}
        for p in ss:
            unit[p] *= 1 + unit_g[unit_rule[p]]
            demo = sum(age_w[p][gname] * pop(gname, y) for gname in age_w[p])
            ss[p] = base["ss_programs"][p] * unit[p] * demo / demo0[p]
        # その他の歳出：人件費は賃金並み、それ以外は 0.6×物価＋0.4×賃金（政府試算 令和8年1月 BOX3）
        oe_prev_total = sum(oe.values())
        oe["personnel"] *= 1 + wage
        oe["nonpersonnel"] *= 1 + (1 - np_wage_w) * cpi + np_wage_w * wage
        oe_g = sum(oe.values()) / oe_prev_total - 1
        # 追加財政支出（開始年度は名目で所定の額、その後はその他の歳出と同率）。地方負担はその一定割合
        if y < add_cfg["start"]:
            add = 0.0
        elif y == add_cfg["start"]:
            add = add_cfg["first_year_trillion"]
        else:
            add = add * (1 + oe_g)

        if linked:
            k = li[y]
            # 税収は国（一般会計）と地方（普通会計）をそれぞれ政府試算にそろえる
            fl = lv["tax_local"][k] / sum(tax[kk] for kk in loc_keys)
            shares = lv.get("tax_national_shares", [None] * len(link["years"]))[k]
            if shares:            # 決算・予算の税目の構成がある年度は、その構成で国税をそろえる
                for kk in nat_keys:
                    tax[kk] = lv["tax_national"][k] * shares[kk]
            else:
                fn = lv["tax_national"][k] / sum(tax[kk] for kk in nat_keys)
                for kk in nat_keys:
                    tax[kk] *= fn
            for kk in loc_keys:
                tax[kk] *= fl
            ntr = lv["ntr"][k]
            f = lv["ss"][k] / sum(ss.values())
            for p in ss:
                ss[p] *= f
                unit[p] *= f            # 翌年度以降の伸びが、そろえた水準から始まるように
            if lv["additional_spending"][k] is not None:
                add = lv["additional_spending"][k]
            add_l = add_l_ratio * add
            f = (lv["oe_incl_add"][k] - add - add_l) / sum(oe.values())
            for kk in oe:
                oe[kk] *= f
            bridge = lv["bridge"][k]
            pb_local_sna_target = lv["pb_local"][k]
            pb_local_ord_target = lv["pb_local_ordinary"][k]
            if y == link_end:
                net_ratio = (ntr + bridge) / Y      # その他収入とつなぎ項目の純額の対GDP比
                pb_local_ratio = (pb_local_sna_target - pb_local_ord_target) / Y if brl_fixed is None else brl_fixed
        else:
            add_l = add_l_ratio * add
            bridge = net_ratio * Y - ntr            # 純額を対GDP比で一定にし、その他収入（規則で伸びる）との差をつなぎ項目とする

        add_eff = add if include_add else 0.0     # 例外：含めない場合は開始年度（接続期間内）から外す
        add_l_eff = add_l if include_add else 0.0
        # 消費税の税率の変更：変化分を国7.8：地方2.2で分ける
        tax_eff = dict(tax)
        cons_n = [kk for kk in nat_keys if lines[kk]["consumption_tax"]]
        cons_l = [kk for kk in loc_keys if lines[kk]["consumption_tax"]]
        if y >= vat_start and vat_new != vat_base:
            d_vat = sum(tax[kk] for kk in cons_n + cons_l) * (vat_new / vat_base - 1)
            for keys, sh in ((cons_n, vat_nat_share), (cons_l, 1 - vat_nat_share)):
                tot = sum(tax[kk] for kk in keys)
                for kk in keys:
                    tax_eff[kk] += d_vat * sh * tax[kk] / tot
        # 政策（接続期間にも効く。財源の既定は国債＝収支悪化が残高に乗る）
        # 物価・賃金の指数（その他の歳出のうち人件費以外の伸びと同じ率。政府試算に含まれる安全保障関連経費の伸びに使う）
        pw_hist[y] = pw_hist[y - 1] * (1 + (1 - np_wage_w) * cpi + np_wage_w * wage)
        pol = policy_mod.deltas_for_year(active_policies, y, Y, {"pw_hist": pw_hist})
        # 減収は消費課税から差し引く（国7.8：地方2.2）
        if pol["revenue_delta"] != 0.0:
            cn = [kk for kk in nat_keys if lines[kk]["category"] == "消費課税"]
            cl = [kk for kk in loc_keys if lines[kk]["category"] == "消費課税"]
            if not cn or not cl:
                raise ValueError("消費課税の税目が無い")
            for keys, sh in ((cn, vat_nat_share), (cl, 1 - vat_nat_share)):
                tot = sum(tax_eff[kk] for kk in keys)
                for kk in keys:
                    tax_eff[kk] += pol["revenue_delta"] * sh * (tax_eff[kk] / tot if tot > 0 else 1 / len(keys))
        tax_total = sum(tax_eff.values())
        ss_total = sum(ss.values())
        oe_personnel = oe["personnel"]
        oe_nonpersonnel = oe["nonpersonnel"] + pol["spend_delta"]   # 政策の歳出（防衛費など）は国の歳出
        oe_total = oe_personnel + oe_nonpersonnel
        pb_inst = tax_total + ntr - ss_total - oe_total - add_eff - add_l_eff
        pb = pb_inst + bridge

        # ---- 国と地方への分け方（合計は上で決まっている）
        t_nat = sum(tax_eff[kk] for kk in nat_keys)
        t_loc = sum(tax_eff[kk] for kk in loc_keys)
        ss_n = sum(theta[p] * ss[p] for p in ss)
        ss_l = ss_total - ss_n
        sub_ss = sub_ss_ratio * sum(theta[p] * ss[p] for p in sub_ss_programs)   # 社会保障の国庫支出金（地方を素通り）
        stat, lct = kofu_parts(tax_eff)
        # 加減算：表にある年度はその値、その後は交付税特会借入金の償還と利子（覚書の償還計画）
        if y in kofu_adj_table:
            kadj = kofu_adj_table[y]
            if y == tokkai_start["year"]:
                tokkai = tokkai_start["balance"]
        else:
            if tokkai is None:
                raise ValueError("交付税特会借入金の起点がない")
            repay = min(tokkai, tokkai_sched.get(y, tokkai_sched["default"]))
            interest_t = max(rate_floor, r_raw) * tokkai
            tokkai -= repay
            kadj = kofu_law_table.get(y, 0.0) - (repay + interest_t)
        pool = stat + lct + kadj
        sp = sp_ratio * Y
        o_l = ol_ratio * Y
        pers_l = loc_pers_share * oe_personnel
        nonpers_pre = oe["nonpersonnel"]          # 政策の歳出を含めない（国の歳出のため）
        # 地方の不足額（(b)の交付税で計算）。接続期間は普通会計のPBを政府試算にそろえるよう、地方の歳出の割合を決める
        base_rev_l = t_loc + pool + sp - ss_l - add_l_eff      # 地方税＋原資＋特例交付金－社会保障の地方負担－追加支出の地方負担
        if linked and ref is None:
            oel = (base_rev_l - pb_local_ord_target) / (1 - sub_oe_ratio)
            np_share = (oel - pers_l) / nonpers_pre
        elif linked:
            np_share = ref["local_other_exp_share_np"][i]
        oel = pers_l + np_share * nonpers_pre      # その他の歳出のうち地方の分（その他の収入を差し引いた純額）
        sub_oe = sub_oe_ratio * oel
        gap = -(base_rev_l + sub_oe - oel)          # 地方の不足額（負は余剰）
        S = 0.0 if ref is None else gap - ref["local_gap"][i]
        if mode == "a":
            fill = S
        elif mode == "a1":
            fill = 0.5 * S
        else:
            fill = 0.0
        extra_bonds = S - fill                     # (a1)の臨時財政対策債、(b)の赤字（余剰なら負）
        kofuzei = pool + fill
        pb_l_inst = -gap + fill
        subsidy = sub_ss + sub_oe
        local_rev = t_loc + kofuzei + sp + subsidy + o_l
        local_exp = local_rev - pb_l_inst
        pb_n_inst = pb_inst - pb_l_inst
        if linked:
            br_l = pb_local_sna_target - pb_local_ord_target
        else:
            br_l = pb_local_ratio * Y
        pb_local = pb_l_inst + br_l
        pb_nat = pb - pb_local
        nat_rev = t_nat + ntr
        nat_exp = nat_rev - pb_n_inst

        # ---- 国の残高：国の利払費 － 国の制度ベースのPB ＋ 調整項目。接続期間は政府試算の残高にそろえ、差を調整項目に入れる
        share = min(1.0, 1.0 / M + max(0.0, Dn - Dn_prev) / Dn)
        rbar_n = (1 - share) * rbar_n + share * r_new
        Gn = rbar_n * Dn
        Rn = recv_n_ratio * Y
        if linked:
            if ref is None:
                Dn_new = lv["debt_national"][k]
                sfa_n = Dn_new - Dn - Gn + pb_n_inst
            else:
                sfa_n = ref["sfa_national"][i]
                Dn_new = Dn + Gn - pb_n_inst + sfa_n
        else:
            sfa_n = sfa_n_ratio * Y
            Dn_new = Dn + Gn - pb_n_inst + sfa_n
        Dn_prev, Dn = Dn, Dn_new

        # ---- 地方の残高
        DL_prev = E + sum(v[3] for v in vintages)
        Gl = r_exist * E + sum(v[2] * v[3] for v in vintages)
        principal = rho_exist * E
        E -= rho_exist * E
        for v in vintages:
            if y - v[0] > grace and v[3] > 0:
                pr = min(v[3], v[1] - v[2] * v[3])
                v[3] -= pr
                principal += pr
        extra_cum += extra_bonds
        if linked:
            # 政府試算の残高（＋方式による追加の発行の累計）にそろえる
            issuance = lv["debt_local"][k] + extra_cum - (DL_prev - principal)
        else:
            # 接続期間の後は「規則による発行」（追加の分を含めずに延ばす）＋「方式による追加の発行」
            rule_issuance *= 1 + oe_g
            issuance = rule_issuance + extra_bonds
        if issuance < 0:             # 発行より返済が多い（政府試算の残高の減少、または方式(b)の余剰）は既発分の繰上償還とする
            redeem = min(E, -issuance)
            E -= redeem
            principal += redeem
            issuance = 0.0
        if linked and y == link_end:
            rule_issuance = issuance - extra_bonds
        if issuance > 0:
            rate_l = max(rate_floor, r_raw + l_prem)
            vintages.append([y, _annuity_payment(issuance, rate_l, term - grace), rate_l, issuance])
        DL = E + sum(v[3] for v in vintages)
        Rl = recv_l_ratio * Y
        fb_l = pb_local - Gl + Rl
        fund = fb_l + (DL - DL_prev)
        fund_cum += fund

        G = Gn + Gl
        R = Rn + Rl
        D_prev_total = Dn_prev + DL_prev
        shortfall_after = 0.0 if mode in ("a", "a1") else S
        put(i, nominal_gdp=Y, nominal_growth=g, real_growth=sc["real_growth"][j] + dr,
            deflator_growth=sc["deflator_growth"][j] + dp, cpi_growth=cpi, wage_growth=wage, compensation=comp,
            tax_total=tax_total, tax_income=cat_sum(tax_eff, "所得課税"), tax_corporate=cat_sum(tax_eff, "法人課税"),
            tax_consumption=cat_sum(tax_eff, "消費課税"), tax_other=cat_sum(tax_eff, "その他"), non_tax_revenue=ntr,
            ss_total=ss_total, other_exp=oe_total, other_exp_personnel=oe_personnel,
            other_exp_nonpersonnel=oe_nonpersonnel, additional_spending=add_eff,
            primary_exp=ss_total + oe_total + add_eff + add_l_eff, revenue_total=tax_total + ntr,
            expenditure_total=ss_total + oe_total + add_eff + add_l_eff, pb_institutional=pb_inst, bridge=bridge, pb=pb,
            pb_national=pb_nat, pb_local=pb_local, new_issue_rate=r_new,
            gross_interest=G, received_interest=R, net_interest=G - R, fb=pb - G + R,
            effective_rate=G / D_prev_total, debt=Dn + DL, debt_national=Dn, debt_local=DL,
            average_rate_national=rbar_n, average_rate_local=Gl / DL_prev if DL_prev > 0 else 0.0,
            gross_interest_national=Gn, gross_interest_local=Gl, received_interest_national=Rn,
            received_interest_local=Rl, sfa_national=sfa_n, fb_national=pb_nat - Gn + Rn, fb_local=fb_l,
            local_issuance=issuance, local_principal=principal, local_fund_accumulation=fund,
            local_fund_cumulative=fund_cum, new_issue_rate_unfloored=r_raw, rate_floor_binding=1.0 if floor_hit else 0.0,
            non_tax_revenue_and_bridge=ntr + bridge,
            policy_revenue_delta=pol["revenue_delta"], policy_spend_delta=pol["spend_delta"],
            policy_pb_delta=pol["pb_delta"],
            tax_national=t_nat, tax_local=t_loc, kofu_statutory=stat, kofu_local_corporate=lct, kofu_adjust=kadj,
            kofu_pool=pool, kofu_fill=fill, kofuzei=kofuzei, special_grant=sp, subsidy=subsidy, subsidy_ss=sub_ss,
            transfer_to_local=kofuzei + sp + subsidy, ss_national=ss_n, ss_local=ss_l, local_other_exp=oel,
            local_other_exp_share_np=np_share, local_additional_burden=add_l_eff,
            local_revenue_inst=local_rev, local_primary_exp_inst=local_exp,
            national_revenue_inst=nat_rev, national_primary_exp_inst=nat_exp,
            pb_national_inst=pb_n_inst, pb_local_inst=pb_l_inst, bridge_national=bridge - br_l, bridge_local=br_l,
            local_gap=gap, local_shortfall=S, local_shortfall_after=shortfall_after,
            local_extra_bonds=extra_bonds, local_extra_bonds_cumulative=extra_cum,
            tokkai_balance=float("nan") if tokkai is None else tokkai)
        for p in ss:
            out["ss_programs"][p][i] = ss[p]
        for kk in tax:
            out["tax_lines"][kk][i] = tax_eff[kk]
        for pid, pe in pol["by_id"].items():
            out["policy_effects"][pid]["revenue_delta"][i] = pe["revenue_delta"]
            out["policy_effects"][pid]["spend_delta"][i] = pe["spend_delta"]
            out["policy_effects"][pid]["pb_delta"][i] = pe["pb_delta"]
            out["policy_effects"][pid]["baseline"][i] = pe["baseline"]

    out["rate_floor_binding"][0] = 0.0
    out["non_tax_revenue_and_bridge"][0] = out["non_tax_revenue"][0] + out["bridge"][0]
    for i in range(n):
        Yi = out["nominal_gdp"][i]
        out["pb_gdp_pct"][i] = 100 * out["pb"][i] / Yi
        out["debt_gdp_pct"][i] = 100 * out["debt"][i] / Yi
        out["fb_gdp_pct"][i] = 100 * out["fb"][i] / Yi
        out["debt_national_gdp_pct"][i] = 100 * out["debt_national"][i] / Yi
        out["debt_local_gdp_pct"][i] = 100 * out["debt_local"][i] / Yi
        out["pb_national_gdp_pct"][i] = 100 * out["pb_national"][i] / Yi
        out["pb_local_gdp_pct"][i] = 100 * out["pb_local"][i] / Yi

    # 残高比の変化の要因分解（%pt）：PB（政策を除く）、政策、金利と成長の差、その他
    for k in ("debt_change_policy", "debt_change_national_pct", "debt_change_local_pct"):
        out[k][0] = float("nan")
    for i in range(1, n):
        g_i = out["nominal_gdp"][i] / out["nominal_gdp"][i - 1] - 1
        d_prev = out["debt_gdp_pct"][i - 1]
        dd = out["debt_gdp_pct"][i] - d_prev
        rg = (out["effective_rate"][i] - g_i) / (1 + g_i) * d_prev
        pol_c = -100.0 * out["policy_pb_delta"][i] / out["nominal_gdp"][i]
        pbc = -out["pb_gdp_pct"][i] - pol_c
        out["debt_change_pct"][i] = dd
        out["debt_change_pb"][i] = pbc
        out["debt_change_policy"][i] = pol_c
        out["debt_change_rate_growth"][i] = rg
        out["debt_change_other"][i] = dd - pbc - pol_c - rg
        # 国と地方（政策の寄与は PB に含める）。その他には、国はつなぎ項目と調整項目、地方は基金等への積立てが入る
        for sec, dk, rk, pk in (("national", "debt_national_gdp_pct", "average_rate_national", "pb_national_gdp_pct"),
                                ("local", "debt_local_gdp_pct", "average_rate_local", "pb_local_gdp_pct")):
            dp_ = out[dk][i - 1]
            dd_ = out[dk][i] - dp_
            rg_ = (out[rk][i] - g_i) / (1 + g_i) * dp_
            pb_ = -out[pk][i]
            out[f"debt_change_{sec}_pct"][i] = dd_
            out[f"debt_change_{sec}_pb"][i] = pb_
            out[f"debt_change_{sec}_rate_growth"][i] = rg_
            out[f"debt_change_{sec}_other"][i] = dd_ - pb_ - rg_

    end = scenario["shisan_end"]
    period = ["実績" if y <= by else ("政府試算に接続" if y <= link_end else
              ("モデルの推計（政府試算の範囲）" if y <= end else "独自の延長")) for y in years]
    for k, v in out.items():
        if isinstance(v, list) and any(isinstance(x, float) and math.isinf(x) for x in v):
            raise ValueError(f"{k} が発散した")
    return {"years": years, "period": period, "case": scenario["case"], "options": opt,
            "guarantee_mode": mode, "series": out}
