from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from numbers import Rational
from time import perf_counter
from typing import NamedTuple

from .board import Board, generate_board, mine_count
from .core import CoreSearch, pair_determined
from .geometry import geometry
from .inference import Inference, infer
from .knowledge import Constraint, Knowledge


_CHECK_FROM = 4

# Snapshot.phase の値。表示にそのまま使う
PROPAGATE = "伝播"
PAIR = "ペア"
CORE_SEARCH = "コア探索 j={}"
COMPLETE = "完全推論"
INFINITY = "R_∞"


class CMax(Enum):
    OVER_T = "over_T"
    INFINITE = "infinite"


@dataclass(frozen=True)
class Result:
    c_max: int | CMax
    hardest: frozenset[int]
    alpha: float
    seconds: float


class Snapshot(NamedTuple):
    """解いている途中の状態。k は今作っている R_k で、R_∞ の計算中は None。safe は地雷でないマスの数 N - M。

    sides は完全推論とコア探索の中でだけ入る (調べた数, 残りの数)。完全推論では、探した側の数と、まだ示せておらず探してもいない
    側の数（この完全推論でこれから探す回数の上限）。コア探索では、この上限 j で調べた候補のマスの数と、まだ調べていない候補の数。
    """

    k: int | None
    phase: str
    opened: int
    safe: int
    mines: int
    M: int
    sides: tuple[int, int] | None = None


Report = Callable[[Snapshot], None]
Step = Callable[[int, int], None]


def make_board(d: int, L: int, periodic: bool, rho: float | Rational, seed: int) -> Board:
    """solve が使う盤面。同じ入力とシードからは同じ盤面を作る。"""
    g = geometry(d, L, periodic)
    return generate_board(g, mine_count(g.N, rho), seed)


def solve(
    d: int, L: int, periodic: bool, rho: float | Rational, seed: int, T: int | None, report: Report | None = None
) -> Result:
    """T は 1 以上の整数か、∞ を表す None。report を渡すと、各段階に入る直前にその時点の Snapshot を渡して呼ぶ。
    完全推論とコア探索の中では、側を1つ探す前と候補のマスを1つ調べる前ごとに、sides を入れた Snapshot も渡す。"""
    if T is not None and (isinstance(T, bool) or not isinstance(T, int) or T < 1):
        raise ValueError(f"T は 1 以上の整数か None: T={T!r}")
    return play(make_board(d, L, periodic, rho, seed), T, report)


