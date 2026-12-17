from fractions import Fraction
from itertools import pairwise, takewhile

import pytest
from oracles import core_size_by_subsets, determined_by_layouts, raw_constraints
from test_inference import boards, final_state

from solver import CMax, Geometry, generate_board, play, reach, solve
from solver.driver import COMPLETE, CORE_SEARCH, INFINITY, PAIR, PROPAGATE
from solver.knowledge import OPENED, UNKNOWN, Knowledge


def oracle_reach(board, k):
    """R_k を定義どおりに作る：コアサイズ k 以下のマスを、なくなるまで確定させる。k が None なら R_∞。"""
    kn = Knowledge(board)
    while not kn.won:
        found = determined_by_layouts(kn)
        if k is not None:
            raw = raw_constraints(kn)
            found = {x: v for x, v in found.items() if core_size_by_subsets(raw, x, v, k) is not None}
        if not found:
            break
        kn.apply(found)
    return kn


def oracle_frontier(kn):
    return frozenset(
        c for c in range(kn.N) if kn.status[c] == UNKNOWN and any(kn.status[y] == OPENED for y in kn.neighbors[c])
    )


class Oracle:
    def __init__(self, board):
        self.board = board
        final = oracle_reach(board, None)
        self.won = final.won
        self.final = final
        self.levels = {}
        self.c = None
        if final.won:
            k = 1
            while final_state(self.level(k)) != final_state(final):
                k += 1
            self.c = k

    def level(self, k):
        if k not in self.levels:
            self.levels[k] = oracle_reach(self.board, k)
        return self.levels[k]

    def expected(self, T):
        """(C_max, 最難所, α) を要件の定義どおりに求める。"""
        if not self.won:
            return CMax.INFINITE, oracle_frontier(self.final), self.final.mines / self.final.M
        if T is None or self.c <= T:
            before = Knowledge(self.board) if self.c == 1 else self.level(self.c - 1)
            raw = raw_constraints(before)
            hardest = frozenset(
                x for x, v in determined_by_layouts(before).items() if core_size_by_subsets(raw, x, v, self.c) == self.c
            )
            return self.c, hardest, 1.0
        return CMax.OVER_T, frozenset(determined_by_layouts(self.level(T))), 1.0


SMALL = [(2, 4, False), (2, 4, True), (2, 5, False), (2, 5, True), (3, 3, False)]
HARD = [((2, 5, False), 6, 9006), ((2, 5, True), 6, 4006), ((2, 5, True), 7, 10007)]


def oracle_boards():
    for case in SMALL:
        yield from boards(*case, range(2))
    for case, M, seed in HARD:
        yield generate_board(Geometry(*case), M, seed)


def test_results_and_levels_match_the_oracle():
    kinds = set()
    for board in oracle_boards():
        oracle = Oracle(board)
        label = (board.geometry, board.M)
        for k in range(1, (oracle.c or 1) + 2):
            assert final_state(reach(board, k)) == final_state(oracle.level(k)), (label, k)
        for T in (1, 2, 3, None):
            r = play(board, T)
            assert (r.c_max, r.hardest, r.alpha) == oracle.expected(T), (label, T)
            kinds.add(r.c_max if isinstance(r.c_max, CMax) else min(r.c_max, 4))
    assert kinds == {1, 2, 3, 4, CMax.OVER_T, CMax.INFINITE}


def test_same_inputs_give_same_result():
    args = (2, 8, False, 0.2, 12345, None)
    a, b = solve(*args), solve(*args)
    assert (a.c_max, a.hardest, a.alpha) == (b.c_max, b.hardest, b.alpha)
    results = {(r.c_max, r.hardest) for r in (solve(2, 8, False, 0.2, s, None) for s in range(6))}
    assert len(results) > 1


def test_seconds_is_measured():
    r = solve(2, 6, True, Fraction(1, 6), 3, 2)
    assert r.seconds > 0


