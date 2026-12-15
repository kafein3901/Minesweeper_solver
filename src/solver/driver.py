from dataclasses import dataclass
from enum import Enum
from numbers import Rational
from time import perf_counter

from .board import Board, generate_board, mine_count
from .core import CoreSearch
from .geometry import geometry
from .inference import Inference, infer
from .knowledge import Constraint, Knowledge


_CHECK_FROM = 4


class CMax(Enum):
    OVER_T = "over_T"
    INFINITE = "infinite"


@dataclass(frozen=True)
class Result:
    c_max: int | CMax
    hardest: frozenset[int]
    alpha: float
    seconds: float


def make_board(d: int, L: int, periodic: bool, rho: float | Rational, seed: int) -> Board:
    """solve が使う盤面。同じ入力とシードからは同じ盤面を作る。"""
    g = geometry(d, L, periodic)
    return generate_board(g, mine_count(g.N, rho), seed)


def solve(d: int, L: int, periodic: bool, rho: float | Rational, seed: int, T: int | None) -> Result:
    """T は 1 以上の整数か、∞ を表す None。"""
    if T is not None and (isinstance(T, bool) or not isinstance(T, int) or T < 1):
        raise ValueError(f"T は 1 以上の整数か None: T={T!r}")
    return play(make_board(d, L, periodic, rho, seed), T)


def play(board: Board, T: int | None) -> Result:
    start = perf_counter()
    game = _Game(board)
    c_max, hardest = game.run(T)
    kn = game.kn
    alpha = 1.0 if kn.won else kn.mines / kn.M
    return Result(c_max, hardest, alpha, perf_counter() - start)


def reach(board: Board, k: int) -> Knowledge:
    """初手だけを開けた状態から R_k（コアサイズ k 以下のマスを確定させ尽くした状態）まで進めた知識。"""
    game = _Game(board)
    for level in range(1, k + 1):
        game.advance(level)
        if game.kn.won or game.stuck:
            break
    return game.kn


class _Game:
    def __init__(self, board: Board) -> None:
        self.kn = Knowledge(board)
        self.stuck = False
        self._version: tuple[int, int] | None = None
        self._constraints: list[Constraint] = []
        self._inference: Inference | None = None
        self._search: CoreSearch | None = None

    def _analyze(self) -> Inference:
        version = (self.kn.opened, self.kn.mines)
        if version != self._version:
            self._version = version
            self._constraints = self.kn.constraints()
            self._inference = infer(self._constraints)
            self._search = None
        return self._inference

    def _core_search(self) -> CoreSearch:
        if self._search is None:
            self._search = CoreSearch(self._constraints, self._analyze())
        return self._search

    def run(self, T: int | None) -> tuple[int | CMax, frozenset[int]]:
        """R_1, R_2, ... と進める。k = T か k = _CHECK_FROM の R_k で勝てずに止まったら、一度だけ R_∞ を求め、R_∞ が勝利でなければ ∞ で終える。

        R_∞ が勝利でないゲームは C_max = ∞ なので、T = ∞ でも大きい k のコアサイズを求める計算（上限が大きいほど重い）を省ける。
        """
        hardest = _single_constraint_cells(self.kn.constraints())
        k = 1
        end = None
        while True:
            first = self.advance(k)
            if k > 1:
                hardest = first
            if self.kn.won:
                return k, hardest
            if self.stuck:
                return CMax.INFINITE, self.kn.frontier()
            if end is None and (k == T or k >= _CHECK_FROM):
                end = self._infinity()
                if not end.won:
                    self.kn = end
                    return CMax.INFINITE, end.frontier()
            if k == T:
                hardest = frozenset(self._analyze().determined)
                self.kn = end
                return CMax.OVER_T, hardest
            k += 1

    def advance(self, k: int) -> frozenset[int]:
        """R_{k-1} から R_k まで進め、最初の状態でコアサイズが k 以下だったマスを返す。

        R_k は確定させる順番によらないので、上限 j = 2, 3, ..., k の順に探し、見つかったらそのマスだけ確定させて次に進む。
        コアサイズ1のマスは Knowledge.propagate が確定させる。
        """
        first = None
        while True:
            self.kn.propagate()
            if self.kn.won:
                return first or frozenset()
            inference = self._analyze()
            if not inference.determined:
                self.stuck = True
                return first or frozenset()
            search = self._core_search()
            found: dict[int, int] = {}
            for j in range(2, k + 1):
                found = {x: v for x, v in inference.determined.items() if search.at_most(x, j) is not None}
                if found:
                    break
            if first is None:
                first = frozenset(found)
            if not found:
                return first
            self.kn.apply(found)

    def _infinity(self) -> Knowledge:
        """今の状態の写しを、制約の数を制限しない推論で R_∞ まで進めたもの。"""
        kn = self.kn.copy()
        found = self._analyze().determined
        while found:
            kn.apply(found)
            kn.propagate()
            if kn.won:
                break
            found = infer(kn.constraints()).determined
        return kn


def _single_constraint_cells(constraints: list[Constraint]) -> frozenset[int]:
    """1つの制約だけで確定するマス（コアサイズ1）。"""
    return frozenset(y for c in constraints if c.value in (0, len(c.scope)) for y in c.scope)
