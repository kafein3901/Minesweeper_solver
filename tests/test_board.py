from fractions import Fraction

import pytest

from solver import Geometry, SafetyViolation, generate_board, mine_count


def mines_of(board):
    N = board.geometry.N
    mines = set()
    for c in range(N):
        try:
            board.check_mine(c)
            mines.add(c)
        except SafetyViolation:
            pass
    return mines


def test_mine_count_uses_decimal_value_of_float():
    assert mine_count(100, 0.29) == 29
    assert mine_count(4096, 0.1) == 409
    assert mine_count(10, Fraction(1, 3)) == 3
    assert mine_count(7, 0) == 0


@pytest.mark.parametrize("d,L,periodic,M", [(2, 8, False, 20), (3, 5, True, 30), (4, 4, False, 40)])
def test_same_seed_gives_same_board_and_different_seeds_differ(d, L, periodic, M):
    g = Geometry(d, L, periodic)
    a, b = generate_board(g, M, 7), generate_board(g, M, 7)
    assert a.start == b.start and mines_of(a) == mines_of(b)
    others = {(generate_board(g, M, s).start, frozenset(mines_of(generate_board(g, M, s)))) for s in range(8)}
    assert len(others) > 1


@pytest.mark.parametrize("seed", range(20))
def test_generated_board_has_M_mines_away_from_start(seed):
    g = Geometry(2, 6, False)
    board = generate_board(g, 10, seed)
    mines = mines_of(board)
    assert len(mines) == 10 == board.M
    assert board.start not in mines
    assert not mines & set(g.neighbors[board.start])
    assert board.open(board.start) == 0


def test_open_returns_label_and_rejects_mines():
    g = Geometry(2, 5, False)
    board = generate_board(g, 8, 3)
    mines = mines_of(board)
    for c in range(g.N):
        if c in mines:
            with pytest.raises(SafetyViolation):
                board.open(c)
        else:
            assert board.open(c) == sum(y in mines for y in g.neighbors[c])


def test_too_many_mines_raises():
    g = Geometry(2, 4, False)
    with pytest.raises(ValueError):
        generate_board(g, 16, 0)
    corner_start_room = 16 - 4
    center_start_room = 16 - 9
    with pytest.raises(ValueError):
        generate_board(g, corner_start_room + 1, 0)
    assert generate_board(g, center_start_room, 0).M == center_start_room
