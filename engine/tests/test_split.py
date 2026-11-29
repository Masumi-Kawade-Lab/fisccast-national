"""第2段階（国と地方に分ける）のテスト：設計書8.1節の T3・T4・T4'、財源保障の方式、政策との関係。"""
import json

import pytest

from common import build_dir, read_json
from engine import project

MODES = ("a", "a1", "b")
VARIANTS = [
    {},
    {"consumption_tax_rate": 12.0},
    {"consumption_tax_rate": 8.0},
    {"real_growth_shift": -0.01},
    {"real_growth_shift": 0.01, "inflation_shift": 0.01},
    {"ss_growth_mode": "high"},
    {"include_additional_spending": False},
]


@pytest.fixture(scope="module")
def catalog(cfg):
    return read_json(build_dir(cfg) / "policies" / "policies.json")


def run(inputs, case, opt=None):
    S, _ = inputs["cases"][case]
    return project(inputs["P"], inputs["B"], inputs["D"], S, opt or {})


def policy_opt(catalog, *ids):
    return {"policies": [{"id": i} for i in ids], "policy_catalog": catalog}


def all_runs(inputs, catalog):
    for c in inputs["cases"]:
        for o in VARIANTS + [policy_opt(catalog, "food_vat_cut"), policy_opt(catalog, "defense_gdp_path")]:
            for m in MODES:
                yield c, {**o, "guarantee_mode": m}, run(inputs, c, {**o, "guarantee_mode": m})


# ---------------------------------------------------------------- T3 移転の相殺
def test_T3_transfers_cancel(inputs, catalog):
    for c, o, R in all_runs(inputs, catalog):
        s = R["series"]
        for i in range(len(R["years"])):
            tr = s["transfer_to_local"][i]
            # 移転は1本の変数：交付税＋特例交付金＋国庫支出金。国の支出にも地方の収入にも同じ値が入る
            assert tr == pytest.approx(s["kofuzei"][i] + s["special_grant"][i] + s["subsidy"][i], abs=1e-9)
            nat_own = s["national_primary_exp_inst"][i] - tr          # 国の自前の支出
            loc_own_rev = s["local_revenue_inst"][i] - tr             # 地方の自前の収入
            assert loc_own_rev == pytest.approx(s["tax_local"][i] + (s["local_revenue_inst"][i] - s["tax_local"][i] - tr), abs=1e-9)
            # 国・地方の合計 ＝ 国 ＋ 地方 － 移転（収入・支出・制度ベースのPB）
            rev = s["national_revenue_inst"][i] + s["local_revenue_inst"][i] - tr
            exp = s["national_primary_exp_inst"][i] + s["local_primary_exp_inst"][i] - tr
            other_l = s["local_revenue_inst"][i] - s["tax_local"][i] - tr     # 地方のその他の収入（歳出と相殺される）
            assert rev - other_l == pytest.approx(s["revenue_total"][i], abs=1e-9)
            assert exp - other_l == pytest.approx(s["expenditure_total"][i], abs=1e-9)
            assert s["pb_national_inst"][i] + s["pb_local_inst"][i] == pytest.approx(s["pb_institutional"][i], abs=1e-9)
            assert s["tax_national"][i] + s["tax_local"][i] == pytest.approx(s["tax_total"][i], abs=1e-9)
            assert s["ss_national"][i] + s["ss_local"][i] == pytest.approx(s["ss_total"][i], abs=1e-9)
            assert nat_own > 0
            # SNA：国＋地方＝合計、つなぎ項目も国＋地方＝合計
            assert s["pb_national"][i] + s["pb_local"][i] == pytest.approx(s["pb"][i], abs=1e-9)
            assert s["bridge_national"][i] + s["bridge_local"][i] == pytest.approx(s["bridge"][i], abs=1e-9)
            assert s["pb_local"][i] == pytest.approx(s["pb_local_inst"][i] + s["bridge_local"][i], abs=1e-9)


# ---------------------------------------------------------------- T4 交付税の原資と財源保障
def test_T4_pool_and_guarantee(inputs, catalog):
    P = inputs["P"]
    rates = P["kofuzei.statutory_rates"]["value"]
    liq = P["kofuzei.liquor_share_of_other_national"]["value"]
    lct = P["kofuzei.local_corporate_tax_ratio"]["value"]
    for c, o, R in all_runs(inputs, catalog):
        s, m = R["series"], o["guarantee_mode"]
        tl = s["tax_lines"]
        for i in range(1, len(R["years"])):
            stat = (rates["income"] * tl["income_national"][i] + rates["corporate"] * tl["corporate_national"][i]
                    + rates["liquor"] * liq * tl["other_national"][i] + rates["consumption"] * tl["consumption_national"][i])
            assert s["kofu_statutory"][i] == pytest.approx(stat, abs=1e-9)
            assert s["kofu_local_corporate"][i] == pytest.approx(lct * tl["corporate_national"][i], abs=1e-9)
            assert s["kofu_pool"][i] == pytest.approx(s["kofu_statutory"][i] + s["kofu_local_corporate"][i]
                                                      + s["kofu_adjust"][i], abs=1e-9)
            S = s["local_shortfall"][i]
            if m in ("a", "a1"):
                assert s["local_shortfall_after"][i] == 0.0                     # 補塡後の財源不足は0
                share = 1.0 if m == "a" else 0.5
                assert s["kofu_fill"][i] == pytest.approx(share * S, abs=1e-9)
                assert s["local_extra_bonds"][i] == pytest.approx((1 - share) * S, abs=1e-9)   # (a1)の臨時財政対策債
            else:
                assert s["kofuzei"][i] == pytest.approx(s["kofu_pool"][i], abs=1e-12)          # 交付税＝原資
                assert s["local_shortfall_after"][i] == pytest.approx(S, abs=1e-12)
                assert s["local_extra_bonds"][i] == pytest.approx(S, abs=1e-12)                # 不足額＝地方債の追加発行
            assert s["kofuzei"][i] == pytest.approx(s["kofu_pool"][i] + s["kofu_fill"][i], abs=1e-12)