@pytest.mark.parametrize(
    "args",
    [
        (2, 2, True, 0.1, 0, 3),
        (2, 4, False, 0.9, 0, 3),
        (2, 6, False, 0.1, 0, 0),
        (2, 6, False, 0.1, 0, -1),
        (2, 6, False, 0.1, 0, 2.0),
    ],
)
def test_invalid_inputs_raise(args):
    with pytest.raises(ValueError):
        solve(*args)


REPORTED = [(2, 8, True, 0.2), (2, 16, False, 0.2), (3, 5, False, 0.16)]


@pytest.mark.parametrize("T", [1, 3, None])
@pytest.mark.parametrize("args", REPORTED)
def test_report_does_not_change_the_result(args, T):
    for seed in range(4):
        plain = solve(*args, seed, T)
        snapshots = []
        reported = solve(*args, seed, T, report=snapshots.append)
        assert (reported.c_max, reported.hardest, reported.alpha) == (plain.c_max, plain.hardest, plain.alpha)
        assert snapshots
        for field in ("k", "opened"):
            values = [getattr(s, field) for s in snapshots if s.k is not None]
            assert values == sorted(values), field
        phases = {PROPAGATE, PAIR, COMPLETE, INFINITY} | {CORE_SEARCH.format(j) for j in range(3, 10)}
        assert {s.phase for s in snapshots} <= phases
        assert all(s.opened <= s.safe and s.mines <= s.M for s in snapshots)


def test_report_shows_the_r_infinity_step_when_stopped_at_T():
    """T=1 で R_1 では勝てないゲームは、R_∞ を求めてから終わる。"""
    snapshots = []
    r = solve(3, 5, False, 0.16, 0, 1, report=snapshots.append)
    assert r.c_max == CMax.INFINITE
    infinity = [s for s in snapshots if s.phase == INFINITY]
    assert infinity and all(s.k is None for s in infinity)
    assert infinity[-1].opened > snapshots[0].opened
    assert any(s.sides is not None for s in infinity)


def test_report_shows_how_far_the_complete_inference_has_gone():
    """R_3 の完全推論で詰むゲームは、完全推論に入ったときの Snapshot の後、側を1つ探す前ごとに、
    同じ盤面に (探した数, まだ探していない示せていない側の数) を入れた Snapshot を渡す。"""
    snapshots = []
    r = solve(2, 8, True, 0.2, 2, 3, report=snapshots.append)
    assert r.c_max == CMax.INFINITE
    entered = next(i for i, s in enumerate(snapshots) if s.phase == COMPLETE)
    assert snapshots[entered].sides is None
    inside = snapshots[entered + 1 :]
    assert len(inside) >= 2
    assert all(s._replace(sides=None) == snapshots[entered] for s in inside)
    assert [s.sides[0] for s in inside] == list(range(len(inside)))
    left = [s.sides[1] for s in inside]
    assert all(a > b for a, b in pairwise(left)) and left[-1] >= 1


def test_report_shows_how_far_the_core_search_has_gone():
    """コア探索では、上限 j ごとに、候補のマスを1つ調べる前ごとに、同じ盤面に (調べた数, まだ調べていない候補の数) を入れた
    Snapshot を渡す。どの j でも全ての候補を調べるので、2つの和はどの報告でも、その j で調べた数になる。"""
    snapshots = []
    solve(2, 8, True, 0.2, 2, 3, report=snapshots.append)
    entered = next(i for i, s in enumerate(snapshots) if s.phase == CORE_SEARCH.format(3))
    assert snapshots[entered].sides is None
    inside = list(takewhile(lambda s: s.sides is not None, snapshots[entered + 1 :]))
    assert len(inside) >= 2
    assert all(s._replace(sides=None) == snapshots[entered] for s in inside)
    assert [s.sides[0] for s in inside] == list(range(len(inside)))
    assert {sum(s.sides) for s in inside} == {len(inside)}
    assert snapshots[entered + 1 + len(inside)].phase == COMPLETE
