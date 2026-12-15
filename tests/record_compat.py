"""固定した入力とシードの組を解き、出力を tests/compat_outputs.json に記録する。

test_compat.py は、今のソルバーの出力がこの記録と一致することを確かめる（docs/requirements.md ソルバー要件 10）。
出力が変わる変更を意図して入れたときは、solver.COMPAT を 1 増やしてから次のコマンドで記録し直す。

    python tests/record_compat.py
"""

import json
from pathlib import Path

import solver
from solver import CMax, solve

OUTPUTS = Path(__file__).with_name("compat_outputs.json")

# (d, L, periodic, rho, seed, T)
CASES = [
    (2, 8, False, 0.16, 1, 4),
    (2, 10, True, 0.2, 2, None),
    (2, 12, False, 0.2, 3, 1),
    (3, 4, False, 0.1, 4, 4),
    (3, 5, True, 0.12, 5, 2),
    (4, 3, False, 0.05, 6, 4),
    (4, 4, False, 0.05, 7, 2),
]


def output(d: int, L: int, periodic: bool, rho: float, seed: int, T: int | None) -> dict:
    r = solve(d, L, periodic, rho, seed, T)
    c_max = r.c_max.value if isinstance(r.c_max, CMax) else r.c_max
    return {"d": d, "L": L, "periodic": periodic, "rho": rho, "seed": seed, "T": T,
            "c_max": c_max, "hardest": sorted(r.hardest), "alpha": r.alpha}


def main() -> None:
    doc = {"compat": solver.COMPAT, "cases": [output(*case) for case in CASES]}
    OUTPUTS.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"{OUTPUTS} を書いた")


if __name__ == "__main__":
    main()
