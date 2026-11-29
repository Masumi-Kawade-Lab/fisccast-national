"""政策の効果（歳入・歳出の増減）を求める。engine.project から呼ぶ純粋な関数。

政策の定義は build/policies/policies.json（カタログの写し）を想定する。年の数字は
カタログ／options／params から受け取り、このファイルには書かない。
"""
from __future__ import annotations


def resolve_active(catalog: dict, selections: list | None, timing_defaults: dict) -> list[dict]:
    """画面・テストから渡された選択を、計算用の確定リストにする。"""
    if not selections:
        return []
    by_id = {p["id"]: p for p in catalog["policies"]}
    out = []
    for sel in selections:
        pid = sel["id"]
        if pid not in by_id:
            raise KeyError(f"未知の政策 id: {pid}")
        spec = by_id[pid]
        controls = {c["key"]: c["default"] for c in spec["controls"]}
        for k, v in sel.items():
            if k == "id":
                continue
            controls[k] = v
        start = spec["timing"].get("start_year")
        if start is None:
            key = spec["timing"].get("start_year_key")
            if key not in timing_defaults:
                raise KeyError(f"政策 {pid} の開始年度キーが無い: {key}")
            start = timing_defaults[key]
        item = {"id": pid, "spec": spec, "controls": controls, "start_year": int(start)}
        if "duration_years" in controls:
            item["end_year"] = item["start_year"] + int(controls["duration_years"]) - 1
        elif "ramp_years" in controls:
            item["achieve_year"] = item["start_year"] + int(controls["ramp_years"]) - 1
        out.append(item)
    return out


def deltas_for_year(active: list[dict], year: int, nominal_gdp: float, ctx: dict | None = None) -> dict:
    """1年度の政策効果。revenue_delta（税収の増減、減収は負）、spend_delta（歳出の増、正）、by_id。

    ctx は engine から渡す補助の値。いまは {"pw_hist": {年度: 物価・賃金の指数}} で、政府試算に含まれる
    安全保障関連経費の水準（物価・賃金上昇率並みで伸びる）を求めるのに使う。指数の伸びは、その他の歳出
    （人件費以外）の伸び（0.6×物価＋0.4×賃金）と同じ。
    """
    rev = 0.0
    spend = 0.0
    by_id = {}
    for item in active:
        r, s, base = _one(item, year, nominal_gdp, ctx or {})
        by_id[item["id"]] = {"revenue_delta": r, "spend_delta": s, "pb_delta": r - s, "baseline": base}
        rev += r
        spend += s
    return {"revenue_delta": rev, "spend_delta": spend, "pb_delta": rev - spend, "by_id": by_id}


def _one(item: dict, year: int, Y: float, ctx: dict) -> tuple[float, float, float]:
    et = item["spec"]["effect"]["type"]
    if et == "reduced_vat_rate":
        return _reduced_vat(item, year, Y), 0.0, 0.0
    if et == "gdp_path_spend":
        return 0.0, _gdp_path_spend(item, year, Y), 0.0
    if et == "gdp_path_above_baseline":
        base = _shisan_baseline(item, year, ctx)
        return 0.0, _above_baseline(item, year, Y, base), base
    raise ValueError(f"未知の effect.type: {et}")


def _shisan_baseline(item: dict, year: int, ctx: dict) -> float:
    """政府試算の既定の線に含まれる金額（兆円）。構成要素ごとに、起点の年度の額を物価・賃金の指数で伸ばして足す。

    起点の年度より前の年度は 0 とする（政策が効くのは起点の年度より後だけ）。
    """
    hist = ctx.get("pw_hist")
    total = 0.0
    for c in item["spec"]["effect"]["baseline"]["components"]:
        anchor = int(c["anchor_year"])
        if year < anchor:
            return 0.0
        if not hist or anchor not in hist or year not in hist:
            raise ValueError("政府試算に含まれる水準を求めるための値（pw_hist）がない")
        total += float(c["anchor_trillion"]) * hist[year] / hist[anchor]
    return total


def _above_baseline(item: dict, year: int, Y: float, base: float) -> float:
    """目標の対GDP比まで、政府試算に含まれる水準を超えて上乗せする額（兆円）。目標が水準を下回る年は0。

    上乗せ ＝ max(0, 目標×GDP － 政府試算の水準) × 達成までの割合（開始年度 1/年数 … 達成年度以降 1）。
    """
    start = item["start_year"]
    if year < start:
        return 0.0
    ramp = max(1, int(item["controls"]["ramp_years"]))
    frac = min(1.0, (year - start + 1) / ramp)
    target = float(item["controls"]["target_gdp_pct"]) / 100.0
    return frac * max(0.0, target * Y - base)


def _reduced_vat(item: dict, year: int, Y: float) -> float:
    """軽減税率対象の税率を引き下げたときの税収変化（負＝減収）。期間外は0。"""
    start, end = item["start_year"], item["end_year"]
    if year < start or year > end:
        return 0.0
    eff = item["spec"]["effect"]
    base_rate = float(eff["statutory_reduced_rate"])
    to_rate = float(item["controls"]["to_rate"])
    if to_rate > base_rate + 1e-12:
        raise ValueError("引き下げ後の税率が現行の軽減税率を超えている")
    share = float(eff["tax_base"]["gdp_share"])
    return -share * Y * (base_rate - to_rate) / 100.0


def _gdp_path_spend(item: dict, year: int, Y: float) -> float:
    """防衛費の対GDP比を目標まで引き上げる上乗せ額（兆円）。"""
    start = item["start_year"]
    if year < start:
        return 0.0
    eff = item["spec"]["effect"]
    base_share = float(eff["baseline_gdp_pct"]) / 100.0
    target_share = float(item["controls"]["target_gdp_pct"]) / 100.0
    achieve = item["achieve_year"]
    if year >= achieve:
        share = target_share
    else:
        n = max(1, achieve - start)
        t = (year - start) / n
        share = base_share + (target_share - base_share) * t
    return max(0.0, (share - base_share) * Y)
