"""raw/ の各ファイルを読む関数。

表の位置（行・列の番号）ではなく、見出しの文字列で探す（設計書11.1節「位置の変化に強くする」）。
年の数字はコードに書かず、表の見出しから読み取る。
"""
from __future__ import annotations

import csv
import re
import unicodedata
from pathlib import Path

import openpyxl
import xlrd

from common import to_float

YEAR_RE = re.compile(r"(?<!\d)(\d{4})(?!\d)")


def norm(s) -> str:
    """全角・半角と空白の違いをならした文字列。"""
    if s is None:
        return ""
    s = unicodedata.normalize("NFKC", str(s))
    return re.sub(r"\s+", "", s)


# ---------------------------------------------------------------- 政府試算 計数表
def _year_row(ws, r: int) -> dict[int, int] | None:
    """その行が「年度」の見出し行なら {列番号: 年} を返す。"""
    if not norm(ws.cell(r, 1).value).startswith("年度"):
        return None
    cols = {}
    for c in range(2, ws.max_column + 1):
        v = ws.cell(r, c).value
        if isinstance(v, (int, float)) and float(v).is_integer():
            cols[c] = int(v)
    return cols or None


def read_shisan_macro(path: Path, case_labels: dict[str, str]) -> dict[str, dict[str, dict[int, float]]]:
    """シート「計数表 (長期)」を読む。戻り値は {ケース: {系列名: {年: 値}}}。"""
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = next(wb[s] for s in wb.sheetnames if norm(s).startswith("計数表(長期)"))
    label_to_case = {norm(v): k for k, v in case_labels.items()}
    out: dict[str, dict] = {}
    case = None
    years = None
    for r in range(1, ws.max_row + 1):
        b = norm(ws.cell(r, 2).value)
        if b in label_to_case:
            case = label_to_case[b]
            out[case] = {}
            years = None
            continue
        yr = _year_row(ws, r)
        if yr:
            years = yr
            continue
        a = norm(ws.cell(r, 1).value)
        if case and years and a:
            out[case][a] = {y: to_float(ws.cell(r, c).value) for c, y in years.items()}
    missing = set(case_labels) - set(out)
    if missing:
        raise ValueError(f"計数表(長期)にケースが見つからない: {missing}")
    return out


SECTION_KEYS = [
    ("(参考)【国・地方の財政の姿】", "nl_incl"),
    ("【国・地方の財政の姿】", "nl"),
    ("【国の一般会計の姿】", "ga"),
    ("【地方の普通会計の姿】", "local"),
]


def read_shisan_detail(path: Path, sheet_key: str) -> dict[str, dict[int, float]]:
    """シート「財政の詳細計数表（{ケース}・長期）」を読む。

    戻り値のキーは「区分/項目/内訳」の形（例 'ga/歳出/社会保障関係費'、'nl/基礎的財政収支/国'）。
    「（対名目GDP比）」の行は、直前の項目のキーに '#gdp' を付ける。
    """
    wb = openpyxl.load_workbook(path, data_only=True)
    names = [s for s in wb.sheetnames if norm(s).startswith("財政の詳細計数表") and norm(sheet_key) in norm(s)]
    if len(names) != 1:
        raise ValueError(f"詳細計数表のシートが特定できない: {sheet_key} -> {names}")
    ws = wb[names[0]]
    out: dict[str, dict[int, float]] = {}
    section = None
    years = None
    path_a = path_b = None
    last_key = None
    for r in range(1, ws.max_row + 1):
        a = norm(ws.cell(r, 1).value)
        for head, key in SECTION_KEYS:
            if a.startswith(norm(head)):
                section, years, path_a, path_b, last_key = key, None, None, None, None
                break
        else:
            yr = _year_row(ws, r)
            if yr:
                years = yr
                continue
            if not (section and years):
                continue
            b = norm(ws.cell(r, 2).value)
            c3 = norm(ws.cell(r, 3).value)
            if a:
                path_a, path_b = a.strip("()"), None
                key = f"{section}/{path_a}"
            elif b:
                if b.startswith("(対名目GDP比"):
                    key = f"{last_key}#gdp"
                else:
                    path_b = b.strip("()")
                    key = f"{section}/{path_a}/{path_b}"
            elif c3:
                key = f"{section}/{path_a}/{path_b}/{c3}" if path_b else f"{section}/{path_a}/{c3}"
            else:
                continue
            # 値の列は年の見出しの列。内訳の行（列C）では最初の年の列に値がずれて入ることはない
            vals = {y: to_float(ws.cell(r, c).value) for c, y in years.items()}
            if all(v is None for v in vals.values()):
                continue
            out[key] = vals
            if not key.endswith("#gdp"):
                last_key = key
    return out