def test_shortfall_zero_by_default(inputs):
    """既定の前提では財源不足（基準との差）は0。どの方式でも結果は同じ。"""
    for c in inputs["cases"]:
        ref = run(inputs, c)["series"]
        assert all(x == 0.0 for x in ref["local_shortfall"])
        for m in MODES:
            s = run(inputs, c, {"guarantee_mode": m})["series"]
            for k in ("pb_national", "pb_local", "debt_national", "debt_local", "kofuzei"):
                assert s[k] == ref[k], (c, m, k)


def test_statutory_rate_check_r8(inputs):
    """令和8年度の法定率分（国税4税）21兆106億円が、法定率と国税の見込額から再現できる（較正の確認）。"""
    ch = inputs["B"]["split"]["checks"]
    assert ch["kofu_statutory_plan_recomputed"] == pytest.approx(21.0106, abs=1e-4)
    assert ch["kofu_statutory_plan_recomputed"] == pytest.approx(ch["kofu_statutory_plan_published"], abs=1e-6)
    # 起点の年度の消費税の法定率分も白書の値（4兆8,791億円）に近い
    assert ch["kofu_consumption_statutory_base_model"] == pytest.approx(ch["kofu_consumption_statutory_base_published"], abs=0.01)


# ---------------------------------------------------------------- T4' つなぎの整合
def test_T4prime_bridges_base_year(inputs, cfg):
    by = cfg["base_year"]
    for c, (S, T) in inputs["cases"].items():
        R = run(inputs, c)
        s, ts = R["series"], T["series"]
        i, k = R["years"].index(by), T["years"].index(by)
        assert s["pb_national"][i] == pytest.approx(-15.0, abs=0.1 + 1e-9)     # 公表値の四捨五入の範囲
        assert s["pb_local"][i] == pytest.approx(3.6, abs=1e-9)
        assert s["pb_national"][i] == pytest.approx(s["pb_national_inst"][i] + s["bridge_national"][i], abs=1e-9)
        assert s["pb_local"][i] == pytest.approx(s["pb_local_inst"][i] + s["bridge_local"][i], abs=1e-9)
        assert s["pb_national_inst"][i] == pytest.approx(ts["ga_pb"][k], abs=0.051)   # 一般会計のPB ▲9.1
        assert s["pb_local_inst"][i] == pytest.approx(ts["local_pb"][k], abs=1e-9)    # 普通会計のPB 4.0


# ---------------------------------------------------------------- 方式によって合計は変わらない
def test_totals_do_not_depend_on_mode(inputs, catalog):
    le = inputs["P"]["link.end_year"]["value"]
    end = max(inputs["cases"][next(iter(inputs["cases"]))][1]["years"])
    for c in inputs["cases"]:
        for o in VARIANTS + [policy_opt(catalog, "food_vat_cut"), policy_opt(catalog, "food_vat_cut", "defense_gdp_path")]:
            rs = {m: run(inputs, c, {**o, "guarantee_mode": m}) for m in MODES}
            a = rs["a"]["series"]
            for m in ("a1", "b"):
                s = rs[m]["series"]
                for i, y in enumerate(rs[m]["years"]):
                    # PB（国・地方の合計）は方式によらず完全に同じ
                    for k in ("pb", "pb_institutional", "tax_total", "primary_exp"):
                        assert s[k][i] == pytest.approx(a[k][i], abs=1e-9), (c, o, m, k, y)
                    # 残高の合計：接続期間は同じ。その後は、地方債の償還と金利の違いだけずれる。
                    # 地方の基金等を差し引いた残高（純額）は、政府試算の範囲で 0.5%pt 以内
                    if y <= le:
                        assert s["debt"][i] == pytest.approx(a["debt"][i], abs=1e-9)
                    if y <= end:
                        Y = s["nominal_gdp"][i]
                        net_m = 100 * (s["debt"][i] - s["local_fund_cumulative"][i]) / Y
                        net_a = 100 * (a["debt"][i] - a["local_fund_cumulative"][i]) / Y
                        assert abs(net_m - net_a) < 0.5, (c, o, m, y)


