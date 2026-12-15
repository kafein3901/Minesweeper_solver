import json

import pytest
from record_compat import OUTPUTS, output

import solver

RECORDED = json.loads(OUTPUTS.read_text(encoding="utf-8"))
REDO = "出力を意図して変えたなら、solver.COMPAT を 1 増やして python tests/record_compat.py で記録し直す"


def test_compat_matches_the_recorded_outputs():
    assert solver.COMPAT == RECORDED["compat"], f"COMPAT が記録と違う。{REDO}"


@pytest.mark.parametrize("recorded", RECORDED["cases"], ids=lambda c: f"d{c['d']}-L{c['L']}-seed{c['seed']}")
def test_same_input_and_seed_give_the_recorded_output(recorded):
    inputs = {k: recorded[k] for k in ("d", "L", "periodic", "rho", "seed", "T")}
    assert output(**inputs) == recorded, f"出力が記録と違う。{REDO}"
