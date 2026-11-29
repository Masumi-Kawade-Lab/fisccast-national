"""データの取得（台帳1章 S1-01〜S1-17）。

sources.toml の一覧を取得して raw/ に保存し、raw/manifest.csv に
URL・取得日時・SHA-256・サイズ・HTTPの状態・Last-Modified を記録する。

使い方:
    uv run python engine/python/fetch.py            # 未取得のものだけ取得
    uv run python engine/python/fetch.py --force    # すべて取り直す
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import sys
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

MODEL_DIR = Path(__file__).resolve().parents[2]
MANIFEST_FIELDS = [
    "id", "url", "path", "fetched_at", "sha256", "bytes",
    "http_status", "last_modified", "content_type", "note",
]
USER_AGENT = "FiscCast-National-fetch/0.1 (research data collection)"


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_manifest(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def write_manifest(path: Path, rows: list[dict]) -> None:
    rows = sorted(rows, key=lambda r: (r["id"], r["path"]))
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=MANIFEST_FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in MANIFEST_FIELDS})


def record_local(rows: list[dict], sid: str, url: str, rel: str, dest: Path, note: str,
                 status: str = "local", last_modified: str = "", ctype: str = "") -> None:
    """既存ファイル（手作業の転記CSVなど）を台帳に記録する。"""
    rows[:] = [r for r in rows if r["path"] != rel]
    rows.append({
        "id": sid, "url": url, "path": rel,
        "fetched_at": dt.datetime.fromtimestamp(dest.stat().st_mtime).isoformat(timespec="seconds"),
        "sha256": sha256_of(dest), "bytes": str(dest.stat().st_size),
        "http_status": status, "last_modified": last_modified, "content_type": ctype, "note": note,
    })


def fetch_one(url: str, dest: Path) -> tuple[int, str, str]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = resp.read()
        status = resp.status
        lm = resp.headers.get("Last-Modified", "")
        ct = resp.headers.get("Content-Type", "")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return status, lm, ct


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)

    cfg = tomllib.loads((MODEL_DIR / "config.toml").read_text(encoding="utf-8"))
    raw_dir = MODEL_DIR / cfg["paths"]["raw"]
    sources = tomllib.loads((MODEL_DIR / "sources.toml").read_text(encoding="utf-8"))["source"]
    manifest_path = raw_dir / "manifest.csv"
    rows = read_manifest(manifest_path)
    today = dt.date.today().strftime("%Y%m%d")
    failures = []

    for s in sources:
        dest_rel_template = s["dest"]
        # 日付付きの保存先は、既に同じ型のファイルがあればそれを使う（--force で取り直す）
        if "{fetch_date}" in dest_rel_template and not args.force:
            prefix = dest_rel_template.split("{fetch_date}")[0]
            existing = [r for r in rows if r["path"].startswith(prefix) and r["url"] == s["url"]]
            if existing and (raw_dir / existing[-1]["path"]).exists():
                print(f"skip  {s['id']:7s} {existing[-1]['path']}")
                continue
        rel = dest_rel_template.replace("{fetch_date}", today)
        dest = raw_dir / rel
        if dest.exists() and not args.force:
            print(f"skip  {s['id']:7s} {rel}")
            continue
        try:
            status, lm, ct = fetch_one(s["url"], dest)
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            print(f"FAIL  {s['id']:7s} {s['url']}  ({e})", file=sys.stderr)
            failures.append((s["id"], s["url"], str(e)))
            continue
        rows = [r for r in rows if r["path"] != rel]
        rows.append({
            "id": s["id"], "url": s["url"], "path": rel,
            "fetched_at": dt.datetime.now().isoformat(timespec="seconds"),
            "sha256": sha256_of(dest), "bytes": str(dest.stat().st_size),
            "http_status": str(status), "last_modified": lm, "content_type": ct,
            "note": s.get("note", ""),
        })
        print(f"ok    {s['id']:7s} {rel}  ({dest.stat().st_size:,} bytes, {ct})")

    # 手作業で転記したファイル（raw/ の中の manual_*.csv）も台帳に載せる
    for p in sorted(raw_dir.rglob("manual_*.csv")):
        rel = p.relative_to(raw_dir).as_posix()
        record_local(rows, "manual", "", rel, p, "手作業の転記（各行に出典の頁を記載）")

    write_manifest(manifest_path, rows)
    print(f"manifest: {manifest_path} ({len(rows)} rows)")
    if failures:
        print("取得できなかったもの:", file=sys.stderr)
        for f in failures:
            print("  ", *f, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
