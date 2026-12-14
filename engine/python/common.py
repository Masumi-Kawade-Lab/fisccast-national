"""共通の部品：設定の読み込み、台帳（manifest）からのファイルの特定、JSONの書き出し。

このモジュールにも、年の数字を直接書かない（年は config.toml から読む）。
"""
from __future__ import annotations

import csv
import hashlib
import json
import tomllib
from pathlib import Path

MODEL_DIR = Path(__file__).resolve().parents[2]


def load_config(model_dir: Path = MODEL_DIR) -> dict:
    return tomllib.loads((model_dir / "config.toml").read_text(encoding="utf-8"))


def raw_dir(cfg: dict, model_dir: Path = MODEL_DIR) -> Path:
    return model_dir / cfg["paths"]["raw"]


def build_dir(cfg: dict, model_dir: Path = MODEL_DIR) -> Path:
    return model_dir / cfg["paths"]["build"]


def read_manifest(cfg: dict, model_dir: Path = MODEL_DIR) -> list[dict]:
    path = raw_dir(cfg, model_dir) / "manifest.csv"
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


# 公開配布しない資料。手元に無いときはハッシュ検証を飛ばし、fetch.py で取得できる旨を示す。
# （転載に事前連絡が必要な参議院『立法と調査』など。export_public.NO_REDISTRIBUTE と同趣旨）
OPTIONAL_RAW = {
    "S2-20": "配布対象外のため無い。fetch.py で取得できる",
}


def find_raw(cfg: dict, source_id: str, contains: str = "", model_dir: Path = MODEL_DIR,
             allow_missing: bool = False) -> tuple[Path | None, dict]:
    """台帳の ID（例 'S1-04'）と、パスに含まれる文字列（版の名前など）でファイルを特定する。

    同じ ID で複数ある場合（取得日の違う版）は、取得日時が最も新しいものを使う。
    allow_missing=True、または OPTIONAL_RAW に載る ID でファイルが無いときは、
    検証を飛ばして (None, row) を返す（あればハッシュは検証する）。
    """
    rows = [r for r in read_manifest(cfg, model_dir)
            if source_id in r["id"].split(",") and contains in r["path"]]
    if not rows:
        raise FileNotFoundError(f"manifest に {source_id} ({contains}) がない。fetch.py を先に実行する")
    rows.sort(key=lambda r: r["fetched_at"])
    row = rows[-1]
    path = raw_dir(cfg, model_dir) / row["path"]
    optional = allow_missing or source_id in OPTIONAL_RAW
    if not path.is_file():
        if optional:
            why = OPTIONAL_RAW.get(source_id, "手元にない。fetch.py で取得できる")
            print(f"skip verify {source_id} {row['path']}: {why}")
            return None, row
        raise FileNotFoundError(f"{path} がない。fetch.py を先に実行する")
    if sha256_of(path) != row["sha256"]:
        raise ValueError(f"{path} のハッシュ値が manifest と一致しない")
    return path, row


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def to_float(v) -> float | None:
    """表の値を数値にする。'▲1.2'、'(▲0.0)'、'(0.8)'、'1,234.5 ' などに対応する。"""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(",", "").replace("（", "(").replace("）", ")")
    s = s.strip("()").strip()
    if s in ("", "-", "―", "ー", "***", "…"):
        return None
    neg = s.startswith("▲") or s.startswith("△")
    s = s.lstrip("▲△").strip()
    try:
        x = float(s)
    except ValueError:
        return None
    return -x if neg else x


def write_json(path: Path, obj) -> None:
    """毎回同じバイト列になるように書き出す（キーの順を固定、時刻を入れない）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=True, allow_nan=False)
    path.write_text(text + "\n", encoding="utf-8", newline="\n")


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))
