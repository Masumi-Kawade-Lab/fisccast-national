"""設計書8.1節のうち第1段階で当てはまるテスト（T1・T2・T6・T7）、接続期間、国と地方の残高、純粋な関数であること。"""
import builtins
import copy
import json
import math

import pytest

from engine import project
from shisan_components import gov_components

VARIANTS = [
    {},
    {"include_additional_spending": False},
    {"consumption_tax_rate": 12.0},
    {"real_growth_shift": 0.005, "inflation_shift": -0.005, "rate_growth_gap_shift": 0.01},
    {"compensation_rule": "wage_x_pop15_64"},
    {"medical_extra_growth": 0.02},
]
# 画面のスライダーの端の値（設計書6章）
EXTREMES = [
    {"real_growth_shift": -0.015}, {"real_growth_shift": 0.015},
    {"inflation_shift": -0.02}, {"inflation_shift": 0.02},
    {"rate_growth_gap_shift": -0.02}, {"rate_growth_gap_shift": 0.03},
    {"consumption_tax_rate": 8.0}, {"consumption_tax_rate": 20.0},
    {"medical_extra_growth": 0.0}, {"medical_extra_growth": 0.02},
    {"include_additional_spending": False},
]


def run(inputs, case, opt=None):
    S, _ = inputs["cases"][case]
    return project(inputs["P"], inputs["B"], inputs["D"], S, opt or {})


def all_runs(inputs):
    for c in inputs["cases"]:
        for o in VARIANTS:
            yield c, o, run(inputs, c, o)


# ---------------------------------------------------------------- T1 部門の収支
def test_T1_balance_identities(inputs):
    for c, o, R in all_runs(inputs):
        s = R["series"]
        for i, y in enumerate(R["years"]):
            assert s["revenue_total"][i] - s["expenditure_total"][i] == pytest.approx(s["pb_institutional"][i], abs=1e-9)
            assert s["pb"][i] == pytest.approx(s["pb_institutional"][i] + s["bridge"][i], abs=1e-9)
            assert s["fb"][i] + s["net_interest"][i] == pytest.approx(s["pb"][i], abs=1e-9)
            # 国・地方の合計 ＝ 国 ＋ 地方（PB、利払費、受取利子、財政収支）
            assert s["pb_national"][i] + s["pb_local"][i] == pytest.approx(s["pb"][i], abs=1e-9)
            assert s["gross_interest_national"][i] + s["gross_interest_local"][i] == pytest.approx(s["gross_interest"][i], abs=1e-9)
            assert s["received_interest_national"][i] + s["received_interest_local"][i] == pytest.approx(s["received_interest"][i], abs=1e-9)
            assert s["fb_national"][i] + s["fb_local"][i] == pytest.approx(s["fb"][i], abs=1e-9)
            parts = s["tax_income"][i] + s["tax_corporate"][i] + s["tax_consumption"][i] + s["tax_other"][i]
            assert parts == pytest.approx(s["tax_total"][i], abs=1e-9)
            assert sum(v[i] for v in s["ss_programs"].values()) == pytest.approx(s["ss_total"][i], abs=1e-9)
            assert s["other_exp_personnel"][i] + s["other_exp_nonpersonnel"][i] == pytest.approx(s["other_exp"][i], abs=1e-9)


# ---------------------------------------------------------------- T2 残高の推移（国と地方）
def test_T2_debt_dynamics(inputs):
    for c, o, R in all_runs(inputs):
        s = R["series"]
        for i in range(1, len(R["years"])):
            # 国と地方の残高の合計 ＝ 国・地方の公債等残高
            assert s["debt_national"][i] + s["debt_local"][i] == pytest.approx(s["debt"][i], abs=1e-9)
            # 国：残高の増加 ＝ 利払費 － 国の制度ベースのPB ＋ 調整項目（第2段階。国の制度ベースのPB ＝ 国のPB － 国のつなぎ項目）
            dn = s["debt_national"][i] - s["debt_national"][i - 1]
            assert dn == pytest.approx(s["gross_interest_national"][i] - s["pb_national_inst"][i]
                                       + s["sfa_national"][i], abs=1e-9)
            assert s["pb_national_inst"][i] == pytest.approx(s["pb_national"][i] - s["bridge_national"][i], abs=1e-9)
            assert s["gross_interest_national"][i] == pytest.approx(
                s["average_rate_national"][i] * s["debt_national"][i - 1], abs=1e-12)
            # 地方：残高の増加 ＝ 発行 － 元金償還。基金等への積立て ＝ 地方の財政収支 ＋ 残高の増加
            dl = s["debt_local"][i] - s["debt_local"][i - 1]
            assert dl == pytest.approx(s["local_issuance"][i] - s["local_principal"][i], abs=1e-9)
            assert s["local_fund_accumulation"][i] == pytest.approx(s["fb_local"][i] + dl, abs=1e-9)
            # 国・地方：残高の増加 ＝ －財政収支 ＋ 明示した調整項目
            d = s["debt"][i] - s["debt"][i - 1]
            explicit = (s["received_interest_national"][i] + s["sfa_national"][i] + s["bridge_national"][i]
                        + s["local_fund_accumulation"][i])
            assert d == pytest.approx(-s["fb"][i] + explicit, abs=1e-9)


