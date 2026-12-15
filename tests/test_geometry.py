from itertools import product
from math import prod

import pytest

from solver import Geometry

SHAPES = [(1, 5), (2, 3), (2, 4), (2, 7), (3, 3), (3, 4), (4, 3), (4, 4)]


def expected_open_count(coords, L):
    return prod(3 - (c == 0) - (c == L - 1) for c in coords) - 1


@pytest.mark.parametrize("d,L", SHAPES)
@pytest.mark.parametrize("periodic", [False, True])
def test_neighbor_counts_match_theory(d, L, periodic):
    g = Geometry(d, L, periodic)
    assert g.N == L**d
    for coords in product(range(L), repeat=d):
        cell = g.cell(coords)
        nbrs = g.neighbors[cell]
        want = 3**d - 1 if periodic else expected_open_count(coords, L)
        assert len(nbrs) == want
        assert len(set(nbrs)) == len(nbrs)
        assert cell not in nbrs


@pytest.mark.parametrize("d,L", SHAPES)
@pytest.mark.parametrize("periodic", [False, True])
def test_neighbor_relation_is_symmetric_and_matches_chebyshev_distance(d, L, periodic):
    g = Geometry(d, L, periodic)

    def axis_distance(a, b):
        diff = abs(a - b)
        return min(diff, L - diff) if periodic else diff

    for x in range(g.N):
        cx = g.coords(x)
        for y in range(g.N):
            cy = g.coords(y)
            adjacent = x != y and all(axis_distance(a, b) <= 1 for a, b in zip(cx, cy))
            assert (y in g.neighbors[x]) == adjacent
            assert (y in g.neighbors[x]) == (x in g.neighbors[y])


@pytest.mark.parametrize("d,L", [(2, 64), (3, 16), (4, 8)])
def test_target_sizes_have_full_neighborhoods_when_periodic(d, L):
    g = Geometry(d, L, True)
    assert g.N == 4096
    assert all(len(n) == 3**d - 1 for n in g.neighbors)


def test_coords_roundtrip():
    g = Geometry(3, 4, False)
    assert [g.cell(g.coords(c)) for c in range(g.N)] == list(range(g.N))


@pytest.mark.parametrize("d,L,periodic", [(2, 2, True), (3, 1, False), (0, 4, False)])
def test_invalid_shapes_raise(d, L, periodic):
    with pytest.raises(ValueError):
        Geometry(d, L, periodic)
