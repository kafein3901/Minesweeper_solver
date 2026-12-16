from dataclasses import dataclass

from ._cdcl import Model
from .knowledge import Constraint


@dataclass(frozen=True)
class Regions:
    """制約に含まれるかの組（シグネチャ）が同じマスをまとめた領域。cells[r] は領域 r のマス（昇順）、members[i] は制約 i が含む領域。"""

    cells: list[list[int]]
    members: list[list[int]]


def regions_of(constraints: list[Constraint]) -> Regions:
    signature: dict[int, list[int]] = {}
    for i, c in enumerate(constraints):
        for y in c.scope:
            signature.setdefault(y, []).append(i)
    groups: dict[tuple[int, ...], list[int]] = {}
    for y in sorted(signature):
        groups.setdefault(tuple(signature[y]), []).append(y)
    members: list[list[int]] = [[] for _ in constraints]
    for r, key in enumerate(groups):
        for i in key:
            members[i].append(r)
    return Regions(list(groups.values()), members)


@dataclass(frozen=True)
class Inference:
    """determined[cell] は全ての制約から確定する値（1 が地雷、0 が安全）。witness は全ての制約を満たす解の1つの地雷の集合。"""

    determined: dict[int, int]
    witness: frozenset[int]


def infer(constraints: list[Constraint], complete: bool = True) -> Inference:
    """完全推論。領域ごとに「n_r > 0 の解」と「n_r < |r| の解」を探し、片方がなければその領域は確定する。

    まだ示せていない側を1つずつ条件にして解を探す。見つけた解は、条件にした側のほかに、その解で成り立つ全ての側を示す。
    解がなければ、その側は成り立たない。witness は最初に見つけた解。

    complete が False なら、最初の解1つだけで止める。このとき determined は、その解で地雷数が 0 か領域の大きさの領域のマス
    （候補）で、確定するマスを全て含むが、確定しないマスも含みうる。値は witness での値で、確定するマスでは確定した値と一致する。
    """
    regions = regions_of(constraints)
    sizes = [len(r) for r in regions.cells]
    model = Model(sizes, regions.members, [c.value for c in constraints])
    has_mine = [False] * len(sizes)
    has_safe = [False] * len(sizes)
    witness = model.find(None, [0] * len(sizes))
    if witness is None:
        raise ValueError("制約が矛盾している")
    _mark(witness, sizes, has_mine, has_safe)
    guide = witness
    if complete:
        for r in range(len(sizes)):
            for mine_side, seen in ((True, has_mine), (False, has_safe)):
                if not seen[r]:
                    solution = model.find((r, mine_side), guide)
                    if solution is not None:
                        _mark(solution, sizes, has_mine, has_safe)
                        guide = solution

    determined = {}
    for r, cells in enumerate(regions.cells):
        if not has_mine[r] or not has_safe[r]:
            value = 0 if not has_mine[r] else 1
            for y in cells:
                determined[y] = value
    mines = frozenset(y for r, cells in enumerate(regions.cells) for y in cells[: witness[r]])
    return Inference(determined, mines)


def _mark(solution: list[int], sizes: list[int], has_mine: list[bool], has_safe: list[bool]) -> None:
    for r, n in enumerate(solution):
        if n > 0:
            has_mine[r] = True
        if n < sizes[r]:
            has_safe[r] = True
