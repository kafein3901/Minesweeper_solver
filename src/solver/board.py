import math
import random
from fractions import Fraction
from numbers import Rational

from .geometry import Geometry


class SafetyViolation(Exception):
    """推論器が地雷を開けた、または安全なマスを地雷と判定した（正しさの基準3の違反）。"""


class Board:
    """地雷の配置を隠し持ち、推論器には open と check_mine と solution を公開する。"""

    def __init__(self, geometry: Geometry, mines: frozenset[int], start: int) -> None:
        self.geometry = geometry
        self.start = start
        self.M = len(mines)
        self._mines = mines

    def open(self, cell: int) -> int:
        if cell in self._mines:
            raise SafetyViolation(f"地雷のマス {cell} を開けた")
        return sum(1 for y in self.geometry.neighbors[cell] if y in self._mines)

    def solution(self) -> frozenset[int]:
        """地雷の集合。推論器は全ての制約を満たす解の1つとして探索の出発点にだけ使い、どのマスが確定するかは解の探索で決める。"""
        return self._mines

    def check_mine(self, cell: int) -> None:
        if cell not in self._mines:
            raise SafetyViolation(f"安全なマス {cell} を地雷と判定した")


def mine_count(N: int, rho: float | Rational) -> int:
    """M = floor(N * rho)。float は 10 進表記の値として扱う（0.29 * 100 が 28 にならないように）。"""
    exact = Fraction(str(rho)) if isinstance(rho, float) else Fraction(rho)
    return math.floor(N * exact)


def generate_board(geometry: Geometry, M: int, seed: int) -> Board:
    """同じ (geometry, M, seed) からは同じ盤面を作る。"""
    rng = random.Random(seed)
    start = rng.randrange(geometry.N)
    excluded = {start, *geometry.neighbors[start]}
    candidates = [c for c in range(geometry.N) if c not in excluded]
    if not 0 <= M <= len(candidates):
        raise ValueError(f"地雷数 M={M} が置けるマスの数 {len(candidates)} を超えている（または負）")
    return Board(geometry, frozenset(rng.sample(candidates, M)), start)
