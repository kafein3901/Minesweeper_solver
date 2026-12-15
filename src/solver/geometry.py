from dataclasses import dataclass, field
from functools import cache


@dataclass(frozen=True)
class Geometry:
    """d 次元・一辺 L の格子。マスは 0..N-1 の整数で、座標 (c_0, ..., c_{d-1}) は c_0 + c_1 L + ... に対応する。"""

    d: int
    L: int
    periodic: bool
    neighbors: tuple[tuple[int, ...], ...] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.d < 1 or self.L < 2:
            raise ValueError(f"d >= 1, L >= 2 が必要: d={self.d}, L={self.L}")
        if self.periodic and self.L < 3:
            raise ValueError(f"周期境界では L >= 3 が必要: L={self.L}")
        object.__setattr__(self, "neighbors", _neighbors(self.d, self.L, self.periodic))

    @property
    def N(self) -> int:
        return self.L**self.d

    def coords(self, cell: int) -> tuple[int, ...]:
        out = []
        for _ in range(self.d):
            cell, c = divmod(cell, self.L)
            out.append(c)
        return tuple(out)

    def cell(self, coords: tuple[int, ...]) -> int:
        return sum(c * self.L**i for i, c in enumerate(coords))


@cache
def geometry(d: int, L: int, periodic: bool) -> Geometry:
    return Geometry(d, L, periodic)


def _neighbors(d: int, L: int, periodic: bool) -> tuple[tuple[int, ...], ...]:
    if periodic:
        axis = [((c - 1) % L, c, (c + 1) % L) for c in range(L)]
    else:
        axis = [tuple(v for v in (c - 1, c, c + 1) if 0 <= v < L) for c in range(L)]
    out = []
    for cell in range(L**d):
        sums = [0]
        rest = cell
        stride = 1
        for _ in range(d):
            rest, c = divmod(rest, L)
            sums = [s + v * stride for s in sums for v in axis[c]]
            stride *= L
        sums.remove(cell)
        out.append(tuple(sums))
    return tuple(out)
