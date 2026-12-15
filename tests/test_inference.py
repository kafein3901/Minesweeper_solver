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


def test_inconsistent_constraints_raise():
    with pytest.raises(ValueError):
        infer([Constraint(frozenset({1, 2}), 2), Constraint(frozenset({2, 3}), 0), Constraint(frozenset({1}), 0)])
