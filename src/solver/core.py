"""コアサイズ：マス x を確定させるのに十分な制約の集合の最小の大きさ。暗黙ヒッティングセット法（IHS）で上限付きで求める。

x が値 v に確定するとき、制約の集合 S が x のコアであることは「S と x = 1 - v が同時には満たせない」ことと同じ。
IHS は「訂正集合」（x = 1 - v を満たす割り当てが破る制約の集合）を集め、どのコアも全ての訂正集合と交わることを使う。
"""

import math
from dataclasses import dataclass, field
from functools import cache
from itertools import islice

from .inference import Inference, infer
from .knowledge import Constraint

_SCAN_LIMIT = 64


@dataclass
class _Progress:
    """1マスの IHS の途中経過。columns[e] は制約 e を含む訂正集合の番号のビット集合。"""

    corrections: list[int] = field(default_factory=list)
    columns: dict[int, int] = field(default_factory=dict)
    lower: float = 0
    core: int | None = None

    def add(self, correction: int, elements: list[int]) -> None:
        bit = 1 << len(self.corrections)
        self.corrections.append(correction)
        columns = self.columns
        for e in elements:
            columns[e] = columns.get(e, 0) | bit


class CoreSearch:
    """1つの状態の制約について、確定したマスのコアサイズを上限付きで求める。マスごとに訂正集合を残し、上限を上げたら続きから探す。

    inference.determined は確定しないマスを含む候補でもよい。確定しないマスは、全ての制約を満たす割り当てが見つかった時点でコアサイズ ∞ とする。
    min_core は、どのマスのコアサイズもそれ以上だとわかっている値。
    """

    def __init__(self, constraints: list[Constraint], inference: Inference, min_core: int = 0) -> None:
        self.min_core = min_core
        self.scopes = [c.scope for c in constraints]
        self.values = [c.value for c in constraints]
        self.determined = inference.determined
        self.witness = inference.witness
        self.member: dict[int, list[int]] = {}
        for j, scope in enumerate(self.scopes):
            for y in scope:
                self.member.setdefault(y, []).append(j)
        self.member_mask: dict[int, int] = {y: sum(1 << j for j in js) for y, js in self.member.items()}
        self.witness_count = [len(scope & self.witness) for scope in self.scopes]
        self.scope_mask = [_mask(scope) for scope in self.scopes]
        self.witness_mask = _mask(self.witness)
        self.private: list[list[int]] = [[] for _ in constraints]
        for y, js in self.member.items():
            if len(js) == 1:
                self.private[js[0]].append(y)
        self._progress: dict[int, _Progress] = {}

    def at_most(self, cell: int, bound: int) -> int | None:
        """cell のコアサイズが bound 以下ならその値、そうでなければ None。"""
        p = self._progress_of(cell)
        hs = None
        search = None
        while p.core is None:
            if p.lower > bound:
                return None
            if hs is not None:
                # 前の繰り返しの hs と交わらないのは、そのとき加えた訂正集合だけなので、入れ替えで直せないか先に試す
                hs = _swap(p.corrections, p.columns, hs)
            if hs is None:
                if search is None:
                    search = hitting_sets(p.corrections, p.columns, p.lower)
                hs = next(search, None)
            if hs is None:
                p.lower += 1
                search = None
                continue
            chosen = _bits(hs)
            correction = self._correction(cell, chosen)
            if correction is None:
                p.core = len(chosen)
                self._share(cell, chosen)
        return p.core if p.core <= bound else None

    def restrict(self, determined: dict[int, int]) -> None:
        """完全推論の確定マス determined を受け取り、それに含まれない候補のマスのコアサイズを ∞ にする。"""
        for y in self.determined:
            if y not in determined:
                self._progress_of(y).lower = math.inf

    def _progress_of(self, cell: int) -> _Progress:
        p = self._progress.get(cell)
        if p is None:
            p = self._progress[cell] = _Progress(lower=self.min_core)
        return p

    def _share(self, x: int, core: list[int]) -> None:
        """x のコア core が確定させるほかのマスにも、コアサイズ len(core) を記録する。

        下限が len(core) に届いているマスだけを調べる。そのマスのコアサイズは下限以上で len(core) 以下なので、len(core) に決まる。
        """
        size = len(core)
        for y in set().union(*(self.scopes[j] for j in core)):
            v = self.determined.get(y)
            if v is None or y == x:
                continue
            p = self._progress_of(y)
            if p.core is None and size <= p.lower < math.inf and _ChosenModel(self, y, 1 - v, core).solve() is None:
                p.core = size

    def _correction(self, x: int, chosen: list[int]) -> int | None:
        """chosen の制約と x = 1 - v を満たす割り当てを証拠解から作り、それが破る制約の集合（ビット集合）を x の訂正集合に加えて返す。満たせなければ None。

        証拠解では確定したマスは全て確定した値を取るので、この割り当てで反転した確定マス y にとっても、破る制約の集合は y の訂正集合になる。
        それでも y には加えない。y の訂正集合が増えて追加とヒッティングセットの探索が重くなり、繰り返しが減る分より遅くなる
        （4次元周期境界 ρ=0.06 seed 1 で、繰り返しは約1割減るが at_most は約2割遅くなった）。
        全ての制約を満たす割り当てなら、反転した y も確定しないので、それは y にも記録する。
        """
        v = self.determined[x]
        flips = _Flips(self, set(chosen))
        flips.flip(x, 1 - 2 * v)
        if chosen:
            model = _ChosenModel(self, x, 1 - v, chosen)
            counts = model.solve()
            if counts is None:
                return None
            for region, n in zip(model.regions, counts):
                change = n - region.witness_count
                if change:
                    count = abs(change)
                    flips.pick(region.candidates(self, model, change > 0, max(count, _SCAN_LIMIT)), count, 1 if change > 0 else -1)
        flips.repair()
        violated = [j for j, d in flips.delta.items() if d]
        if not violated:
            # 全ての制約を満たす割り当てで反転したマスは確定しない（determined が候補のとき）。コアサイズは ∞。
            for y in flips.flipped:
                if y in self.determined:
                    self._progress_of(y).lower = math.inf
            return 0
        mask = 0
        for j in violated:
            mask |= 1 << j
        self._progress[x].add(mask, violated)
        return mask