# ---------------------------------------------------------------- ESRI 四半期速報 CSV
FY_RE = re.compile(r"^(\d{4})/4-3\.?$")


def read_qe_fy(path: Path, col: int = 1) -> dict[int, float]:
    """年度の表（'YYYY/4-3.' の行）から、指定した列の値を読む。単位は表のまま。"""
    out = {}
    with path.open(encoding="cp932", newline="") as f:
        for row in csv.reader(f):
            if row and FY_RE.match(row[0].strip()):
                y = int(FY_RE.match(row[0].strip()).group(1))
                v = to_float(row[col]) if len(row) > col else None
                if v is not None:
                    out[y] = v
    return out


# ---------------------------------------------------------------- 財務省 一般会計税収の推移
def read_zeisyu(path: Path) -> dict[int, dict[str, float]]:
    """{年度: {'total','income','corporate','consumption'}}（億円）。"""
    wb = xlrd.open_workbook(str(path))
    sh = wb.sheet_by_index(0)
    head_row = None
    for r in range(sh.nrows):
        if any(norm(sh.cell_value(r, c)) == "一般会計税収" for c in range(sh.ncols)):
            head_row = r
            break
    if head_row is None:
        raise ValueError("一般会計税収の見出しがない")
    heads = {norm(sh.cell_value(head_row, c)): c for c in range(sh.ncols)}
    cols = {"total": heads["一般会計税収"], "income": heads["所得税収"],
            "corporate": heads["法人税収"], "consumption": heads["消費税収"]}
    out = {}
    for r in range(head_row + 1, sh.nrows):
        yv = None
        for c in range(cols["total"]):
            v = sh.cell_value(r, c)
            if isinstance(v, float) and v > 1000:   # 西暦の列（和暦の列は小さい数）
                yv = int(v)
        if yv is None:
            continue
        out[yv] = {k: to_float(sh.cell_value(r, c)) for k, c in cols.items()}
    return out


# ---------------------------------------------------------------- ESRI 年次推計 付表6
def read_esri_s6(path: Path, year: int) -> dict[str, dict[str, float]]:
    """{部門: {項目: 値}}（10億円）。部門は '中央政府','地方政府','社会保障基金'。"""
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb.worksheets[0]
    year_row = sector_row = None
    for r in range(1, 12):
        texts = [norm(ws.cell(r, c).value) for c in range(1, ws.max_column + 1)]
        if any(f"({year})" in t for t in texts):
            year_row = r
        if "中央政府" in texts:
            sector_row = r
    if year_row is None or sector_row is None:
        raise ValueError(f"付表6に {year} 年度の列がない")
    start = next(c for c in range(1, ws.max_column + 1) if f"({year})" in norm(ws.cell(year_row, c).value))
    # 年の見出しは部門の列のまとまりの中ほどにある。その左で最も近い「中央政府」から4列を使う
    begin = max(c for c in range(1, start + 1) if norm(ws.cell(sector_row, c).value) == "中央政府")
    sec_cols = {}
    for c in range(begin, begin + 4):
        sec_cols[norm(ws.cell(sector_row, c).value)] = c
    out = {s: {} for s in sec_cols}
    for r in range(sector_row + 1, ws.max_row + 1):
        label = norm(ws.cell(r, 1).value) + norm(ws.cell(r, 2).value)
        if not label or label.startswith("(注)") or label.startswith("一般政府内の"):
            if label.startswith("一般政府内の"):
                break
            continue
        for s, c in sec_cols.items():
            v = ws.cell(r, c).value
            if isinstance(v, (int, float)):
                out[s].setdefault(label, float(v))
    return out


