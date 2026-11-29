import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "python"))

from common import MODEL_DIR, build_dir, load_config, read_json  # noqa: E402


@pytest.fixture(scope="session")
def cfg():
    return load_config()


@pytest.fixture(scope="session")
def inputs(cfg):
    b = build_dir(cfg)
    v = cfg["shisan_vintage"]
    P = read_json(b / "params.json")
    B = read_json(b / "base_year.json")
    D = read_json(b / "demography.json")
    cases = {c: (read_json(b / "scenarios" / f"{v}_{c}.json"), read_json(b / "targets" / f"{v}_{c}.json"))
             for c in cfg["shisan"]["cases"]}
    return {"P": P, "B": B, "D": D, "cases": cases}
