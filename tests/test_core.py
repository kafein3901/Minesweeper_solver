import random
from itertools import combinations

import pytest
from oracles import core_size_by_subsets, raw_constraints
from test_inference import boards

from solver.core import CoreSearch, core_size, hitting_set, pair_determined
from solver.inference import infer
from solver.knowledge import Constraint, Knowledge

P, Q, R, S = 0, 1, 2, 3
CROSSING = [Constraint(frozenset({P, Q, R}), 2), Constraint(frozenset({Q, R, S}), 1)]


@pytest.mark.parametrize("cell,value", [(P, 1), (S, 0)])
def test_two_overlapping_constraints_give_core_size_two(cell, value):
    assert core_size(CROSSING, cell, value, 1) is None
    assert core_size(CROSSING, cell, value, 2) == 2
    assert core_size(CROSSING, cell, value) == 2


def test_undetermined_cell_is_rejected():
    with pytest.raises(ValueError):
        core_size(CROSSING, Q, 1)
    with pytest.raises(ValueError):
        core_size(CROSSING, P, 0)


def test_single_constraint_gives_core_size_one():
    cons = [Constraint(frozenset({1, 2, 3}), 3), Constraint(frozenset({3, 4}), 1)]
    assert core_size(cons, 1, 1, 1) == 1
    assert core_size(cons, 4, 0, 1) is None
    assert core_size(cons, 4, 0, 2) == 2


def game_states(d, L, periodic, seeds):
    for board in boards(d, L, periodic, seeds):
        kn = Knowledge(board)
        yield kn
        while True:
            kn.propagate()
            if kn.won:
                break
            yield kn
            found = infer(kn.constraints()).determined
            if not found:
                break
            kn.apply(found)


SMALL = [(2, 4, False), (2, 4, True), (2, 5, False), (2, 5, True), (3, 3, False)]
BOUND = 6


def test_core_sizes_match_subset_enumeration():
    sizes = set()
    for case in SMALL:
        for kn in game_states(*case, range(10)):
            cons = kn.constraints()
            inference = infer(cons)
            search = CoreSearch(cons, inference)
            raw = raw_constraints(kn)
            at_most_two = {}
            wants = {}
            for x, v in sorted(inference.determined.items()):
                want = wants[x] = core_size_by_subsets(raw, x, v, BOUND)
                got = [search.at_most(x, b) for b in range(1, BOUND + 1)]
                assert got == [want if want is not None and want <= b else None for b in range(1, BOUND + 1)]
                sizes.add(want)
                if want is not None and want <= 2:
                    at_most_two[x] = v
            assert pair_determined(cons) == at_most_two
            if wants:
                # 最小のコアサイズを下限として渡すと、見つけたコアをほかのマスと共有する道筋を通る
                floor = CoreSearch(cons, inference, min_core=min(BOUND + 1 if w is None else w for w in wants.values()))
                for x, want in sorted(wants.items()):
                    assert floor.at_most(x, BOUND) == want
            candidates = infer(cons, complete=False)
            assert inference.determined.items() <= candidates.determined.items()
            loose = CoreSearch(cons, candidates)
            for x, v in sorted(candidates.determined.items()):
                want = search.at_most(x, BOUND) if x in inference.determined else None
                assert loose.at_most(x, BOUND) == want
    assert sizes == {1, 2, 3, 4, 5, 6, None}


def test_hitting_set_matches_brute_force():
    rng = random.Random(1)
    for _ in range(2000):
        n = rng.randint(1, 8)
        sets = [sum(1 << e for e in rng.sample(range(n), rng.randint(1, n))) for _ in range(rng.randint(0, 7))]
        smallest = next(
            k for k in range(n + 1) if any(all(s & sum(1 << e for e in c) for s in sets) for c in combinations(range(n), k))
        )
        columns = {}
        for i, s in enumerate(sets):
            for e in range(n):
                if s >> e & 1:
                    columns[e] = columns.get(e, 0) | 1 << i
        for size in range(n + 1):
            h = hitting_set(sets, columns, size)
            if size < smallest:
                assert h is None
            else:
                assert h is not None and h.bit_count() <= size and all(s & h for s in sets)