def read_esri_gfs(path: Path, year: int, sheet_index: int = 0) -> dict[str, dict[str, float]]:
    """付表6(2)（GFS形式）。{部門: {項目（空白を除いた見出し）: 値}}（10億円）。"""
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb.worksheets[sheet_index]
    year_row = next(r for r in range(1, 10)
                    if any(f"({year})" in norm(ws.cell(r, c).value) for c in range(1, ws.max_column + 1)))
    sector_row = next(r for r in range(year_row, year_row + 4)
                      if any(norm(ws.cell(r, c).value) == "中央政府" for c in range(1, ws.max_column + 1)))
    start = next(c for c in range(1, ws.max_column + 1) if f"({year})" in norm(ws.cell(year_row, c).value))
    begin = max(c for c in range(1, start + 1) if norm(ws.cell(sector_row, c).value) == "中央政府")
    sec_cols = {norm(ws.cell(sector_row, c).value): c for c in range(begin, begin + 5)}
    out = {s: {} for s in sec_cols}
    for r in range(sector_row + 1, ws.max_row + 1):
        label = norm(ws.cell(r, 1).value)
        if not label:
            continue
        for s, c in sec_cols.items():
            v = to_float(ws.cell(r, c).value)
            if v is not None:
                out[s].setdefault(label, v)
    return out


# ---------------------------------------------------------------- 社人研 将来推計人口 表1-9
def read_ipss_pop(path: Path) -> dict[int, dict[int, float]]:
    """{年: {年齢: 人口（千人）}}。最上位は「105歳以上」を105として返す。"""
    wb = openpyxl.load_workbook(path, data_only=True)
    out = {}
    for ws in wb.worksheets:
        title = " ".join(str(ws.cell(r, c).value or "") for r in (1, 2) for c in (1, 2))
        m = re.search(r"\((\d{4})\)年", unicodedata.normalize("NFKC", title))
        if not m:
            raise ValueError(f"{ws.title}: 年が読み取れない")
        y = int(m.group(1))
        ages = {}
        for r in range(4, ws.max_row + 1):
            for ac, vc in ((1, 2), (6, 7)):
                a = norm(ws.cell(r, ac).value)
                v = ws.cell(r, vc).value
                mm = re.match(r"^(\d+)\+?$", a)
                if mm and isinstance(v, (int, float)):
                    ages[int(mm.group(1))] = float(v)
        out[y] = ages
    return out


# ---------------------------------------------------------------- 統計局 人口推計 第1表
def read_stat_pop(path: Path) -> dict[int, float]:
    """{年齢: 総人口（千人）}。「100歳以上」は100。"""
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb.worksheets[0]
    # 左右2段組。年齢の列と、その右隣の「総人口 男女計」の列
    age_cols = []
    for c in range(1, ws.max_column + 1):
        for r in range(9, 16):
            t = norm(ws.cell(r, c).value)
            if re.match(r"^\d+歳$", t):
                age_cols.append(c)
                break
    ages = {}
    for ac in age_cols:
        for r in range(1, ws.max_row + 1):
            t = norm(ws.cell(r, ac).value)
            mm = re.match(r"^(\d+)(歳|歳以上)?$", t)
            v = ws.cell(r, ac + 1).value
            if mm and isinstance(v, (int, float)):
                ages[int(mm.group(1))] = float(v)
    return ages


# ---------------------------------------------------------------- 社人研 社会保障費用統計
def _ipss_year_row(ws, year: int) -> int:
    for r in range(1, ws.max_row + 1):
        v = ws.cell(r, 2).value
        if isinstance(v, (int, float)) and int(v) == year:
            return r
    raise ValueError(f"{ws.title}: {year} 年度の行がない")


def read_ipss_benefit_by_function(path: Path, year: int) -> dict[str, float]:
    """第13表 機能別社会保障給付費（億円）。"""
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb.worksheets[0]
    head_row = next(r for r in range(1, 15) if norm(ws.cell(r, 4).value) == "合計")
    r = _ipss_year_row(ws, year)
    out = {}
    for c in range(4, ws.max_column + 1):
        h = norm(ws.cell(head_row, c).value)
        v = ws.cell(r, c).value
        if h and isinstance(v, (int, float)):
            out[h] = float(v)
    return out


def read_ipss_revenue(path: Path, year: int) -> dict[str, float]:
    """第14表 社会保障財源（億円）。'国庫負担'、'他の公費負担' などを返す。"""
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb.worksheets[0]
    r = _ipss_year_row(ws, year)
    out = {}
    for c in range(4, ws.max_column + 1):
        h = norm(ws.cell(8, c).value) or norm(ws.cell(7, c).value)
        v = ws.cell(r, c).value
        if not isinstance(v, (int, float)):
            continue
        if h in out:          # 右側の「構成割合」の表は読まない
            break
        out[h] = float(v)
    return out


