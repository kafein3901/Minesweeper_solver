import sys
from array import array
from dataclasses import dataclass
from hashlib import blake2b

from .knowledge import Constraint


@dataclass(frozen=True)
class Regions:
    """制約に含まれるかの組（シグネチャ）が同じマスをまとめた領域。cells[r] は領域 r のマス（昇順）、members[i] は制約 i が含む領域。"""

    cells: list[list[int]]
    members: list[list[int]]


def regions_of(constraints: list[Constraint]) -> Regions:
    signature: dict[int, list[int]] = {}
    for i, c in enumerate(constraints):
        for y in c.scope:
            signature.setdefault(y, []).append(i)
    groups: dict[tuple[int, ...], list[int]] = {}
    for y in sorted(signature):
        groups.setdefault(tuple(signature[y]), []).append(y)
    members: list[list[int]] = [[] for _ in constraints]
    for r, key in enumerate(groups):
        for i in key:
            members[i].append(r)
    return Regions(list(groups.values()), members)


@dataclass(frozen=True)
class Inference:
    """determined[cell] は全ての制約から確定する値（1 が地雷、0 が安全）。witness は全ての制約を満たす解の1つの地雷の集合。"""

    determined: dict[int, int]
    witness: frozenset[int]


def infer(constraints: list[Constraint], complete: bool = True) -> Inference:
    """完全推論。領域ごとに「n_r > 0 の解」と「n_r < |r| の解」を探し、片方がなければその領域は確定する。

    まだ示せていない側を1つずつ条件にして解を探す。見つけた解は、条件にした側のほかに、その解で成り立つ全ての側を示す。
    解がなければ、その側は成り立たない。witness は最初に見つけた解。

    complete が False なら、最初の解1つだけで止める。このとき determined は、その解で地雷数が 0 か領域の大きさの領域のマス
    （候補）で、確定するマスを全て含むが、確定しないマスも含みうる。値は witness での値で、確定するマスでは確定した値と一致する。
    """
    regions = regions_of(constraints)
    sizes = [len(r) for r in regions.cells]
    model = _Model(sizes, regions.members, [c.value for c in constraints])
    has_mine = [False] * len(sizes)
    has_safe = [False] * len(sizes)
    witness = model.find(None, [0] * len(sizes))
    if witness is None:
        raise ValueError("制約が矛盾している")
    _mark(witness, sizes, has_mine, has_safe)
    guide = witness
    if complete:
        for r in range(len(sizes)):
            for mine_side, seen in ((True, has_mine), (False, has_safe)):
                if not seen[r]:
                    solution = model.find((r, mine_side), guide)
                    if solution is not None:
                        _mark(solution, sizes, has_mine, has_safe)
                        guide = solution

    determined = {}
    for r, cells in enumerate(regions.cells):
        if not has_mine[r] or not has_safe[r]:
            value = 0 if not has_mine[r] else 1
            for y in cells:
                determined[y] = value
    mines = frozenset(y for r, cells in enumerate(regions.cells) for y in cells[: witness[r]])
    return Inference(determined, mines)


def _mark(solution: list[int], sizes: list[int], has_mine: list[bool], has_safe: list[bool]) -> None:
    for r, n in enumerate(solution):
        if n > 0:
            has_mine[r] = True
        if n < sizes[r]:
            has_safe[r] = True


# 覚えておく解のない問題の数の上限。1つ約100バイトなので、上限で約50MB。
_FAILED_LIMIT = 500_000


