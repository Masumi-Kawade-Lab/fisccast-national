"""コードに4桁の年が直接書かれていないこと、同じ raw/ と config.toml から毎回同じ build/ ができること。"""
import re
from pathlib import Path

import pytest

from common import MODEL_DIR, build_dir, load_config, sha256_of

# 19xx・20xx の4桁の数（前後が数字でないもの）
YEAR_LITERAL = re.compile(r"(?<![\d.])(19|20)\d{2}(?![\d])")
CODE_DIRS = [(MODEL_DIR / "engine" / "python", "*.py"), (MODEL_DIR / "engine" / "tests", "*.py"), (MODEL_DIR / "web", "*.js")]


def test_no_hardcoded_years_in_code():
    hits = []
    for d, pattern in CODE_DIRS:
        for p in sorted(d.rglob(pattern)):
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                if YEAR_LITERAL.search(line):
                    hits.append(f"{p.relative_to(MODEL_DIR)}:{n}: {line.strip()}")
    assert not hits, "コードに年の数字がある:\n" + "\n".join(hits)


def test_config_has_required_keys():
    cfg = load_config()
    for k in ("base_year", "gdp_vintage", "shisan_vintage", "horizon"):
        assert k in cfg
    assert cfg["base_year"] < cfg["horizon"]


def _files(root: Path):
    return {p.relative_to(root).as_posix(): sha256_of(p) for p in sorted(root.rglob("*.json"))}


def test_build_is_reproducible(tmp_path):
    """較正を2回別の場所で実行し、同じバイト列の JSON ができること。build/ にあるものとも一致すること。"""
    import calibrate
    a = calibrate.run(tmp_path / "a")
    b = calibrate.run(tmp_path / "b")
    fa, fb = _files(a), _files(b)
    assert fa == fb and len(fa) >= 9
    cfg = load_config()
    current = _files(build_dir(cfg))
    current = {k: v for k, v in current.items() if k in fa}
    assert current == fa, "build/ が raw/ と config.toml から作り直したものと一致しない（calibrate.py を実行し直す）"


def test_optional_sangiin_pdf_skips_when_missing(monkeypatch, capsys):
    """参議院PDFが無いとき：検証を飛ばし、skip verify を表示する（実ファイルの有無に依存しない）。"""
    from common import find_raw, load_config, read_manifest

    cfg = load_config()
    row_m = next(r for r in read_manifest(cfg) if "S2-20" in r["id"].split(","))
    real_is_file = Path.is_file

    def fake_is_file(self):
        if self.name == "sangiin_20260303069.pdf":
            return False
        return real_is_file(self)

    monkeypatch.setattr(Path, "is_file", fake_is_file)
    missing, row = find_raw(cfg, "S2-20")
    assert missing is None
    assert row["path"] == row_m["path"]
    out = capsys.readouterr().out
    assert "skip verify S2-20" in out
    assert "配布対象外のため無い" in out


def test_optional_sangiin_pdf_verifies_when_present():
    """参議院PDFがあるときだけ：実在パスと manifest のハッシュ一致を確かめる。"""
    from common import find_raw, load_config, sha256_of

    cfg = load_config()
    path, row = find_raw(cfg, "S2-20")
    if path is None:
        pytest.skip("参議院PDFが手元にない（配布対象外。fetch.py で取得できる）")
    assert path.is_file()
    assert "sangiin" in path.name
    assert sha256_of(path) == row["sha256"]
