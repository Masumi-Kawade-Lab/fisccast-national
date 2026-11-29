"""政府試算の公表値を、本モデルと同じ区分（制度ベースの国・地方の合計）の金額に組み替える。

較正（接続期間の値）と比較（要因分解）の両方で使う。区分の作り方：
  税収          = 一般会計の税収 + 地方の普通会計の税収
  その他収入    = 一般会計のその他収入
  歳出（純額）  = 一般会計のPB対象経費 + 地方税収 − 普通会計PB      （地方は「地方税以外の収入で賄われない歳出」）
  社会保障      = 起点の社会保障（公費）× 一般会計の社会保障関係費の伸び
                  （仮定：地方の社会保障の公費も国の社会保障関係費と同率で伸びる。政府試算は地方分を公表していない）
  その他の歳出  = 歳出（純額）− 社会保障        （追加財政支出を含む）
  つなぎ項目    = SNAのPB −（税収 + その他収入 − 歳出（純額））
"""
from __future__ import annotations


def gov_components(series: dict, ss_base: float) -> list[dict]:
    s = series
    ga_ss0 = s["ga_social_security"][0]
    out = []
    for k in range(len(s["pb"])):
        tax = s["ga_tax"][k] + s["local_tax"][k]
        ntr = s["ga_other_revenue"][k]
        exp = s["ga_primary_exp"][k] + s["local_tax"][k] - s["local_pb"][k]
        ss = ss_base * s["ga_social_security"][k] / ga_ss0
        oe = exp - ss
        pb = s["pb"][k]
        out.append({"tax": tax, "tax_national": s["ga_tax"][k], "tax_local": s["local_tax"][k],
                    "pb_local_ordinary": s["local_pb"][k], "ntr": ntr, "ss": ss, "oe": oe, "bridge": pb - (tax + ntr - exp), "pb": pb,
                    "pb_local": s["pb_local"][k], "pb_national": s["pb_national"][k],
                    "gdp": s["nominal_gdp"][k], "debt": s["debt"][k],
                    "debt_national": s["debt_national"][k], "debt_local": s["debt_local"][k],
                    "local_debt_service": s["local_debt_service"][k],
                    "eff": s["effective_rate_pct"][k] / 100})
    return out