@dataclass
class _Region:
    """cells はマスのビット集合。None は最大の制約だけに含まれるマス。"""

    signature: int
    cells: int | None
    size: int
    witness_count: int

    def candidates(self, search: CoreSearch, model: "_ChosenModel", to_mine: bool, limit: int) -> list[int]:
        """反転できるマスを、先頭から limit 個まで返す。"""
        if self.cells is None:
            w = search.witness
            return list(islice((y for y in model.implicit_cells() if (y in w) != to_mine), limit))
        return _bits(self.cells & ~search.witness_mask if to_mine else self.cells & search.witness_mask)[:limit]


class _ChosenModel:
    """chosen の制約だけの領域モデル。x は1マスの領域として値を固定する。最大の制約だけに含まれるマスはリストにせず、数だけ持つ。"""

    def __init__(self, search: CoreSearch, x: int, xv: int, chosen: list[int]) -> None:
        scopes, masks = search.scopes, search.scope_mask
        self.search, self.x = search, x
        self.big = max(chosen, key=lambda j: len(scopes[j]))
        big_bit = 1 << chosen.index(self.big)
        big_scope, big_mask = scopes[self.big], masks[self.big]
        # big 以外の chosen の制約の x 以外のマスを、含む制約の組（ビット p が chosen[p]）ごとに分ける。マスの集合はビット集合で持つ
        parts: list[tuple[int, int]] = []
        seen = 1 << x
        for p, j in enumerate(chosen):
            if j != self.big:
                scope = masks[j]
                inner = [(sig | 1 << p, cells & scope) for sig, cells in parts if cells & scope]
                outer = [(sig, cells & ~scope) for sig, cells in parts if cells & ~scope]
                parts = [(1 << p, scope & ~seen)] + inner + outer
                seen |= scope
        w = search.witness
        wm = search.witness_mask
        self.regions: list[_Region] = []
        inside_size = inside_w = 0
        for sig, cells in parts:
            for s, region in ((sig | big_bit, cells & big_mask), (sig, cells & ~big_mask)):
                if region:
                    size, count = region.bit_count(), (region & wm).bit_count()
                    self.regions.append(_Region(s, region, size, count))
                    if s & big_bit:
                        inside_size += size
                        inside_w += count
        x_in_big = x in big_scope
        implicit_size = len(big_scope) - inside_size - x_in_big
        if implicit_size:
            implicit_w = search.witness_count[self.big] - inside_w - (x_in_big and x in w)
            self.regions.append(_Region(big_bit, None, implicit_size, implicit_w))
        self.targets = [search.values[j] - (xv if x in scopes[j] else 0) for j in chosen]
        self._exclude = seen

    def implicit_cells(self):
        """最大の制約だけに含まれるマス。ほかのどの制約にも含まれないマスを先に返す（反転しても chosen 以外の制約を破らない）。"""
        search, exclude = self.search, self._exclude
        yield from (y for y in search.private[self.big] if not exclude >> y & 1)
        yield from (y for y in search.scopes[self.big] if not exclude >> y & 1 and len(search.member[y]) > 1)

    def solve(self) -> list[int] | None:
        """各式「含む領域の地雷数の和 = target」を満たす領域ごとの地雷数を、証拠解の数に近い順に探す。"""
        n_eq = len(self.targets)
        slack_cap = [0] * n_eq
        slack_of: list[list[int]] = [[] for _ in range(n_eq)]
        multi = []
        for r, region in enumerate(self.regions):
            eqs = _signature_bits(region.signature)
            if len(eqs) == 1:
                slack_cap[eqs[0]] += region.size
                slack_of[eqs[0]].append(r)
            else:
                multi.append((r, eqs))
        multi.sort(key=lambda item: (-len(item[1]), self.regions[item[0]].size))
        open_cap = slack_cap[:]
        for r, eqs in multi:
            for p in eqs:
                open_cap[p] += self.regions[r].size
        assigned = [0] * n_eq
        counts = [0] * len(self.regions)
        targets = self.targets

        def feasible(eqs):
            for p in eqs:
                a = assigned[p]
                if a > targets[p] or targets[p] > a + open_cap[p]:
                    return False
            return True

        def rec(i):
            if i == len(multi):
                return True
            r, eqs = multi[i]
            region = self.regions[r]
            for p in eqs:
                open_cap[p] -= region.size
            for n in _near_first(region.witness_count, region.size):
                for p in eqs:
                    assigned[p] += n
                ok = feasible(eqs) and rec(i + 1)
                for p in eqs:
                    assigned[p] -= n
                if ok:
                    counts[r] = n
                    for p in eqs:
                        assigned[p] += n
                    return True
            for p in eqs:
                open_cap[p] += region.size
            return False

        if not feasible(range(n_eq)) or not rec(0):
            return None
        for p in range(n_eq):
            need = targets[p] - assigned[p]
            rs = slack_of[p]
            for r in rs:
                counts[r] = self.regions[r].witness_count
            excess = sum(counts[r] for r in rs) - need
            for r in rs:
                if excess > 0:
                    step = min(excess, counts[r])
                elif excess < 0:
                    step = max(excess, counts[r] - self.regions[r].size)
                else:
                    break
                counts[r] -= step
                excess -= step
        return counts