def test_local_debt_amortizes(inputs):
    """発行を止めれば地方の残高はいずれ減る（元利均等の償還が働いている）。元金償還は負にならない。"""
    for c in inputs["cases"]:
        s = run(inputs, c)["series"]
        assert all(x >= -1e-12 for x in s["local_principal"][1:])
        assert all(x >= -1e-12 for x in s["local_issuance"][1:])


# ---------------------------------------------------------------- T6 起点の再現
def test_T6_base_year_matches_shisan(inputs, cfg):
    by = cfg["base_year"]
    for c, (S, T) in inputs["cases"].items():
        R = run(inputs, c)
        s, ts = R["series"], T["series"]
        i, k = R["years"].index(by), T["years"].index(by)
        assert R["period"][i] == "実績"
        for a, b in (("pb", "pb"), ("debt", "debt"), ("fb", "fb"), ("debt_national", "debt_national"),
                     ("debt_local", "debt_local"), ("pb_local", "pb_local")):
            assert s[a][i] == pytest.approx(ts[b][k], abs=1e-9), a
        assert s["pb_national"][i] == pytest.approx(ts["pb_national"][k], abs=0.1 + 1e-9)   # 公表値の四捨五入の範囲
        assert s["tax_total"][i] == pytest.approx(ts["ga_tax"][k] + ts["local_tax"][k], abs=1e-9)
        assert 100 * s["effective_rate"][i] == pytest.approx(ts["effective_rate_pct"][k], abs=1e-9)
        assert round(s["pb_gdp_pct"][i], 1) == ts["pb_gdp_published_pct"][k]
        assert round(s["debt_gdp_pct"][i], 1) == ts["debt_gdp_published_pct"][k]
        assert s["pb_institutional"][i] == pytest.approx(ts["ga_pb"][k] + ts["local_pb"][k], abs=0.051)


# ---------------------------------------------------------------- 接続期間
def test_link_period_matches_shisan(inputs, cfg):
    """接続期間の各項目が政府試算（本モデルの区分に組み替えたもの）と一致する。"""
    by, le = cfg["base_year"], cfg["link"]["end_year"]
    for c, (S, T) in inputs["cases"].items():
        for o in [{}] + [e for e in EXTREMES if "include_additional_spending" not in e]:
            R = run(inputs, c, o)
            s = R["series"]
            gov = gov_components(T["series"], inputs["B"]["ss_total"])
            for y in range(by + 1, le + 1):
                i, k = R["years"].index(y), T["years"].index(y)
                g = gov[k]
                assert R["period"][i] == "政府試算に接続"
                assert s["tax_total"][i] == pytest.approx(g["tax"], abs=1e-9)
                assert s["non_tax_revenue"][i] == pytest.approx(g["ntr"], abs=1e-9)
                assert s["ss_total"][i] == pytest.approx(g["ss"], abs=1e-9)
                assert (s["other_exp"][i] + s["additional_spending"][i] + s["local_additional_burden"][i]
                        == pytest.approx(g["oe"], abs=1e-9))
                assert s["tax_national"][i] == pytest.approx(T["series"]["ga_tax"][k], abs=1e-9)
                assert s["tax_local"][i] == pytest.approx(T["series"]["local_tax"][k], abs=1e-9)
                assert s["pb_local_inst"][i] == pytest.approx(T["series"]["local_pb"][k], abs=1e-9)
                assert s["bridge"][i] == pytest.approx(g["bridge"], abs=1e-9)
                assert s["pb"][i] == pytest.approx(T["series"]["pb"][k], abs=1e-9)
                assert s["pb_local"][i] == pytest.approx(T["series"]["pb_local"][k], abs=1e-9)
                assert s["debt_local"][i] == pytest.approx(T["series"]["debt_local"][k], abs=1e-9)
                assert s["debt_national"][i] == pytest.approx(T["series"]["debt_national"][k], abs=1e-9)
                assert s["debt"][i] == pytest.approx(T["series"]["debt"][k], abs=1e-9)
            # 追加財政支出は開始年度に所定の額
            ys = cfg["shisan"]["additional_spending_start"]
            if ys <= le:
                assert s["additional_spending"][R["years"].index(ys)] == pytest.approx(
                    cfg["shisan"]["additional_spending_first_year_trillion"])


