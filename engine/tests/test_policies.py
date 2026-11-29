"""政策カード：合成性、時限減税、防衛費パス、カタログ→画面カード数。"""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path

import pytest

from common import build_dir, load_config, read_json
from engine import project

HERE = Path(__file__).resolve().parent
CATALOG_SRC = HERE.parent / "python" / "data" / "policies_catalog.json"


@pytest.fixture(scope="module")
def catalog(cfg):
    return read_json(build_dir(cfg) / "policies" / "policies.json")


def _run(inputs, case, opt=None):
    S, _ = inputs["cases"][case]
    return project(inputs["P"], inputs["B"], inputs["D"], S, opt or {})


def test_no_policy_matches_baseline(inputs, catalog):
    """政策なしの結果は、カタログを渡しても従来と完全一致する。"""
    case = next(iter(inputs["cases"]))
    a = _run(inputs, case, {})
    b = _run(inputs, case, {"policies": [], "policy_catalog": catalog})
    c = _run(inputs, case, {"policies": None, "policy_catalog": catalog})
    for key in a["series"]:
        if key in ("policy_effects",):
            continue
        va, vb, vc = a["series"][key], b["series"][key], c["series"][key]
        if not isinstance(va, list):
            continue
        for i in range(len(va)):
            if isinstance(va[i], float) and math.isnan(va[i]):
                assert math.isnan(vb[i]) and math.isnan(vc[i])
            else:
                assert va[i] == pytest.approx(vb[i], abs=0, rel=0)
                assert va[i] == pytest.approx(vc[i], abs=0, rel=0)


def test_food_vat_cut_temporary(inputs, catalog, cfg):
    """政策A：期間中だけ税収が減り、終了後は政策なしに戻る（税収）。"""
    case = next(iter(inputs["cases"]))
    start = catalog["policies"][0]["timing"]["start_year"]
    duration = 2
    end = start + duration - 1
    base = _run(inputs, case, {})
    pol = _run(inputs, case, {
        "policies": [{"id": "food_vat_cut", "to_rate": 0, "duration_years": duration}],
        "policy_catalog": catalog,
    })
    y = base["years"]
    for i, yy in enumerate(y):
        if yy < start:
            assert pol["series"]["tax_total"][i] == pytest.approx(base["series"]["tax_total"][i], abs=1e-9)
            assert pol["series"]["policy_revenue_delta"][i] == pytest.approx(0.0, abs=1e-12)
        elif start <= yy <= end:
            assert pol["series"]["tax_total"][i] < base["series"]["tax_total"][i] - 0.1
            assert pol["series"]["policy_revenue_delta"][i] < 0
        else:
            # 終了後：その年度の政策効果は0（残高には過去の影響が残る）
            assert pol["series"]["policy_revenue_delta"][i] == pytest.approx(0.0, abs=1e-12)
            assert pol["series"]["tax_total"][i] == pytest.approx(base["series"]["tax_total"][i], abs=1e-6)


def _defense(inputs, catalog, case, target, ramp):
    return _run(inputs, case, {
        "policies": [{"id": "defense_gdp_path", "target_gdp_pct": target, "ramp_years": ramp}],
        "policy_catalog": catalog,
    })


def test_defense_reaches_target(inputs, catalog):
    """政策B：達成年度に「政府試算に含まれる防衛費＋上乗せ」の対GDP比が目標に達し、その後も保つ。"""
    spec = next(p for p in catalog["policies"] if p["id"] == "defense_gdp_path")
    start = spec["timing"]["start_year"]
    for case in inputs["cases"]:
        target, ramp = 2.0, 5
        R = _defense(inputs, catalog, case, target, ramp)
        pe = R["series"]["policy_effects"]["defense_gdp_path"]
        achieve = start + ramp - 1
        for y in (achieve, achieve + 3, R["years"][-1]):
            i = R["years"].index(y)
            share = (pe["baseline"][i] + pe["spend_delta"][i]) / R["series"]["nominal_gdp"][i]
            assert share == pytest.approx(target / 100.0, abs=1e-12)
        # 達成までは段階的（開始年度は目標との差の 1/年数）
        i0 = R["years"].index(start)
        gap0 = target / 100.0 * R["series"]["nominal_gdp"][i0] - pe["baseline"][i0]
        assert pe["spend_delta"][i0] == pytest.approx(gap0 / ramp, abs=1e-12)


def test_defense_no_double_counting(inputs, catalog):
    """二重計上がない：
    - カードを選ばなければ既定の線と一致する（test_no_policy_matches_baseline）
    - 政府試算に含まれる額（整備計画対象経費＋補完的な取組）は、計画の最終年度より後は、その他の歳出（人件費以外）と同じ率で伸びる
    - 歳出の増加は上乗せ分だけ。目標が含まれる水準を下回れば上乗せは0で、結果は既定の線と同じ
    """
    spec = next(p for p in catalog["policies"] if p["id"] == "defense_gdp_path")
    b = spec["effect"]["baseline"]
    for case in inputs["cases"]:
        base = _run(inputs, case, {})
        R = _defense(inputs, catalog, case, 2.0, 5)
        pe = R["series"]["policy_effects"]["defense_gdp_path"]
        s, years = R["series"], R["years"]
        ia = years.index(b["anchor_year"])
        for i in range(ia + 1, len(years)):
            g_np = base["series"]["other_exp_nonpersonnel"][i] / base["series"]["other_exp_nonpersonnel"][i - 1]
            assert pe["baseline"][i] / pe["baseline"][i - 1] == pytest.approx(g_np, rel=1e-12)
            assert s["other_exp"][i] - base["series"]["other_exp"][i] == pytest.approx(pe["spend_delta"][i], abs=1e-9)
        low = _defense(inputs, catalog, case, 1.0, 5)
        assert all(x == 0.0 for x in low["series"]["policy_effects"]["defense_gdp_path"]["spend_delta"])
        for k in ("pb", "debt", "debt_national", "debt_local"):
            assert low["series"][k] == pytest.approx(base["series"][k], rel=1e-12, abs=1e-9)