class _Flips:
    """証拠解からの変更と、各制約の地雷数の変化量。chosen の制約は変化量 0 のまま保つ。"""

    def __init__(self, search: CoreSearch, chosen: set[int]) -> None:
        self.search = search
        self.chosen = chosen
        self.flipped: set[int] = set()
        self.delta: dict[int, int] = {}

    def flip(self, y: int, direction: int) -> None:
        self.flipped.add(y)
        delta = self.delta
        get = delta.get
        for j in self.search.member[y]:
            delta[j] = get(j, 0) + direction

    def pick(self, candidates: list[int], count: int, direction: int) -> None:
        """候補（先頭から max(count, _SCAN_LIMIT) 個まで）から、破る制約が増えにくい count 個を反転する。

        y を反転したときの chosen 以外の制約の |変化量| の和の増え方は、y を含む制約の数から、変化量が反転と逆向きの制約の数の2倍を引いたもの。
        候補は1つの領域のマスで、含む chosen の制約が共通なので、chosen の制約を除かずに数えても順位は変わらない。
        """
        if len(candidates) <= count:
            for y in candidates:
                self.flip(y, direction)
            return
        member, member_mask = self.search.member, self.search.member_mask
        opposite = 0
        for j, d in self.delta.items():
            if d * direction < 0:
                opposite |= 1 << j
        scored = [(len(member[y]) - 2 * (member_mask[y] & opposite).bit_count(), y) for y in candidates]
        scored.sort()
        for _, y in scored[:count]:
            self.flip(y, direction)

    def repair(self) -> None:
        """chosen にない制約の変化量を、その制約だけに含まれるマスを反転して 0 に戻す。"""
        w = self.search.witness
        for j, d in list(self.delta.items()):
            if not d or j in self.chosen:
                continue
            direction = -1 if d > 0 else 1
            for y in self.search.private[j]:
                if self.delta[j] == 0:
                    break
                is_mine = (y in w) != (y in self.flipped)
                if y not in self.flipped and is_mine == (direction < 0):
                    self.flip(y, direction)