# ---------------------------------------------------------------- 財務省 国債等の現在高（四半期末）
def read_gbb_general_bonds(path: Path) -> dict[str, float]:
    """普通国債の残高（億円）を {'R7.3末' のような見出し: 値} で返す。"""
    wb = xlrd.open_workbook(str(path))
    sh = wb.sheet_by_index(0)
    head_r = next(r for r in range(sh.nrows) if "区分" in norm(sh.cell_value(r, 0)))
    row_r = next(r for r in range(sh.nrows) if norm(sh.cell_value(r, 1)).startswith("普通国債"))
    out = {}
    for c in range(3, sh.ncols):
        h = str(sh.cell_value(head_r, c)).split()[0] if sh.cell_value(head_r, c) else ""
        v = sh.cell_value(row_r, c)
        if h and isinstance(v, float):
            out[h] = v
    return out


# ---------------------------------------------------------------- 手作業の転記
def read_manual_csv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as f:
        lines = [l for l in f if not l.startswith("#")]
    return list(csv.DictReader(lines))


# ---------------------------------------------------------------- 社会保障費用統計 集計表2（制度別の財源）
def read_ipss_syukei2(path: Path) -> dict[str, dict[str, float]]:
    """{制度名: {'国庫負担','他の公費負担','収入合計'}}（百万円）。集計表2①（社会保障給付費収支表）の行。

    列は見出しの文字列（'国庫負担'・'他の公費負担'・'収入合計'）で探す。'－' は0とする。
    """
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb.worksheets[0]
    rows = list(ws.iter_rows(values_only=True))
    head = None
    for r_i, r in enumerate(rows):
        names = [norm(v) if isinstance(v, str) else "" for v in r]
        if "国庫負担" in names and "他の公費負担" in names:
            head = (r_i, names)
            break
    if head is None:
        raise ValueError("集計表2の見出しがない")
    r_i, names = head
    col = {k: names.index(k) for k in ("国庫負担", "他の公費負担")}
    total_c = None
    for r in rows[r_i:r_i + 3]:
        for c, v in enumerate(r):
            if isinstance(v, str) and norm(v) == "収入合計":
                total_c = c
    if total_c is None:
        raise ValueError("集計表2の「収入合計」の列がない")
    col["収入合計"] = total_c
    out = {}
    for r in rows[r_i + 1:]:
        name = r[1]
        if not isinstance(name, str):
            continue
        vals = {}
        for k, c in col.items():
            v = r[c]
            vals[k] = 0.0 if (v is None or (isinstance(v, str) and norm(v) in ("－", "-", "ー"))) else float(v)
        if any(isinstance(r[c], (int, float)) for c in col.values()):
            out[norm(name)] = vals
    return out


# ---------------------------------------------------------------- 財務省 財政統計 第4表（一般会計歳入 主要科目別決算）
def read_mof_stat04(path: Path, era_offsets: dict[str, int]) -> dict[int, dict[str, float]]:
    """{年度: {'公債金','前年度剰余金受入','合計'}}（百万円）。列は見出しの文字列で探す。

    era_offsets は和暦の元年の前年（config.toml の [calendar]）。和暦n年度＝era_offsets[元号]＋n。
    """
    ERA_BASE = era_offsets
    wb = openpyxl.load_workbook(path, data_only=True)
    ws = wb.worksheets[0]
    rows = list(ws.iter_rows(values_only=True))
    col = {}
    for r in rows[:10]:
        for c, v in enumerate(r):
            if isinstance(v, str):
                t = norm(v)
                for key in ("公債金", "前年度剰余金受入", "合計"):
                    if t == key and key not in col:
                        col[key] = c
    if set(col) != {"公債金", "前年度剰余金受入", "合計"}:
        raise ValueError(f"第4表の見出しが見つからない: {col}")
    out, era = {}, None
    for r in rows:
        if isinstance(r[0], str) and norm(r[0]) in ERA_BASE:
            era = norm(r[0])
        y = r[1]
        if era is None or y is None:
            continue
        y = norm(str(y))
        n = 1 if y == "元" else (int(y) if y.isdigit() else None)
        if n is None or not isinstance(r[col["合計"]], (int, float)):
            continue
        out[ERA_BASE[era] + n] = {k: float(r[c]) for k, c in col.items()}
    return out