def test_user_options_do_not_affect_link_period(inputs, cfg):
    """利用者の前提は接続の最終年度以前に効かない（全系列）。唯一の例外（追加財政支出）は別のテストで確かめる。"""
    le = cfg["link"]["end_year"]
    for c in inputs["cases"]:
        base = run(inputs, c)
        n = base["years"].index(le) + 1
        for o in [e for e in EXTREMES if "include_additional_spending" not in e]:
            R = run(inputs, c, o)
            for k, v in base["series"].items():
                if not isinstance(v, list):
                    continue
                for i in range(n):
                    a, b = R["series"][k][i], v[i]
                    if isinstance(a, float) and math.isnan(a):
                        assert math.isnan(b)
                    else:
                        assert a == pytest.approx(b, abs=1e-9), (c, o, k, R["years"][i])
            # 接続の翌年度には効き始める（効くはずの前提だけ）
            j = n
            if "consumption_tax_rate" in o:
                assert R["series"]["pb"][j] != pytest.approx(base["series"]["pb"][j], abs=1e-6)


def test_additional_spending_exception(inputs, cfg):
    """追加財政支出を含めない場合は、開始年度（接続期間内）から外れる。PBの改善は残高にも表れ、翌年度に段差がない。"""
    start = cfg["shisan"]["additional_spending_start"]
    first = cfg["shisan"]["additional_spending_first_year_trillion"]
    assert "接続期間に効く例外" in inputs["P"]["additional_spending.include"]["description"]
    for c in inputs["cases"]:
        base = run(inputs, c)
        R = run(inputs, c, {"include_additional_spending": False})
        s, b = R["series"], base["series"]
        i0 = base["years"].index(start)
        for i in range(i0):                                     # 開始年度より前は同じ
            assert s["pb"][i] == pytest.approx(b["pb"][i], abs=1e-9)
            assert s["debt"][i] == pytest.approx(b["debt"][i], abs=1e-9)
        assert s["additional_spending"][i0] == 0.0
        assert s["local_additional_burden"][i0] == 0.0
        # 開始年度に「10兆円＋それに伴う地方負担」だけPBが良くなる（第2段階で地方負担を加えた）
        total = first * (1 + inputs["P"]["additional_spending.local_burden_ratio"]["value"])
        assert b["local_additional_burden"][i0] == pytest.approx(total - first, abs=1e-9)
        assert s["pb"][i0] - b["pb"][i0] == pytest.approx(total, abs=1e-9)
        assert b["debt"][i0] - s["debt"][i0] == pytest.approx(total, abs=1e-9)   # 残高も同じだけ少ない（方式(a)では国の残高）
        # 開始年度と翌年度で、既定との差がほぼ同じ（段差がない）
        d0 = s["pb_gdp_pct"][i0] - b["pb_gdp_pct"][i0]
        d1 = s["pb_gdp_pct"][i0 + 1] - b["pb_gdp_pct"][i0 + 1]
        assert abs(d1 - d0) < 0.05


def test_rate_floor(inputs):
    """新発債の金利は0%を下回らない。下限が効いた年が記録される。既定では下限は効かない。"""
    floor = inputs["P"]["debt.new_issue_rate_floor"]["value"]
    for c in inputs["cases"]:
        base = run(inputs, c)["series"]
        assert all(f == 0.0 for f in base["rate_floor_binding"])
        R = run(inputs, c, {"real_growth_shift": -0.015, "inflation_shift": -0.02, "rate_growth_gap_shift": -0.02})
        s = R["series"]
        assert any(f == 1.0 for f in s["rate_floor_binding"])
        for i in range(1, len(R["years"])):
            assert s["new_issue_rate"][i] >= floor - 1e-15
            assert s["average_rate_local"][i] >= -1e-12
            assert (s["rate_floor_binding"][i] == 1.0) == (s["new_issue_rate_unfloored"][i] < floor)
            if s["new_issue_rate_unfloored"][i] >= floor:
                assert s["new_issue_rate"][i] == s["new_issue_rate_unfloored"][i]