def _mask(cells) -> int:
    mask = 0
    for y in cells:
        mask |= 1 << y
    return mask


def _near_first(center: int, size: int):
    yield center
    for step in range(1, size + 1):
        if center - step >= 0:
            yield center - step
        if center + step <= size:
            yield center + step


def _bits(mask: int) -> list[int]:
    out = []
    while mask:
        low = mask & -mask
        out.append(low.bit_length() - 1)
        mask ^= low
    return out


@cache
def _signature_bits(signature: int) -> list[int]:
    """領域を含む chosen の制約の位置。同じ値が何度も出るので覚えておく。返した list は書き換えない。"""
    return _bits(signature)


def _swap(sets: list[int], columns: dict[int, int], hs: int) -> int | None:
    """最後の集合以外の全てと交わる hs の要素を1つ、最後の集合の要素と入れ替えて、全ての集合と交わる集合を作る。できなければ None。

    IHS で hs が最小ヒッティングセットなら、できた集合も同じ大きさなので最小になる。最初から探すより速い。
    """
    full = (1 << len(sets)) - 1
    elements = _bits(hs)
    for a in elements:
        covered = 0
        for e in elements:
            if e != a:
                covered |= columns[e]
        need = full & ~covered
        # 入れる要素は need の集合の全てに含まれるので、新しい集合から順に8個まで共通部分を取って絞ってから確かめる
        row = -1
        rest = need
        for _ in range(8):
            top = rest.bit_length() - 1
            row &= sets[top]
            rest ^= 1 << top
            if not rest or row & (row - 1) == 0:
                break
        while row:
            low = row & -row
            if not need & ~columns[low.bit_length() - 1]:
                return (hs ^ 1 << a) | low
            row ^= low
    return None


def hitting_sets(sets: list[int], columns: dict[int, int], size: int):
    """sets（ビット集合の列）の全てと交わる、要素数 size 以下の集合を順に返す。

    columns[e] は要素 e を含む集合の番号のビット集合。返した集合が交わらない集合を sets に足し、columns も合わせて直してから
    次を求めると、探索を最初からやり直さずに続きから探す。sets が増えても解は減るだけなので、探し終えた枝に解はない。
    探索の状態は「まだ交わっていない集合の番号」のビット集合 unhit と、その集合から試し終えた要素を除いた行の列 rows で持つ。
    要素 e を選ぶと unhit から columns[e] を消し、rows から e を含む行を除く。残り2つを選ぶところは、行を作らずに unhit と columns で
    調べる（pair）。rec は、まだ交わっていない集合のうち交わるものが、同じ行のほかの要素の交わるものに含まれる要素を試さない。
    その要素を含む解は、要素を入れ替えた解に直せるため。集合が増えて含まれなくなった要素は、後から試す。
    """

    def pair(unhit: int, known: int, chosen: int, allowed: int, branch: int):
        """chosen に allowed の要素を2つまで足した解を返す。branch はまだ交わっていない集合の1つ（allowed の要素だけ）。

        1つ目 e は branch から選ぶ。2つ目は、e と交わらない集合 need の全てに含まれる要素から探す。
        """
        elements = _bits(branch)
        elements.sort(key=lambda e: -(columns[e] & unhit).bit_count())
        banned = 0
        for e in elements:
            bit = 1 << e
            while True:
                if known < len(sets):
                    for j in range(known, len(sets)):
                        if not sets[j] & chosen:
                            unhit |= 1 << j
                    known = len(sets)
                need = unhit & ~columns[e]
                if not need:
                    yield chosen | bit
                    continue
                # 2つ目は need の全ての集合に含まれるので、新しい集合から順に8個まで共通部分を取って絞ってから確かめる
                row = allowed & ~banned
                rest = need
                for _ in range(8):
                    top = rest.bit_length() - 1
                    row &= sets[top]
                    rest ^= 1 << top
                    if not rest or row & (row - 1) == 0:
                        break
                while row:
                    low = row & -row
                    if not need & ~columns[low.bit_length() - 1]:
                        break
                    row ^= low
                if not row:
                    break
                yield chosen | bit | low
            banned |= bit

    def rec(rows: list[int], unhit: int, known: int, budget: int, chosen: int, allowed: int):
        elements: list[int] = []
        skipped: list[int] = []
        banned = 0
        i = 0
        fresh = True
        while True:
            if known < len(sets):
                for j in range(known, len(sets)):
                    s = sets[j]
                    if not s & chosen:
                        unhit |= 1 << j
                        rows.append(s & allowed)
                known = len(sets)
                fresh = True
            if fresh:
                fresh = False
                if not unhit:
                    yield chosen
                    continue
                if not budget:
                    return
                rows.sort(key=int.bit_count)
                if not rows[0]:
                    return
                covered, disjoint = 0, 0
                for r in rows:
                    if not r & covered:
                        covered |= r
                        disjoint += 1
                        if disjoint > budget:
                            return
                if budget == 2:
                    yield from pair(unhit, known, chosen, allowed, rows[0])
                    return
                if not elements:
                    # 交わる集合が、ほかの要素の交わる集合に含まれる要素は試さない（その要素と入れ替えた解がある）
                    covered = []
                    for c, e in sorted(((columns[e] & unhit, e) for e in _bits(rows[0])), key=lambda ce: -ce[0].bit_count()):
                        if any(not c & ~k for k in covered):
                            skipped.append(e)
                        else:
                            covered.append(c)
                            elements.append(e)
                elif skipped:
                    # 集合が増えると含まれなくなることがあるので、そうなった要素を後ろに足して試す
                    covered = [columns[a] & unhit for a in elements]
                    still = []
                    for e in skipped:
                        c = columns[e] & unhit
                        if any(not c & ~k for k in covered):
                            still.append(e)
                        else:
                            covered.append(c)
                            elements.append(e)
                    skipped = still
            if i == len(elements):
                return
            e = elements[i]
            bit = 1 << e
            if not unhit & ~columns[e]:
                yield chosen | bit
                continue
            if budget == 3:
                # rows の行は unhit の集合と1対1なので、e を含まない行がある
                branch = next(r for r in rows if not r & bit) & ~banned
                if branch:
                    yield from pair(unhit & ~columns[e], known, chosen | bit, allowed & ~banned, branch)
            elif budget > 3:
                yield from rec([r & ~banned for r in rows if not r & bit], unhit & ~columns[e], known, budget - 1, chosen | bit,
                               allowed & ~banned)
            banned |= bit
            i += 1

    yield from rec(list(sets), (1 << len(sets)) - 1, len(sets), size, 0, -1)