class _Model:
    """領域ごとの地雷数 n_r の範囲 [lo[r], hi[r]] と、各式「含む領域の n_r の和 = value」の探索。

    式 j の範囲の和 smin[j], smax[j] を持ち、範囲を狭めるたびに変えた値を trail に積む。戻すときは trail を巻き戻す。
    """

    def __init__(self, sizes: list[int], members: list[list[int]], values: list[int]) -> None:
        self.sizes = sizes
        self.values = values
        # 大きい領域から並べ、式の余裕より小さい領域に来たら狭められる領域はもうないので打ち切る。
        self.members = [sorted(mem, key=lambda r: -sizes[r]) for mem in members]
        self.of_region: list[list[int]] = [[] for _ in sizes]
        for j, mem in enumerate(members):
            for r in mem:
                self.of_region[r].append(j)
        self.lo = [0] * len(sizes)
        self.hi = sizes[:]
        self.smin = [0] * len(members)
        self.smax = [sum(sizes[r] for r in mem) for mem in members]
        self.trail: list[tuple[int, int, int]] = []
        self.queue = list(range(len(members)))
        self.queued = [True] * len(members)
        # open[j] は式 j の中でまだ値が決まっていない領域の数。
        self.open = [len(mem) for mem in members]
        # 全ての領域を含む式（全地雷数の制約 G）を大域の式、それ以外を局所の式と呼ぶ。relaxed の間は G で範囲を狭めない。
        self.globals = [j for j, mem in enumerate(members) if len(mem) == len(sizes)]
        self.globalset = set(self.globals)
        self.relaxed = False
        self.consistent = self._propagate()
        self.base = len(self.trail)
        # free は局所の式に含まれない領域（内部のマス）、local はそれ以外の領域。
        self.local_of = [[j for j in js if len(members[j]) < len(sizes)] for js in self.of_region]
        self.free = [r for r, js in enumerate(self.local_of) if not js]
        self.local = [r for r, js in enumerate(self.local_of) if js]
        self.guide: list[int] = []
        # 解がなかった問題の値。G を外した問題（failed）と G を入れた問題（failed_whole）で値の作り方が違うので分ける。
        self.failed: set[bytes] = set()
        self.failed_whole: set[bytes] = set()

    def find(self, side: tuple[int, bool] | None, guide: list[int]) -> list[int] | None:
        """side = (r, True) なら n_r > 0、(r, False) なら n_r < |r| を条件に、全ての式を満たす解を探す。なければ None。

        各領域の値は guide[r] に近い順に試す。guide が前に見つけた解なら、変える必要のある領域だけが変わる。
        まず大域の式 G を外した問題を、局所の式でつながる組ごとに解き、最後に内部の領域で G を満たす（_relaxed）。
        G を外した問題に解がなければ、元の問題にも解はない。G を満たせなかったときだけ、G を入れたまま全ての領域を探す。
        """
        if not self.consistent:
            return None
        self.guide = guide
        sizes = self.sizes
        # 探索は領域を1つ決めるごとに _solve と _branch を1段ずつ深く呼ぶ。
        sys.setrecursionlimit(max(sys.getrecursionlimit(), 2 * len(sizes) + 1000))
        ok = True
        if side is not None:
            r, mine_side = side
            ok = self._assign(r, 1, sizes[r]) if mine_side else self._assign(r, 0, sizes[r] - 1)
        solution = None
        if ok:
            mark = len(self.trail)
            found = self._relaxed()
            if found is None:
                self._undo(mark)
                found = self._solve(range(len(sizes)))
            if found:
                solution = self.lo[:]
        self._undo(self.base)
        return solution

    def _relaxed(self) -> bool | None:
        """G を外して局所の領域を決め、内部の領域で G を満たす。G を外した問題に解がなければ False、G を満たせなければ None。"""
        self.relaxed = True
        ok = self._solve(self.local)
        self.relaxed = False
        if not ok:
            return False
        for j in self.globals:
            if not self.queued[j]:
                self.queued[j] = True
                self.queue.append(j)
        if self._propagate() and self._solve(self.free):
            return True
        return None

    def _solve(self, regions) -> bool:
        """regions のうち値が決まっていない領域の値を全て決める。決められなければ、状態を呼ぶ前に戻して False。"""
        mark = len(self.trail)
        for part in self._split(regions):
            if not self._branch(part):
                self._undo(mark)
                return False
        return True

    def _branch(self, part: list[int]) -> bool:
        r = self._select(part)
        if r is None:
            return True
        key = self._key(part)
        failed = self.failed if self.relaxed else self.failed_whole
        if key in failed:
            return False
        mark = len(self.trail)
        for n in _near(self.guide[r], self.lo[r], self.hi[r]):
            if self._assign(r, n, n) and self._solve(part):
                return True
            self._undo(mark)
        if len(failed) >= _FAILED_LIMIT:
            failed.clear()
        failed.add(key)
        return False

    def _key(self, part: list[int]) -> bytes:
        """part の残りの問題を表す値：値が決まっていない領域の範囲と、それを含む式の残りの値（決まった領域の分を引いた value）。

        同じ値の問題は解があるかどうかも同じなので、解がなかった問題の値を failed に覚えておけば、別の道から同じ問題に来たときに探さずに済む。
        G を外して解いている間は G を含めない。G を入れて解くときは、G は part の外の領域ともつながるので、全ての領域で作る。
        値は4次元では数千個の整数になるので、128ビットのハッシュ値にして覚える。別の問題が同じハッシュ値になる確率は無視できる。
        """
        lo, hi, smin, values = self.lo, self.hi, self.smin, self.values
        if self.relaxed:
            of, regions = self.local_of, sorted(part)
        else:
            of, regions = self.of_region, range(len(lo))
        numbers = array("q")
        rest: dict[int, int] = {}
        for r in regions:
            low = lo[r]
            if low < hi[r]:
                numbers.extend((r, low, hi[r]))
                for j in of[r]:
                    rest[j] = rest.get(j, 0) + low
        numbers.append(-1)
        for j in sorted(rest):
            numbers.extend((j, values[j] - smin[j] + rest[j]))
        return blake2b(numbers.tobytes(), digest_size=16).digest()

    def _split(self, regions) -> list[list[int]]:
        """値が決まっていない領域を、互いに独立に決められる組に分ける。G を外して解いている間だけ、局所の式でつながらない組に分ける。"""
        lo, hi = self.lo, self.hi
        unfixed = [r for r in regions if lo[r] < hi[r]]
        if not self.relaxed:
            return [unfixed] if unfixed else []
        members, open_, local_of = self.members, self.open, self.local_of
        seen = set()
        done = set()
        parts = []
        for root in unfixed:
            if root in seen:
                continue
            seen.add(root)
            part = [root]
            for r in part:
                for j in local_of[r]:
                    if open_[j] and j not in done:
                        done.add(j)
                        for q in members[j]:
                            if q not in seen and lo[q] < hi[q]:
                                seen.add(q)
                                part.append(q)
            parts.append(part)
        return parts

    def _select(self, part: list[int]) -> int | None:
        """値が決まっていない領域が最も少ない局所の式から、範囲が最も狭い領域を選ぶ。なければ値が決まっていない任意の領域。"""
        open_, lo, hi, local_of = self.open, self.lo, self.hi, self.local_of
        best, fewest, anyone = None, None, None
        for r in part:
            if lo[r] == hi[r]:
                continue
            anyone = r
            for j in local_of[r]:
                k = open_[j]
                if fewest is None or k < fewest:
                    best, fewest = j, k
        if best is None:
            return anyone
        choice, width = None, None
        for r in self.members[best]:
            w = hi[r] - lo[r]
            if w and (width is None or w < width):
                choice, width = r, w
        return choice

    def _assign(self, r: int, nlo: int, nhi: int) -> bool:
        return self._set(r, nlo, nhi) and self._propagate()

    def _set(self, r: int, nlo: int, nhi: int) -> bool:
        lo, hi = self.lo[r], self.hi[r]
        if nlo < lo:
            nlo = lo
        if nhi > hi:
            nhi = hi
        if nlo > nhi:
            return False
        if nlo == lo and nhi == hi:
            return True
        self.trail.append((r, lo, hi))
        self.lo[r] = nlo
        self.hi[r] = nhi
        dlo, dhi, fixed = nlo - lo, hi - nhi, nlo == nhi
        smin, smax, queued, queue, open_ = self.smin, self.smax, self.queued, self.queue, self.open
        for j in self.of_region[r]:
            smin[j] += dlo
            smax[j] -= dhi
            if fixed:
                open_[j] -= 1
            if not queued[j]:
                queued[j] = True
                queue.append(j)
        return True

    def _propagate(self) -> bool:
        """式ごとに、他の領域の範囲から各領域の範囲を狭める。範囲が空になるか和が value に届かなければ False。"""
        queue, queued, values, smin, smax = self.queue, self.queued, self.values, self.smin, self.smax
        lo, hi, sizes, members = self.lo, self.hi, self.sizes, self.members
        skip = self.globalset if self.relaxed else ()
        while queue:
            j = queue.pop()
            queued[j] = False
            if j in skip:
                continue
            up = values[j] - smin[j]
            down = smax[j] - values[j]
            if up < 0 or down < 0:
                return self._clear()
            slack = min(up, down)
            for r in members[j]:
                if sizes[r] <= slack:
                    break
                low, high = lo[r], hi[r]
                if high - low > slack and not self._set(r, max(low, high - down), min(high, low + up)):
                    return self._clear()
        return True

    def _clear(self) -> bool:
        for j in self.queue:
            self.queued[j] = False
        self.queue.clear()
        return False

    def _undo(self, mark: int) -> None:
        trail, lo, hi, smin, smax, of_region, open_ = self.trail, self.lo, self.hi, self.smin, self.smax, self.of_region, self.open
        while len(trail) > mark:
            r, low, high = trail.pop()
            dlo, dhi, freed = lo[r] - low, high - hi[r], lo[r] == hi[r]
            for j in of_region[r]:
                smin[j] -= dlo
                smax[j] += dhi
                if freed:
                    open_[j] += 1
            lo[r] = low
            hi[r] = high


def _near(center: int, lo: int, hi: int):
    """[lo, hi] の値を center に近い順に返す。"""
    center = min(max(center, lo), hi)
    yield center
    for step in range(1, hi - lo + 1):
        if center - step >= lo:
            yield center - step
        if center + step <= hi:
            yield center + step