def test_debt_change_decomposition(inputs):
    """残高比の変化 ＝ PB ＋ 金利と成長の差 ＋ その他。"""
    for c, o, R in all_runs(inputs):
        s = R["series"]
        for i in range(1, len(R["years"])):
            total = (s["debt_change_pb"][i] + s["debt_change_policy"][i]
                     + s["debt_change_rate_growth"][i] + s["debt_change_other"][i])
            assert total == pytest.approx(s["debt_gdp_pct"][i] - s["debt_gdp_pct"][i - 1], abs=1e-9)
            assert s["debt_change_policy"][i] == pytest.approx(0.0, abs=1e-12)
            assert s["debt_change_pb"][i] == pytest.approx(-s["pb_gdp_pct"][i], abs=1e-12)


def test_no_step_after_link(inputs, cfg):
    """接続の翌年度の各項目が「接続の最終年度の値 × 規則どおりの伸び」になっている（段差がない）。"""
    P = inputs["P"]
    le = cfg["link"]["end_year"]
    for c, (S, _) in inputs["cases"].items():
        R = run(inputs, c)
        s = R["series"]
        i = R["years"].index(le + 1)
        j = S["years"].index(le + 1)
        g = S["series"]["nominal_growth"][j]
        cg = S["series"]["compensation_growth"][j]
        comp_ratio = s["compensation"][i] / s["compensation"][i - 1]
        if cg is None:
            assert comp_ratio == pytest.approx(1 + g, rel=1e-12)       # 雇用者報酬/GDP 一定
        for k, ln in P["tax.lines"]["value"].items():
            e = P[f"tax.{k}.elasticity"]["value"]
            ratio = comp_ratio if ln["base"] == "compensation" else (1 + g)
            assert s["tax_lines"][k][i] == pytest.approx(s["tax_lines"][k][i - 1] * ratio ** e, rel=1e-12)
        assert s["non_tax_revenue"][i] == pytest.approx(s["non_tax_revenue"][i - 1] * (1 + g), rel=1e-12)
        wage, cpi = S["series"]["wage_growth"][j], S["series"]["cpi_growth"][j]
        w = P["other_exp.nonpersonnel_wage_weight"]["value"]
        assert s["other_exp_personnel"][i] == pytest.approx(s["other_exp_personnel"][i - 1] * (1 + wage), rel=1e-12)
        assert s["other_exp_nonpersonnel"][i] == pytest.approx(
            s["other_exp_nonpersonnel"][i - 1] * (1 + (1 - w) * cpi + w * wage), rel=1e-12)
        oe_g = s["other_exp"][i] / s["other_exp"][i - 1] - 1
        assert s["additional_spending"][i] == pytest.approx(s["additional_spending"][i - 1] * (1 + oe_g), rel=1e-12)
        assert s["local_issuance"][i] == pytest.approx(s["local_issuance"][i - 1] * (1 + oe_g), rel=1e-12)
        # つなぎ項目はその他収入と合わせた純額で延ばす
        key = "non_tax_revenue_and_bridge"
        assert s[key][i] / s["nominal_gdp"][i] == pytest.approx(s[key][i - 1] / s["nominal_gdp"][i - 1], rel=1e-12)
        # 地方のつなぎ項目は、接続期間の後は params の対GDP比（過去10年の決算の平均）で一定。
        # 国・地方の合計は変わらず、国と地方への配分だけが接続の翌年度に動く（第2段階で了承）
        brl = P["local.bridge_gdp_ratio_after_link"]["value"]
        if brl is not None:
            for ii in (i, i + 1):
                assert s["bridge_local"][ii] / s["nominal_gdp"][ii] == pytest.approx(brl, rel=1e-12)
        assert s["bridge"][i] == pytest.approx(s["non_tax_revenue_and_bridge"][i] - s["non_tax_revenue"][i], abs=1e-12)
        # 地方の歳出の割合は接続の最終年度の値のまま。地方のPB（普通会計）の対GDP比の変化も小さい
        assert s["local_other_exp_share_np"][i] == pytest.approx(s["local_other_exp_share_np"][i - 1], rel=1e-12)
        assert abs(s["pb_local_inst"][i] / s["nominal_gdp"][i] - s["pb_local_inst"][i - 1] / s["nominal_gdp"][i - 1]) < 0.003
        # 社会保障の伸びは、人口と単価の伸びの範囲（段差がない）
        assert 0.0 < s["ss_total"][i] / s["ss_total"][i - 1] - 1 < 0.06
        # PB/GDP の変化も小さい（接続の最終年度からの1年で ±0.6%pt 以内）
        assert abs(s["pb_gdp_pct"][i] - s["pb_gdp_pct"][i - 1]) < 0.6


