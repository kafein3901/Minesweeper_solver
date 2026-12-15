"""集計を CSV と JSON に書き出し、標準出力用の要約表を作る。"""

import csv
import json
from pathlib import Path

from .load import CMax, Source
from .stats import Group, source_order, survival, wilson

KEY_COLUMNS = ["d", "L", "boundary", "rho", "T", "solver_version", "solver_commit", "solver_dirty", "provisional", "n", "errors"]


def write_tables(groups: list[Group], sources: list[Source], out: Path) -> None:
    _write_csv(
        out / "counts.csv",
        KEY_COLUMNS + ["c_max", "count"],
        [_key_cells(g) + [_c_max_cell(v), m] for g in groups for v, m in g.counts.items()],
    )
    _write_csv(
        out / "survival.csv",
        KEY_COLUMNS + ["c", "k", "S", "lo", "hi"],
        [_key_cells(g) + [c, k, *_rate_cells(k, g.n)] for g in groups if g.n > 0 for c, k in survival(g.counts, g.condition.T)],
    )
    _write_csv(
        out / "infeasible.csv",
        KEY_COLUMNS + ["k_infinite", "rate", "lo", "hi"],
        [_key_cells(g) + [g.counts.get(CMax.INFINITE, 0), *_rate_cells(g.counts.get(CMax.INFINITE, 0), g.n)] for g in groups],
    )
    entries = [
        {"path": s.path, "sha256": s.sha256, "name": s.name, "seed_base": s.seed_base, "provisional": s.provisional}
        for s in sorted(sources, key=source_order)
    ]
    with open(out / "sources.json", "w", encoding="utf-8", newline="\n") as f:
        json.dump(entries, f, ensure_ascii=False, indent=2)
        f.write("\n")


def format_summary(groups: list[Group]) -> str:
    header = ["d", "L", "boundary", "rho", "T", "solver", "prov", "n", "errors", "infeasible", "C_max counts"]
    rows = [header]
    for g in groups:
        c, v = g.condition, g.solver_version
        k_inf = g.counts.get(CMax.INFINITE, 0)
        rows.append(
            [
                str(c.d),
                str(c.L),
                c.boundary,
                repr(c.rho),
                _T_cell(c.T),
                f"{v.version} {(v.commit or '-')[:7]}{' dirty' if v.dirty else ''}",
                "yes" if g.provisional else "",
                str(g.n),
                str(g.errors),
                f"{k_inf / g.n:.3f}" if g.n else "-",
                " ".join(f"{_c_max_cell(val)}:{m}" for val, m in g.counts.items()),
            ]
        )
    widths = [max(len(r[i]) for r in rows) for i in range(len(header))]
    return "\n".join("  ".join(cell.ljust(w) for cell, w in zip(r, widths)).rstrip() for r in rows)


def _write_csv(path: Path, header: list[str], rows: list[list]) -> None:
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def _key_cells(g: Group) -> list:
    c, v = g.condition, g.solver_version
    return [
        c.d,
        c.L,
        c.boundary,
        repr(c.rho),
        _T_cell(c.T),
        v.version,
        v.commit or "",
        _bool_cell(v.dirty),
        _bool_cell(g.provisional),
        g.n,
        g.errors,
    ]


def _rate_cells(k: int, n: int) -> list[str]:
    """割合と Wilson 区間。n = 0（全ゲームがエラー）なら割合を決められないので空欄にする。"""
    if n == 0:
        return ["", "", ""]
    lo, hi = wilson(k, n)
    return [repr(k / n), repr(lo), repr(hi)]


def _T_cell(T: int | None) -> str:
    return "inf" if T is None else str(T)


def _c_max_cell(value: int | CMax) -> str:
    return value.value if isinstance(value, CMax) else str(value)


def _bool_cell(value: bool | None) -> str:
    return "" if value is None else ("true" if value else "false")
