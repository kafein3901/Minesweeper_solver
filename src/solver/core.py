"""コアサイズ：マス x を確定させるのに十分な制約の集合の最小の大きさ。暗黙ヒッティングセット法（IHS）で上限付きで求める。

x が値 v に確定するとき、制約の集合 S が x のコアであることは「S と x = 1 - v が同時には満たせない」ことと同じ。
IHS は「訂正集合」（x = 1 - v を満たす割り当てが破る制約の集合）を集め、どのコアも全ての訂正集合と交わることを使う。
"""

from ._core import CoreSearch, hitting_set
from .inference import infer
from .knowledge import Constraint

__all__ = ["CoreSearch", "core_size", "hitting_set", "pair_determined"]


def pair_determined(constraints: list[Constraint]) -> dict[int, int]:
    """1つか2つの制約だけで確定するマス（コアサイズ2以下）と、その値。

    2つの制約 A, B の領域は A\\B, A∩B, B\\A の3つで、A∩B の地雷数 n の取りうる範囲 [lo, hi] から3つの領域の範囲が決まる。
    重ならない2つの制約は1つずつで確定するマスしか確定させないので、重なる組だけを調べる。G は全ての制約と重なる。
    """
    scopes = [c.scope for c in constraints]
    masks = []
    member: dict[int, list[int]] = {}
    for i, scope in enumerate(scopes):
        mask = 0
        for y in scope:
            mask |= 1 << y
            member.setdefault(y, []).append(i)
        masks.append(mask)
    found: dict[int, int] = {}
    for i, (si, vi) in enumerate(constraints):
        mi, ni = masks[i], len(si)
        if vi in (0, ni):
            found.update(dict.fromkeys(si, 0 if vi == 0 else 1))
        partners = set()
        for y in si:
            partners.update(member[y])
        for j in partners:
            if j <= i:
                continue
            sj, vj = constraints[j]
            c = (mi & masks[j]).bit_count()
            a, b = ni - c, len(sj) - c
            lo, hi = max(0, vi - a, vj - b), min(c, vi, vj)
            # A∩B は n、A\B は vi - n、B\A は vj - n 個の地雷を持つ。範囲の端が 0 か領域の大きさなら確定する。
            if hi == 0 or lo == c:
                found.update(dict.fromkeys(si & sj, 0 if hi == 0 else 1))
            if a and (vi == lo or vi - hi == a):
                found.update(dict.fromkeys(si - sj, 0 if vi == lo else 1))
            if b and (vj == lo or vj - hi == b):
                found.update(dict.fromkeys(sj - si, 0 if vj == lo else 1))
    return found


def core_size(constraints: list[Constraint], cell: int, value: int, bound: int | None = None) -> int | None:
    """制約の一覧だけから cell のコアサイズを求める。cell は value に確定していなければならない。bound を超えるなら None。"""
    inference = infer(constraints)
    if inference.determined.get(cell) != value:
        raise ValueError(f"マス {cell} は値 {value} に確定していない")
    return CoreSearch(constraints, inference).at_most(cell, len(constraints) if bound is None else bound)
