from typing import NamedTuple

from .board import Board

UNKNOWN, OPENED, MINE = 0, 1, 2


class Constraint(NamedTuple):
    """scope のマスのうち、ちょうど value 個が地雷。"""

    scope: frozenset[int]
    value: int


class Knowledge:
    """推論器が知っていること：各マスの状態と、開封済みマスの数字。Board への問い合わせはここだけが行う。"""

    def __init__(self, board: Board) -> None:
        g = board.geometry
        self.board = board
        self.neighbors = g.neighbors
        self.N = g.N
        self.M = board.M
        self.status = bytearray(self.N)
        self.label = [0] * self.N
        self.unknown_nbrs = [len(n) for n in self.neighbors]
        self.mine_nbrs = [0] * self.N
        self.opened = 0
        self.mines = 0
        self._dirty: list[int] = []
        self.open(board.start)

    def copy(self) -> "Knowledge":
        """同じ盤面について、今の状態から別に推論を進められる写し。"""
        other = object.__new__(Knowledge)
        other.__dict__.update(self.__dict__)
        other.status = self.status.copy()
        other.label = self.label.copy()
        other.unknown_nbrs = self.unknown_nbrs.copy()
        other.mine_nbrs = self.mine_nbrs.copy()
        other._dirty = self._dirty.copy()
        return other

    @property
    def won(self) -> bool:
        return self.opened == self.N - self.M

    def open(self, cell: int) -> None:
        self.label[cell] = self.board.open(cell)
        self.status[cell] = OPENED
        self.opened += 1
        self._touch(cell, mine=False)
        self._dirty.append(cell)

    def solution(self) -> frozenset[int]:
        return self.board.solution()

    def flag(self, cell: int) -> None:
        self.board.check_mine(cell)
        self.status[cell] = MINE
        self.mines += 1
        self._touch(cell, mine=True)

    def _touch(self, cell: int, mine: bool) -> None:
        status, unknown_nbrs, mine_nbrs, dirty = self.status, self.unknown_nbrs, self.mine_nbrs, self._dirty
        for y in self.neighbors[cell]:
            unknown_nbrs[y] -= 1
            if mine:
                mine_nbrs[y] += 1
            if status[y] == OPENED:
                dirty.append(y)

    def apply(self, values: dict[int, int]) -> None:
        """values[cell] が 1 なら地雷と判定し、0 なら開ける。"""
        for cell in sorted(values):
            if self.status[cell] == UNKNOWN:
                (self.flag if values[cell] else self.open)(cell)

    def propagate(self) -> None:
        """コアサイズ1の推論（1つの制約だけで決まるマス）を、決まるものがなくなるまで繰り返す。"""
        status, neighbors, dirty = self.status, self.neighbors, self._dirty
        while not self.won:
            while dirty and not self.won:
                c = dirty.pop()
                u = self.unknown_nbrs[c]
                if not u:
                    continue
                eff = self.label[c] - self.mine_nbrs[c]
                if eff == 0 or eff == u:
                    act = self.open if eff == 0 else self.flag
                    for y in neighbors[c]:
                        if status[y] == UNKNOWN:
                            act(y)
            if self.won or self.mines != self.M:
                return
            for c in range(self.N):
                if status[c] == UNKNOWN:
                    self.open(c)

    def constraints(self) -> list[Constraint]:
        """開封済みマスの制約（有効ラベル）と全地雷数の制約 G。scope が同じ制約は1つにまとめ、空の制約は除く。"""
        status = self.status
        by_scope: dict[frozenset[int], int] = {}
        for c in range(self.N):
            if status[c] == OPENED and self.unknown_nbrs[c]:
                scope = frozenset(y for y in self.neighbors[c] if status[y] == UNKNOWN)
                by_scope.setdefault(scope, self.label[c] - self.mine_nbrs[c])
        unknown = frozenset(c for c in range(self.N) if status[c] == UNKNOWN)
        if unknown:
            by_scope.setdefault(unknown, self.M - self.mines)
        return [Constraint(s, v) for s, v in by_scope.items()]

    def frontier(self) -> frozenset[int]:
        """開封済みマスに隣接する未確定マス。"""
        status = self.status
        return frozenset(
            c for c in range(self.N) if status[c] == UNKNOWN and any(status[y] == OPENED for y in self.neighbors[c])
        )
