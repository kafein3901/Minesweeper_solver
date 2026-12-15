"""境界条件・ρ・T・合算の単位（stats.Pool）を固定し、d ごとの S(c) を Wilson 区間付きで重ねた図を描く。"""

import re
import textwrap
from itertools import groupby
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.ticker import MaxNLocator  # noqa: E402

from .stats import Group, Pool, source_order, survival, version_label, version_order, wilson  # noqa: E402

# dataviz の既定パレットの先頭3色（青、橙、青緑）。色は d に対応させ、図ごとに色が入れ替わらないようにする
D_COLORS = {2: "#257de0", 3: "#f47230", 4: "#00b894"}
OTHER_COLOR = "#6a4ce2"
MARKERS = ["o", "s", "^", "D"]


def plot_figures(groups: list[Group], out: Path) -> list[Path]:
    """groups は stats.summarize が返した順に並んでいること。書いた画像のパスを返す。"""
    paths = []
    for _, members in groupby(groups, key=_figure_key):
        paths.append(_plot_one(list(members), out))
    return paths


def _figure_key(g: Group) -> tuple:
    c = g.condition
    return (c.boundary, c.rho, c.T, g.pool)


def _plot_one(members: list[Group], out: Path) -> Path:
    first = members[0]
    c, pool = first.condition, first.pool
    T_text = "∞" if c.T is None else str(c.T)
    provisional = any(g.provisional for g in members)

    fig, ax = plt.subplots(figsize=(7, 5))
    plotted = [g for g in members if g.n > 0]
    seen_d: dict[int, int] = {}
    for i, g in enumerate(plotted):
        rows = survival(g.counts, g.condition.T)
        cs = [cc for cc, _ in rows]
        S = [k / g.n for _, k in rows]
        bounds = [wilson(k, g.n) for _, k in rows]
        color = D_COLORS.get(g.condition.d, OTHER_COLOR)
        marker = MARKERS[seen_d.get(g.condition.d, 0) % len(MARKERS)]
        seen_d[g.condition.d] = seen_d.get(g.condition.d, 0) + 1
        dx = (i - (len(plotted) - 1) / 2) * 0.08  # 同じ c の点と区間が重ならないよう横にずらす
        label = f"d={g.condition.d}, L={g.condition.L}, n={g.n}" + (f", errors={g.errors}" if g.errors else "")
        if g.provisional:
            label += " (provisional)"
        ax.step(cs, S, where="post", color=color, linewidth=1.5, alpha=0.6)
        ax.errorbar(
            [x + dx for x in cs],
            S,
            yerr=[[s - lo for s, (lo, _) in zip(S, bounds)], [hi - s for s, (_, hi) in zip(S, bounds)]],
            fmt=marker,
            color=color,
            markersize=5,
            capsize=3,
            linewidth=1,
            label=label,
        )
    ax.set_xlabel("c")
    ax.set_ylabel("S(c) = P(C_max > c)")
    ax.set_ylim(-0.02, 1.02)
    ax.xaxis.set_major_locator(MaxNLocator(integer=True))
    ax.grid(True, color="#dddddd", linewidth=0.5)
    ax.set_axisbelow(True)
    if plotted:
        ax.legend(title="95% Wilson interval", fontsize=8, title_fontsize=8)
    title = f"boundary={c.boundary}, rho={c.rho!r}, T={T_text}" + (" (provisional)" if provisional else "")
    versions = sorted({v for g in members for v in g.versions}, key=version_order)
    solver = textwrap.fill(f"compat {pool.compat}, solver " + ", ".join(version_label(v) for v in versions), 100)
    ax.set_title(f"{title}\n{solver}", fontsize=10)

    names = sorted({s for g in members for s in g.sources}, key=source_order)
    footer = "sources: " + ", ".join(Path(s.path).name for s in names)
    fig.text(0.01, 0.01, "\n".join(textwrap.wrap(footer, 120)), fontsize=7, color="#555555", va="bottom")
    fig.tight_layout(rect=(0, 0.05, 1, 1))

    path = out / _file_name(c.boundary, c.rho, c.T, pool)
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return path


def _file_name(boundary: str, rho: float, T: int | None, pool: Pool) -> str:
    stem = f"survival_{boundary}_rho{rho!r}_T{'inf' if T is None else T}_compat{pool.compat}"
    if pool.exact is not None:
        stem += "_" + version_label(pool.exact, 12)
    return re.sub(r"[^A-Za-z0-9._-]", "_", stem) + ".png"