# ---------------------------------------------------------------- 政策との関係
def test_policy_a_reduces_pool_and_mode_changes_allocation(inputs, catalog, cfg):
    start = cfg["shisan"]["additional_spending_start"]
    share = inputs["P"]["tax.consumption_national_share"]["value"]
    rate_c = inputs["P"]["kofuzei.statutory_rates"]["value"]["consumption"]
    for c in inputs["cases"]:
        base = run(inputs, c)["series"]
        rs = {m: run(inputs, c, {**policy_opt(catalog, "food_vat_cut"), "guarantee_mode": m}) for m in MODES}
        i = rs["a"]["years"].index(start)
        s = rs["a"]["series"]
        rev = s["policy_revenue_delta"][i]
        assert rev < 0
        # 減収は国7.8：地方2.2。交付税の原資は国の消費税の19.5%だけ減る
        assert s["tax_national"][i] - base["tax_national"][i] == pytest.approx(share * rev, abs=1e-9)
        assert s["tax_local"][i] - base["tax_local"][i] == pytest.approx((1 - share) * rev, abs=1e-9)
        assert s["kofu_pool"][i] - base["kofu_pool"][i] == pytest.approx(rate_c * share * rev, abs=1e-9)
        dl = {m: r["series"]["pb_local"][i] - base["pb_local"][i] for m, r in rs.items()}
        dn = {m: r["series"]["pb_national"][i] - base["pb_national"][i] for m, r in rs.items()}
        local_loss = (1 - share) * rev + rate_c * share * rev
        assert dl["a"] == pytest.approx(0.0, abs=1e-9)               # (a) 地方は変わらず、すべて国
        assert dn["a"] == pytest.approx(rev, abs=1e-9)
        assert dl["b"] == pytest.approx(local_loss, abs=1e-9)        # (b) 地方消費税と交付税の原資の分は地方
        assert dn["b"] == pytest.approx(rev - local_loss, abs=1e-9)
        assert dl["a1"] == pytest.approx(0.5 * local_loss, abs=1e-9)  # (a1) 地方の不足の半分は国
        # 地方の残高は (b) で最も増え、(a) では増えない
        dd = {m: r["series"]["debt_local"][i] - base["debt_local"][i] for m, r in rs.items()}
        assert dd["a"] == pytest.approx(0.0, abs=1e-9)
        assert dd["b"] == pytest.approx(-local_loss, abs=1e-9)
        assert dd["a1"] == pytest.approx(-0.5 * local_loss, abs=1e-9)


def test_policy_b_is_national(inputs, catalog):
    """防衛費は国の歳出：どの方式でも地方のPBと残高は変わらない。"""
    for c in inputs["cases"]:
        base = run(inputs, c)["series"]
        for m in MODES:
            s = run(inputs, c, {**policy_opt(catalog, "defense_gdp_path"), "guarantee_mode": m})["series"]
            for k in ("pb_local", "debt_local", "kofuzei", "local_shortfall"):
                for i in range(len(s[k])):
                    assert s[k][i] == pytest.approx(base[k][i] if k != "local_shortfall" else 0.0, abs=1e-9), (c, m, k)
            assert s["debt_national"][-1] > base["debt_national"][-1]


def test_vat_rate_allocation(inputs, cfg):
    """消費税率の引上げ：(a)では効果がすべて国に、(b)では地方消費税と交付税の原資を通じて地方にも（設計書2.3節）。"""
    share = inputs["P"]["tax.consumption_national_share"]["value"]
    rate_c = inputs["P"]["kofuzei.statutory_rates"]["value"]["consumption"]
    vs = cfg["options"]["consumption_tax_change_start"]
    for c in inputs["cases"]:
        base = run(inputs, c)["series"]
        ra = run(inputs, c, {"consumption_tax_rate": 12.0, "guarantee_mode": "a"})
        rb = run(inputs, c, {"consumption_tax_rate": 12.0, "guarantee_mode": "b"})
        i = ra["years"].index(vs)
        d_total = ra["series"]["pb"][i] - base["pb"][i]
        assert ra["series"]["pb_local"][i] == pytest.approx(base["pb_local"][i], abs=1e-9)
        assert rb["series"]["pb_local"][i] - base["pb_local"][i] == pytest.approx(
            d_total * ((1 - share) + rate_c * share), abs=1e-9)


def test_engine_stdlib_only():
    """engine.py と policy.py は標準ライブラリだけで動く（Pyodide でそのまま動かすため）。"""
    import ast
    from pathlib import Path
    allowed = {"math", "copy", "__future__", "policy"}
    for name in ("engine.py", "policy.py"):
        tree = ast.parse((Path(__file__).resolve().parents[1] / "python" / name).read_text(encoding="utf-8"))
        mods = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                mods.add((node.module or "").split(".")[0])
        assert mods <= allowed, (name, mods - allowed)
    json.dumps({})