def pair_determined(constraints: list[Constraint]) -> dict[int, int]:
    """1つか2つの制約だけで確定するマス（コアサイズ2以下）と、その値。

    2つの制約 A, B の領域は A\\B, A∩B, B\\A の3つで、A∩B の地雷数 n の取りうる範囲 [lo, hi] から3つの領域の範囲が決まる。
    重ならない2つの制約は1つずつで確定するマスしか確定させないので、重なる組だけを調べる。G は全ての制約と重なる。
    """
    scopes = [c.scope for c in constraints]
    masks = []
    member: dict[int, list[int]] = {}
    for i, scope in enumerate(scopes):
        mask = 0
        for y in scope:
            mask |= 1 << y
            member.setdefault(y, []).append(i)
        masks.append(mask)
    found: dict[int, int] = {}
    for i, (si, vi) in enumerate(constraints):
        mi, ni = masks[i], len(si)
        if vi in (0, ni):
            found.update(dict.fromkeys(si, 0 if vi == 0 else 1))
        partners = set()
        for y in si:
            partners.update(member[y])
        for j in partners:
            if j <= i:
                continue
            sj, vj = constraints[j]
            c = (mi & masks[j]).bit_count()
            a, b = ni - c, len(sj) - c
            lo, hi = max(0, vi - a, vj - b), min(c, vi, vj)
            # A∩B は n、A\B は vi - n、B\A は vj - n 個の地雷を持つ。範囲の端が 0 か領域の大きさなら確定する。
            if hi == 0 or lo == c:
                found.update(dict.fromkeys(si & sj, 0 if hi == 0 else 1))
            if a and (vi == lo or vi - hi == a):
                found.update(dict.fromkeys(si - sj, 0 if vi == lo else 1))
            if b and (vj == lo or vj - hi == b):
                found.update(dict.fromkeys(sj - si, 0 if vj == lo else 1))
    return found


def core_size(constraints: list[Constraint], cell: int, value: int, bound: int | None = None) -> int | None:
    """制約の一覧だけから cell のコアサイズを求める。cell は value に確定していなければならない。bound を超えるなら None。"""
    inference = infer(constraints)
    if inference.determined.get(cell) != value:
        raise ValueError(f"マス {cell} は値 {value} に確定していない")
    return CoreSearch(constraints, inference).at_most(cell, len(constraints) if bound is None else bound)