def play(board: Board, T: int | None, report: Report | None = None) -> Result:
    start = perf_counter()
    game = _Game(board, report)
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
    def __init__(self, board: Board, report: Report | None = None) -> None:
        self.kn = Knowledge(board)
        self.report = report
        self.stuck = False
        self._version: tuple[int, int] | None = None
        self._constraints: list[Constraint] = []
        self._inference: Inference | None = None
        self._search: CoreSearch | None = None

    def _state(self) -> list[Constraint]:
        version = (self.kn.opened, self.kn.mines)
        if version != self._version:
            self._version = version
            self._constraints = self.kn.constraints()
            self._inference = None
            self._search = None
        return self._constraints

    def _analyze(self, step: Step | None = None) -> Inference:
        constraints = self._state()
        if self._inference is None:
            self._inference = infer(constraints, solution=self.kn.solution(), step=step)
            if self._search is not None:
                self._search.restrict(self._inference.determined)
        return self._inference

    def _stuck(self, step: Step | None, complete: bool) -> bool:
        """今の状態で確定するマスがないか。完全推論がまだなら、確定するマスを1つ見つけた時点で探すのをやめる。

        確定するマスがあれば状態は後の k で変わることが多く、そのときこの状態の D の全体は使わないので、全体は求めない。
        ただし complete なら D の全体を求める。この後すぐ R_∞ が同じ状態の D の全体を求めるときに使う。
        """
        if complete or self._inference is not None:
            return not self._analyze(step).determined
        return not infer(self._state(), solution=self.kn.solution(), step=step, first_only=True).determined

    def _core_search(self) -> CoreSearch:
        """完全推論がまだなら、それを待たずに、解1つから作った候補で探す。確定しない候補は探索の途中で外れる。

        advance がこれを呼ぶのは propagate と pair_determined が何も見つけなかった状態だけなので、どのマスのコアサイズも3以上。
        """
        if self._search is None:
            inference = self._inference or infer(self._state(), complete=False, solution=self.kn.solution())
            self._search = CoreSearch(self._state(), inference, min_core=3)
        return self._search

    def _report(self, k: int | None, phase: str, kn: Knowledge) -> Step | None:
        """report に今の状態を渡す。返す関数は、同じ状態に完全推論かコア探索の進み具合 (調べた数, 残りの数) を付けて report に渡す。"""
        if self.report is None:
            return None
        report = self.report
        snapshot = Snapshot(k, phase, kn.opened, kn.N - kn.M, kn.mines, kn.M)
        report(snapshot)
        return lambda done, left: report(snapshot._replace(sides=(done, left)))

    def run(self, T: int | None) -> tuple[int | CMax, frozenset[int]]:
        """R_1, R_2, ... と進める。k = T か k = _CHECK_FROM の R_k で勝てずに止まったら、一度だけ R_∞ を求め、R_∞ が勝利でなければ ∞ で終える。

        R_∞ が勝利でないゲームは C_max = ∞ なので、T = ∞ でも大きい k のコアサイズを求める計算（上限が大きいほど重い）を省ける。
        """
        hardest = _single_constraint_cells(self.kn.constraints())
        k = 1
        end = None
        while True:
            first = self.advance(k, complete=end is None and (k == T or k >= _CHECK_FROM))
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

    def advance(self, k: int, complete: bool = False) -> frozenset[int]:
        """R_{k-1} から R_k まで進め、最初の状態でコアサイズが k 以下だったマスを返す。

        R_k は確定させる順番によらないので、上限 j = 2, 3, ..., k の順に探し、見つかったらそのマスだけ確定させて次に進む。
        コアサイズ1のマスは Knowledge.propagate が、2のマスは pair_determined が確定させる。
        完全推論は、k >= 3 で上限 k まででどのマスも見つからず、D が空か（詰み）を確かめるときだけ行う。
        k <= 2 では詰みを確かめずに返す。詰んでいても状態は変わらないので、run が後の k か R_∞ で同じ状態から ∞ と判定する。
        complete なら、詰みを確かめるときに D の全体を求める（run がこの後 R_∞ を求めるとき）。
        """
        first = None
        while True:
            self._report(k, PROPAGATE, self.kn)
            self.kn.propagate()
            if self.kn.won:
                return first or frozenset()
            self._report(k, PAIR, self.kn)
            pairs = pair_determined(self._state())
            found = pairs if k >= 2 else {}
            if not pairs and k >= 3:
                for j in range(3, k + 1):
                    step = self._report(k, CORE_SEARCH.format(j), self.kn)
                    search = self._core_search()
                    candidates = search.determined
                    found = {}
                    for i, (x, v) in enumerate(candidates.items()):
                        if step is not None:
                            step(i, len(candidates) - i)
                        if search.at_most(x, j) is not None:
                            found[x] = v
                    if found:
                        break
                if not found:
                    step = self._report(k, COMPLETE, self.kn)
                    if self._stuck(step, complete):
                        self.stuck = True
                        return first or frozenset()
            if first is None:
                first = frozenset(found)
            if not found:
                return first
            self.kn.apply(found)

    def _infinity(self) -> Knowledge:
        """今の状態の写しを、制約の数を制限しない推論で R_∞ まで進めたもの。"""
        kn = self.kn.copy()
        step = self._report(None, INFINITY, kn)
        found = self._analyze(step).determined
        while found:
            kn.apply(found)
            kn.propagate()
            if kn.won:
                break
            step = self._report(None, INFINITY, kn)
            constraints = kn.constraints()
            found = pair_determined(constraints) or infer(constraints, solution=kn.solution(), step=step).determined
        return kn


def _single_constraint_cells(constraints: list[Constraint]) -> frozenset[int]:
    """1つの制約だけで確定するマス（コアサイズ1）。"""
    return frozenset(y for c in constraints if c.value in (0, len(c.scope)) for y in c.scope)
