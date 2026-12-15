"""条件ごとの集計。Wilson 区間と生存関数 S(c) = P(C_max > c) を求める。"""

from collections import Counter
from dataclasses import dataclass
from math import sqrt

from .load import CMax, Condition, Game, SolverVersion, Source

Z95 = 1.959963984540054


def wilson(k: int, n: int, z: float = Z95) -> tuple[float, float]:
    """二項比率 k/n の Wilson スコア区間。n は 1 以上。"""
    if n < 1 or not 0 <= k <= n:
        raise ValueError(f"0 <= k <= n かつ n >= 1 であるべき: k={k}, n={n}")
    p = k / n
    z2 = z * z
    denom = 1 + z2 / n
    center = (p + z2 / (2 * n)) / denom
    half = z * sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / denom
    # k = 0 と k = n の端は式の上では 0 と 1 ちょうどだが、浮動小数点の誤差でずれるので固定する
    lo = 0.0 if k == 0 else center - half
    hi = 1.0 if k == n else center + half
    return lo, hi


def c_max_order(value: int | CMax) -> tuple[int, int]:
    """C_max の値の並び順：整数の小さい順、T超、∞。"""
    if value is CMax.OVER_T:
        return (1, 0)
    if value is CMax.INFINITE:
        return (2, 0)
    return (0, value)


def survival(counts: dict[int | CMax, int], T: int | None) -> list[tuple[int, int]]:
    """(c, C_max > c のゲーム数) の列。c は 0〜T。T が ∞ なら 0〜観測した有限の C_max の最大値。

    T超と ∞ は、どの c に対しても c より大きいものとして数える。
    """
    finite = [v for v in counts if isinstance(v, int)]
    last = T if T is not None else max(finite, default=0)
    return [(c, sum(m for v, m in counts.items() if not isinstance(v, int) or v > c)) for c in range(last + 1)]


@dataclass(frozen=True)
class Group:
    condition: Condition
    solver_version: SolverVersion
    counts: dict[int | CMax, int]  # エラーのゲームを除いた C_max の値ごとのゲーム数。値の順に並ぶ
    errors: int
    provisional: bool
    sources: tuple[Source, ...]

    @property
    def n(self) -> int:
        return sum(self.counts.values())


def group_order(group: Group) -> tuple:
    """図にまとめる単位（境界条件、ρ、T、ソルバーの版）を先に、d と L を後に並べる。"""
    c, v = group.condition, group.solver_version
    return (
        c.boundary,
        c.rho,
        c.T is None,
        c.T or 0,
        v.version,
        v.commit is None,
        v.commit or "",
        v.dirty is None,
        bool(v.dirty),
        c.d,
        c.L,
    )


def summarize(games: list[Game]) -> list[Group]:
    """条件とソルバーの版の組ごとにゲームをまとめる。版が違えば、同じ条件でも別の集計にする。"""
    buckets: dict[tuple[Condition, SolverVersion], list[Game]] = {}
    for g in games:
        buckets.setdefault((g.condition, g.solver_version), []).append(g)
    groups = []
    for (condition, version), members in buckets.items():
        counts = Counter(g.c_max for g in members if g.c_max is not None)
        sources = {g.source for g in members}
        groups.append(
            Group(
                condition=condition,
                solver_version=version,
                counts={v: counts[v] for v in sorted(counts, key=c_max_order)},
                errors=sum(g.c_max is None for g in members),
                provisional=any(s.provisional for s in sources),
                sources=tuple(sorted(sources, key=source_order)),
            )
        )
    return sorted(groups, key=group_order)


def source_order(source: Source) -> tuple[str, int, str]:
    return (source.name, source.seed_base, source.path)