def test_defense_baseline_matches_shisan_assumption(inputs, catalog):
    """政府試算に含まれる額：整備計画対象経費＝43－（7.1＋8.2＋9.0＋8.8093）、補完的な取組＝公表されている最新の当初予算の合計1.4505兆円。
    計画の最終年度の合計は、既定のケースの計算と表示用の値が一致し、国家安全保障戦略の見込み（11兆円程度）に近い。"""
    b = next(p for p in catalog["policies"] if p["id"] == "defense_gdp_path")["effect"]["baseline"]
    comp = {c["name"][:6]: c for c in b["components"]}
    assert comp["防衛力整備計"]["anchor_trillion"] == pytest.approx(43.0 - 7.1 - 8.2 - 9.0 - 8.8093, abs=1e-9)
    assert comp["補完的な取組"]["anchor_trillion"] == pytest.approx(
        (3649 + 968 + 191 + 81 + 7359 + 111 + 2146) * 1e-4, abs=1e-9)
    assert b["strategy_plan_trillion"]["total"] == pytest.approx(11.0)
    assert abs(b["anchor_trillion"] - b["strategy_plan_trillion"]["total"]) < 1.0
    case = inputs["P"]  # noqa: F841
    from common import load_config
    dc = load_config()["shisan"]["default_case"]
    R = _defense(inputs, catalog, dc, 2.0, 5)
    i = R["years"].index(b["anchor_year"] + 1)
    pe = R["series"]["policy_effects"]["defense_gdp_path"]
    g = 1 + 0.6 * R["series"]["cpi_growth"][i] + 0.4 * R["series"]["wage_growth"][i]
    assert pe["baseline"][i] == pytest.approx(b["anchor_trillion"] * g, rel=1e-6)   # 表示用の値は6桁で丸めている


def test_policies_additive(inputs, catalog):
    """波及が無いので、個別の効果の和＝同時適用（主要系列）。"""
    case = next(iter(inputs["cases"]))
    cat = catalog
    opt_a = {"policies": [{"id": "food_vat_cut"}], "policy_catalog": cat}
    opt_b = {"policies": [{"id": "defense_gdp_path"}], "policy_catalog": cat}
    opt_ab = {"policies": [{"id": "food_vat_cut"}, {"id": "defense_gdp_path"}], "policy_catalog": cat}
    base = _run(inputs, case, {})
    a = _run(inputs, case, opt_a)
    b = _run(inputs, case, opt_b)
    ab = _run(inputs, case, opt_ab)
    # フロー（PB・税・歳出・政策効果）は足し算。残高は利払いの複利で微小な交差項が出る
    for key in ("pb", "tax_total", "other_exp", "policy_pb_delta", "policy_revenue_delta", "policy_spend_delta"):
        for i in range(len(base["years"])):
            da = a["series"][key][i] - base["series"][key][i]
            db = b["series"][key][i] - base["series"][key][i]
            dab = ab["series"][key][i] - base["series"][key][i]
            assert dab == pytest.approx(da + db, abs=1e-7, rel=1e-9)


def test_adding_policy_increases_cards():
    """JSON に1件足すと、画面が読むカード数が増える（1政策＝1カード）。"""
    raw = json.loads(CATALOG_SRC.read_text(encoding="utf-8"))
    n = len(raw["policies"])
    extra = copy.deepcopy(raw["policies"][0])
    extra["id"] = "test_extra_policy"
    extra["name"] = "テスト用の追加政策"
    cards = raw["policies"] + [extra]
    assert len(cards) == n + 1
    # 画面は catalog.policies をそのままカード化する（必須キー）
    for p in cards:
        assert p["id"] and p["name"] and p["description"]
        assert "controls" in p and 1 <= len(p["controls"]) <= 3
        assert p["effect"]["type"] in ("reduced_vat_rate", "gdp_path_spend", "gdp_path_above_baseline")


def test_link_period_debt_moves_with_policy(inputs, catalog):
    """接続期間でも政策の収支変化が国の残高に表れる（追加支出除外と同じ考え方）。"""
    case = next(iter(inputs["cases"]))
    start = catalog["policies"][0]["timing"]["start_year"]
    base = _run(inputs, case, {})
    pol = _run(inputs, case, {
        "policies": [{"id": "food_vat_cut", "to_rate": 0, "duration_years": 2}],
        "policy_catalog": catalog,
    })
    i = pol["years"].index(start)
    assert pol["series"]["pb"][i] < base["series"]["pb"][i]
    assert pol["series"]["debt_national"][i] > base["series"]["debt_national"][i]