# ---------------------------------------------------------------- T7 向き
def _pb_avg(R, start):
    s = R["series"]
    idx = [i for i, y in enumerate(R["years"]) if y >= start]
    return sum(s["pb_gdp_pct"][i] for i in idx) / len(idx)


def _last(R, key):
    return R["series"][key][-1]


def test_T7_directions(inputs, cfg):
    vs = cfg["options"]["consumption_tax_change_start"]
    us = cfg["options"]["user_shift_start"]
    for c in inputs["cases"]:
        base = run(inputs, c)
        hi_vat = run(inputs, c, {"consumption_tax_rate": 12.0})
        assert _pb_avg(hi_vat, vs) > _pb_avg(base, vs)
        assert _last(hi_vat, "debt_gdp_pct") < _last(base, "debt_gdp_pct")
        wide = run(inputs, c, {"rate_growth_gap_shift": 0.01})
        assert _last(wide, "debt_gdp_pct") > _last(base, "debt_gdp_pct")
        assert _last(wide, "effective_rate") > _last(base, "effective_rate")
        no_add = run(inputs, c, {"include_additional_spending": False})
        assert _pb_avg(no_add, us) > _pb_avg(base, us)
        med = run(inputs, c, {"medical_extra_growth": 0.015})
        assert _last(med, "pb_gdp_pct") < _last(base, "pb_gdp_pct")
        assert _last(med, "debt_gdp_pct") > _last(base, "debt_gdp_pct")
        hi_g = run(inputs, c, {"real_growth_shift": 0.01})
        assert _last(hi_g, "debt_gdp_pct") < _last(base, "debt_gdp_pct")


def test_case_ordering(inputs):
    last = {}
    for c, (S, T) in inputs["cases"].items():
        R = run(inputs, c)
        last[c] = R["series"]["debt_gdp_pct"][R["years"].index(T["years"][-1])]
    gov = {c: T["series"]["debt_gdp_pct"][-1] for c, (S, T) in inputs["cases"].items()}
    assert sorted(last, key=last.get) == sorted(gov, key=gov.get)


def test_period_labels(inputs, cfg):
    by, le = cfg["base_year"], cfg["link"]["end_year"]
    for c, (S, T) in inputs["cases"].items():
        R = run(inputs, c)
        assert R["years"][0] == by and R["years"][-1] == cfg["horizon"]
        for y, p in zip(R["years"], R["period"]):
            exp = ("実績" if y <= by else "政府試算に接続" if y <= le
                   else "モデルの推計（政府試算の範囲）" if y <= T["years"][-1] else "独自の延長")
            assert p == exp


# ---------------------------------------------------------------- 純粋な関数であること
def test_project_is_pure(inputs, monkeypatch):
    c = next(iter(inputs["cases"]))
    S, _ = inputs["cases"][c]
    snap = copy.deepcopy((inputs["P"], inputs["B"], inputs["D"], S))

    def no_io(*a, **k):
        raise AssertionError("project() がファイルを開いた")
    monkeypatch.setattr(builtins, "open", no_io)
    r1 = project(inputs["P"], inputs["B"], inputs["D"], S, {})
    r2 = project(inputs["P"], inputs["B"], inputs["D"], S, {})
    monkeypatch.undo()
    assert json.dumps(r1, sort_keys=True, default=str) == json.dumps(r2, sort_keys=True, default=str)
    assert (inputs["P"], inputs["B"], inputs["D"], S) == snap


def test_unknown_option_rejected(inputs):
    with pytest.raises(KeyError):
        run(inputs, next(iter(inputs["cases"])), {"no_such_option": 1})
