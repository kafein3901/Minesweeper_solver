import pytest
from oracles import determined_by_layouts

from solver import Geometry, generate_board
from solver.inference import infer
from solver.knowledge import MINE, UNKNOWN, Constraint, Knowledge

def final_state(kn):
    """勝利時に残った未確定マスは確定した地雷として扱う。"""
    return kn.won, bytes(MINE if kn.won and s == UNKNOWN else s for s in kn.status)


SMALL = [(2, 4, False), (2, 4, True), (2, 5, False), (2, 5, True), (3, 3, False)]


def boards(d, L, periodic, seeds):
    g = Geometry(d, L, periodic)
    for seed in seeds:
        for M in range(1, g.N // 2):
            try:
                yield generate_board(g, M, seed * 1000 + M)
            except ValueError:
                break


@pytest.mark.parametrize("d,L,periodic", SMALL)
def test_complete_inference_matches_layout_enumeration_along_whole_games(d, L, periodic):
    games = 0
    for board in boards(d, L, periodic, range(6)):
        kn = Knowledge(board)
        while not kn.won:
            want = determined_by_layouts(kn)
            assert infer(kn.constraints()).determined == want
            if not want:
                break
            kn.apply(want)
        games += 1
    assert games >= 12


def test_propagation_then_inference_reaches_the_same_final_state():
    outcomes = set()
    for d, L, periodic in SMALL:
        for board in boards(d, L, periodic, range(6, 10)):
            oracle = Knowledge(board)
            while not oracle.won and (want := determined_by_layouts(oracle)):
                oracle.apply(want)
            kn = Knowledge(board)
            while True:
                kn.propagate()
                if kn.won or not (found := infer(kn.constraints()).determined):
                    break
                kn.apply(found)
            assert final_state(kn) == final_state(oracle)
            outcomes.add(kn.won)
    assert outcomes == {True, False}


def test_witness_satisfies_every_constraint():
    for board in boards(2, 5, False, range(3)):
        kn = Knowledge(board)
        kn.propagate()
        cons = kn.constraints()
        if not cons:
            continue
        w = infer(cons).witness
        assert all(len(c.scope & w) == c.value for c in cons)


def test_given_solution_gives_same_determined_cells():
    for board in boards(2, 5, False, range(3)):
        kn = Knowledge(board)
        kn.propagate()
        cons = kn.constraints()
        if not cons:
            continue
        given = infer(cons, solution=board.solution())
        assert given.determined == infer(cons).determined
        assert all(len(c.scope & given.witness) == c.value for c in cons)


def test_solution_violating_a_constraint_raises():
    with pytest.raises(ValueError):
        infer([Constraint(frozenset({1, 2}), 1)], solution=frozenset({1, 2}))


def infer_with_steps(constraints, **kwargs):
    """infer の結果と、step に渡された (探した回数, 残りの側の数) の列。"""
    calls = []
    result = infer(constraints, step=lambda searched, left: calls.append((searched, left)), **kwargs)
    return result, calls


def test_step_counts_the_searches_and_the_sides_left_to_search():
    # 領域は {1}, {2}, {3}, {4, 5}, {6}。証拠解 {2, 4} で示せていない側は、{1} と {3} と {6} に地雷がある側、{2} が安全な側の4つ。
    # {1} に地雷を置く解は {1, 3, 4} か {1, 3, 5} で、{1}, {2}, {3} の3つの側を示す。{6} に地雷を置く解はない（6 は安全に確定する）。
    constraints = [
        Constraint(frozenset({1, 2}), 1),
        Constraint(frozenset({2, 3}), 1),
        Constraint(frozenset({4, 5, 6}), 1),
        Constraint(frozenset({4, 5}), 1),
    ]
    result, calls = infer_with_steps(constraints, solution=frozenset({2, 4}))
    assert calls == [(0, 4), (1, 1)]
    assert result == infer(constraints, solution=frozenset({2, 4}))
    assert result.determined == {6: 0}


def test_step_never_undercounts_the_searches_left():
    import random

    rng = random.Random(1)
    for _ in range(1000):
        constraints, _ = random_constraints(rng)
        result, calls = infer_with_steps(constraints)
        assert result == infer(constraints)
        assert [searched for searched, _ in calls] == list(range(len(calls)))
        assert all(left >= len(calls) - searched for searched, left in calls)


def test_inconsistent_constraints_raise():
    with pytest.raises(ValueError):
        infer([Constraint(frozenset({1, 2}), 2), Constraint(frozenset({2, 3}), 0), Constraint(frozenset({1}), 0)])


def determined_by_brute_force(constraints, cells):
    """全ての地雷配置を列挙し、制約を全て満たす配置で値が1通りのマスを返す。"""
    seen = {y: set() for y in cells}
    for bits in range(1 << len(cells)):
        mines = {y for i, y in enumerate(cells) if bits >> i & 1}
        if all(len(c.scope & mines) == c.value for c in constraints):
            for y in cells:
                seen[y].add(int(y in mines))
    return {y: next(iter(v)) for y, v in seen.items() if len(v) == 1}


def random_constraints(rng):
    """隠した地雷配置と矛盾しない制約の組。マスを共有する制約と、全マスを含む制約を混ぜ、複数マスの領域を作る。"""
    cells = list(range(rng.randint(6, 13)))
    mines = {y for y in cells if rng.random() < rng.choice((0.2, 0.4, 0.6))}
    scopes = {frozenset(rng.sample(cells, rng.randint(2, min(7, len(cells))))) for _ in range(rng.randint(2, 7))}
    if rng.random() < 0.5:
        scopes.add(frozenset(cells))
    constraints = [Constraint(s, len(s & mines)) for s in scopes]
    return constraints, sorted(set().union(*scopes))


def test_complete_inference_matches_brute_force_on_random_constraints():
    import random

    rng = random.Random(0)
    for _ in range(3000):
        constraints, cells = random_constraints(rng)
        assert infer(constraints).determined == determined_by_brute_force(constraints, cells)


def test_lp_relaxation_path_gives_the_same_determined_cells(monkeypatch):
    # 矛盾を1回起こした探索をすぐにやめさせ、ほとんどの側を LP 緩和（式の組み合わせと LP の点）と2巡目の探索で決めさせる。
    import random

    from solver import inference

    monkeypatch.setattr(inference, "_CONFLICTS_BEFORE_LP", 0)
    rng = random.Random(2)
    for _ in range(1500):
        constraints, cells = random_constraints(rng)
        assert infer(constraints).determined == determined_by_brute_force(constraints, cells)
    for board in boards(2, 5, True, range(3)):
        kn = Knowledge(board)
        assert infer(kn.constraints()).determined == determined_by_layouts(kn)


def test_first_only_finds_a_determined_cell_exactly_when_there_is_one():
    import random

    rng = random.Random(3)
    for _ in range(1000):
        constraints, _ = random_constraints(rng)
        full = infer(constraints).determined
        first = infer(constraints, first_only=True).determined
        assert bool(first) == bool(full)
        assert first.items() <= full.items()
