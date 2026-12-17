from bisect import bisect_left
from collections.abc import Callable
from dataclasses import dataclass

from .knowledge import Constraint
from .relaxation import Relaxation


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


def infer(
    constraints: list[Constraint],
    complete: bool = True,
    solution: frozenset[int] | None = None,
    step: Callable[[int, int], None] | None = None,
    first_only: bool = False,
) -> Inference:
    """完全推論。領域ごとに「n_r > 0 の解」と「n_r < |r| の解」を探し、片方がなければその領域は確定する。

    まだ示せていない側を1つずつ条件にして解を探す。見つけた解は、条件にした側のほかに、その解で成り立つ全ての側を示す。
    解がなければ、その側は成り立たない。witness は最初に見つけた解。
    solution（全ての制約を満たす地雷の集合）を渡すと、最初の解を探さずにそれを使う。満たさなければ ValueError を出す。

    step を渡すと、側を条件にして解を探す前ごとに、それまでに探した回数と、まだ解で示せておらず探してもいない側の数
    （これから探す回数の上限で、今から探す側を含む）を渡して呼ぶ。

    1巡目は、1回の探索で矛盾が _CONFLICTS_BEFORE_LP 回を超えたら探索をやめ、その側を LP 緩和（relaxation.py）で調べる（_relax）。
    LP でも決まらなかった側は、ほかの側の証明で値の決まる領域が増えてから、2巡目に上限なしで探す。

    first_only が True なら、解のない側を1つ見つけた時点で止め、determined はその領域のマスだけにする。確定するマスがあるかだけを知りたいときに使う。

    complete が False なら、最初の解1つだけで止める。このとき determined は、その解で地雷数が 0 か領域の大きさの領域のマス
    （候補）で、確定するマスを全て含むが、確定しないマスも含みうる。値は witness での値で、確定するマスでは確定した値と一致する。
    """
    regions = regions_of(constraints)
    sizes = [len(r) for r in regions.cells]
    model = _Model(sizes, regions.members, [c.value for c in constraints])
    has_mine = [False] * len(sizes)
    has_safe = [False] * len(sizes)
    if solution is None:
        witness = model.find(None, [0] * len(sizes))
        if witness is None:
            raise ValueError("制約が矛盾している")
    elif all(len(c.scope & solution) == c.value for c in constraints):
        witness = [sum(y in solution for y in cells) for cells in regions.cells]
    else:
        raise ValueError("solution が制約を満たさない")
    pending = 2 * len(sizes) - _mark(witness, sizes, has_mine, has_safe)
    guide = witness
    if complete:
        relaxation = None
        searched = 0
        later = []
        for limit in (_CONFLICTS_BEFORE_LP, None):
            sides = [(r, mine_side) for r in range(len(sizes)) for mine_side in (True, False)] if limit is not None else later
            for r, mine_side in sides:
                if (has_mine if mine_side else has_safe)[r]:
                    continue
                if step is not None:
                    step(searched, pending)
                searched += 1
                try:
                    solution = model.find((r, mine_side), guide, limit)
                except _GaveUp:
                    if relaxation is None:
                        relaxation = Relaxation(sizes, regions.members, witness)
                    solution = _relax(model, relaxation, regions.members, r, mine_side)
                    if solution is _UNDECIDED:
                        later.append((r, mine_side))
                        continue
                if solution is None:
                    pending -= 1
                    if first_only:
                        value = 0 if mine_side else 1
                        return Inference({y: value for y in regions.cells[r]}, _mines(regions, witness))
                else:
                    pending -= _mark(solution, sizes, has_mine, has_safe)
                    guide = solution

    determined = {}
    for r, cells in enumerate(regions.cells):
        if not has_mine[r] or not has_safe[r]:
            value = 0 if not has_mine[r] else 1
            for y in cells:
                determined[y] = value
    return Inference(determined, _mines(regions, witness))


def _mines(regions: Regions, solution: list[int]) -> frozenset[int]:
    """領域ごとの地雷数 solution を、各領域の先頭のマスから地雷にした地雷の集合。"""
    return frozenset(y for r, cells in enumerate(regions.cells) for y in cells[: solution[r]])


def _relax(model: "_Model", relaxation: Relaxation, members: list[list[int]], r: int, mine_side: bool) -> object:
    """CDCL が上限までに決められなかった側を LP 緩和で調べる。解がないと示せたら None、解を見つけたらその解、どちらでもなければ _UNDECIDED。

    LP の最適な基底から式の組み合わせが得られたら、それで値が決まる領域を全てレベル 0 で決める。その側も決まれば解はない。
    LP の点で n_r が側の境界に届き、点を丸めた整数の値が全ての式を満たせば、それは側を満たす解になる。
    """
    sizes = model.sizes
    target = 1 if mine_side else sizes[r] - 1
    y = relaxation.combination(r, mine_side, target, _LP_PIVOTS)
    if y is not None:
        for q, value in _implied(y, members, model.values, model.lo, model.hi):
            model.fix(q, value)
            relaxation.fix(q, value)
        if (model.hi[r] if mine_side else sizes[r] - model.lo[r]) == 0:
            return None
        return _UNDECIDED
    point = relaxation.point(sizes)
    if (point[r] > 0 if mine_side else point[r] < sizes[r]) and all(
        sum(point[q] for q in mem) == value for mem, value in zip(members, model.values)
    ):
        return point
    return _UNDECIDED


def _implied(y: list[int], members: list[list[int]], values: list[int], lo: list[int], hi: list[int]) -> list[tuple[int, int]]:
    """式に y を掛けて足した Σ c_q n_q = β と、全ての解で成り立つ範囲 [lo, hi] から、値が1つに決まる領域とその値。整数だけで計算する。

    c_q > 0 なら c_q (n_q - lo_q) ≦ β - low と c_q (hi_q - n_q) ≦ high - β が成り立つ（low, high は Σ c_q n_q の範囲での最小と最大）。
    右辺が |c_q| より小さければ n_q はその端に決まる。c_q < 0 なら2つの右辺が入れ替わる。
    """
    c = [0] * len(lo)
    beta = 0
    for i, yi in enumerate(y):
        if yi:
            beta += yi * values[i]
            for q in members[i]:
                c[q] += yi
    low = sum(cq * (lo[q] if cq > 0 else hi[q]) for q, cq in enumerate(c) if cq)
    high = sum(cq * (hi[q] if cq > 0 else lo[q]) for q, cq in enumerate(c) if cq)
    out = []
    for q, cq in enumerate(c):
        if cq == 0 or lo[q] == hi[q]:
            continue
        above, below = (beta - low, high - beta) if cq > 0 else (high - beta, beta - low)
        if above < abs(cq):
            out.append((q, lo[q]))
        elif below < abs(cq):
            out.append((q, hi[q]))
    return out


def _mark(solution: list[int], sizes: list[int], has_mine: list[bool], has_safe: list[bool]) -> int:
    """solution で成り立つ側に印を付け、新しく印を付けた側の数を返す。"""
    new = 0
    for r, n in enumerate(solution):
        if n > 0 and not has_mine[r]:
            has_mine[r] = True
            new += 1
        if n < sizes[r] and not has_safe[r]:
            has_safe[r] = True
            new += 1
    return new


# 命題 (r, kind, b) は、kind が _GE なら n_r >= b、_LE なら n_r <= b。
_GE, _LE = 0, 1
# trail の理由。0 以上は式の番号、_DECISION は探索で決めたこと、-(c + 2) は節 c。
_DECISION = -1
# 再始動までの矛盾の数は、この数に Luby 列を掛けたもの。
_RESTART_UNIT = 64
# 完全推論の1巡目で、1回の探索がこの数の矛盾を超えたら LP 緩和で調べる。4D 周期 ρ=0.06 seed 2 の重い状態で 20, 50, 200, 500 を比べ、
# 50 が最も速かった（docs/speedup-log.md）。_LP_PIVOTS は LP の1回の問い合わせのピボットの上限。
_CONFLICTS_BEFORE_LP = 50
_LP_PIVOTS = 5000


# _relax の戻り値で、LP でも側が決まらなかったことを表す。
_UNDECIDED = object()


class _GaveUp(Exception):
    """find が矛盾の上限に達して、解があるかを決めずにやめた。"""


class _Model:
    """領域ごとの地雷数 n_r の範囲 [lo[r], hi[r]] と、各式「含む領域の n_r の和 = value」の CDCL 探索。

    範囲を狭めるたびに、狭めた理由（式か節か探索の決定）を trail に積む。矛盾したら、trail をさかのぼって矛盾の原因になった命題を集め、
    「これらは同時には成り立たない」という節を学ぶ（1-UIP）。節は式から導かれるので、どの条件で探すときにも正しく、別の側を探すときにも使い回す。
    学んだ節は、原因の命題が決まった深さまで探索を一気に戻すのにも使う。同じ矛盾を、関係のない決定を変えながら何度も探し直さずに済む。
    """

    def __init__(self, sizes: list[int], members: list[list[int]], values: list[int]) -> None:
        n = len(sizes)
        self.sizes = sizes
        self.values = values
        # 大きい領域から並べ、式の余裕より小さい領域に来たら狭められる領域はもうないので打ち切る。
        self.members = [sorted(mem, key=lambda r: -sizes[r]) for mem in members]
        self.of_region: list[list[int]] = [[] for _ in sizes]
        for j, mem in enumerate(members):
            for r in mem:
                self.of_region[r].append(j)
        self.lo = [0] * n
        self.hi = sizes[:]
        self.smin = [0] * len(members)
        self.smax = [sum(sizes[r] for r in mem) for mem in members]
        # trail の各項目：変えた領域、変える前と後の範囲、理由、決定の深さ（レベル）。hist[r] は領域 r を変えた項目の位置。
        self.t_r: list[int] = []
        self.t_olo: list[int] = []
        self.t_ohi: list[int] = []
        self.t_nlo: list[int] = []
        self.t_nhi: list[int] = []
        self.t_why: list[int] = []
        self.t_lv: list[int] = []
        self.hist: list[list[int]] = [[] for _ in sizes]
        self.level = 0
        self.level_start = [0]
        self.queue = list(range(len(members)))
        self.queued = [True] * len(members)
        self.lo_up: list[int] = []
        self.hi_down: list[int] = []
        self.clauses: list[list[tuple[int, int, int]]] = []
        # 節は先頭の2つの命題を見張る。w_ge[r] は n_r >= b を見張る節（hi が下がると偽になりうる）、w_le[r] は n_r <= b を見張る節。
        # 一覧の要素は 2c + w で、節 c の w 番目（0 か 1）の命題を見張る。見張りを付け替えても命題を w 番目に入れ替えるので、w は変わらない。
        self.w_ge: list[list[int]] = [[] for _ in sizes]
        self.w_le: list[list[int]] = [[] for _ in sizes]
        # 次に決める領域は、矛盾の原因に多く出てきた領域（activity が大きい領域）から選ぶ。
        self.activity = [float(len(js)) for js in self.of_region]
        # unfixed_activity[r] は、範囲がまだ1点に決まっていない領域では activity[r]、決まった領域では -1。
        # _pick が max と index だけで選べるように、範囲や activity が変わるたびに合わせる。
        self.unfixed_activity = self.activity[:]
        self.bump = 1.0
        self.phase = [0] * n
        self.consistent = self._propagate() is None

    def find(self, side: tuple[int, bool] | None, guide: list[int], limit: int | None = None) -> list[int] | None:
        """side = (r, True) なら n_r > 0、(r, False) なら n_r < |r| を条件に、全ての式を満たす解を探す。なければ None。
        矛盾が limit 回を超えたら _GaveUp を出す。それまでに学んだ節は残る。

        各領域は、最後に決まった値（最初は guide[r]）以下かを先に試す。guide が前に見つけた解なら、変える必要のある領域だけが変わる。
        """
        if not self.consistent:
            return None
        self.phase = guide[:]
        assumption = None
        if side is not None:
            r, mine_side = side
            assumption = (r, _GE, 1) if mine_side else (r, _LE, self.sizes[r] - 1)
        try:
            return self._search(assumption, limit)
        finally:
            self._backjump(0)

    def fix(self, r: int, value: int) -> None:
        """全ての解で n_r = value と示せた領域を、レベル 0 で value に決めて伝播する。find の外（レベル 0）で呼ぶ。"""
        self._set(r, value, value, _DECISION)
        conflict = self._propagate()
        assert conflict is None, "全ての解で成り立つ値で矛盾した"

    def _search(self, assumption: tuple[int, int, int] | None, limit: int | None) -> list[int] | None:
        lo, hi = self.lo, self.hi
        conflicts = 0
        restarts = 1
        budget = _RESTART_UNIT * _luby(restarts)
        # 条件 assumption を置いたレベル。条件が最初から成り立つなら 0。
        assume_level = 0
        while True:
            conflict = self._propagate()
            if conflict is not None:
                if self.level == 0:
                    self.consistent = False
                    return None
                clause, back = self._analyze(conflict)
                # 条件を置いただけで矛盾するなら、条件を満たす解はない。
                hopeless = self.level <= assume_level
                self._backjump(back)
                if back < assume_level:
                    assume_level = 0
                self._learn(clause)
                if hopeless:
                    return None
                budget -= 1
                conflicts += 1
                if limit is not None and conflicts > limit:
                    raise _GaveUp
                continue
            if budget <= 0 and self.level > assume_level:
                restarts += 1
                budget = _RESTART_UNIT * _luby(restarts)
                self._backjump(assume_level)
                continue
            if assumption is not None and assume_level == 0 and not self._true(assumption):
                if self._false(assumption):
                    return None
                self._decide(assumption)
                assume_level = self.level
                continue
            r = self._pick()
            if r is None:
                return lo[:]
            g = min(max(self.phase[r], lo[r]), hi[r])
            self._decide((r, _LE, g) if g < hi[r] else (r, _GE, g))

    def _pick(self) -> int | None:
        """範囲がまだ1点に決まっていない領域のうち、activity が最大の領域。同じ値なら番号の小さい方。なければ None。"""
        unfixed_activity = self.unfixed_activity
        best = max(unfixed_activity, default=-1.0)
        return unfixed_activity.index(best) if best >= 0 else None

    def _decide(self, lit: tuple[int, int, int]) -> None:
        self.level += 1
        self.level_start.append(len(self.t_r))
        self._enforce(lit, _DECISION)

    def _true(self, lit: tuple[int, int, int]) -> bool:
        r, kind, b = lit
        return self.lo[r] >= b if kind == _GE else self.hi[r] <= b

    def _false(self, lit: tuple[int, int, int]) -> bool:
        r, kind, b = lit
        return self.hi[r] < b if kind == _GE else self.lo[r] > b

    def _enforce(self, lit: tuple[int, int, int], why: int) -> None:
        r, kind, b = lit
        if kind == _GE:
            self._set(r, b, self.hi[r], why)
        else:
            self._set(r, self.lo[r], b, why)

    def _set(self, r: int, nlo: int, nhi: int, why: int) -> None:
        lo, hi = self.lo[r], self.hi[r]
        self.hist[r].append(len(self.t_r))
        self.t_r.append(r)
        self.t_olo.append(lo)
        self.t_ohi.append(hi)
        self.t_nlo.append(nlo)
        self.t_nhi.append(nhi)
        self.t_why.append(why)
        self.t_lv.append(self.level)
        self.lo[r] = nlo
        self.hi[r] = nhi
        if nlo == nhi:
            self.phase[r] = nlo
            self.unfixed_activity[r] = -1.0
        # 範囲は片側だけ狭まることがほとんどなので、変わった側の和だけを直す。
        of_region = self.of_region[r]
        if nlo != lo:
            smin, dlo = self.smin, nlo - lo
            for j in of_region:
                smin[j] += dlo
            self.lo_up.append(r)
        if nhi != hi:
            smax, dhi = self.smax, hi - nhi
            for j in of_region:
                smax[j] -= dhi
            self.hi_down.append(r)
        queued, queue = self.queued, self.queue
        for j in of_region:
            if not queued[j]:
                queued[j] = True
                queue.append(j)

    def _backjump(self, level: int) -> None:
        if level >= self.level:
            return
        mark = self.level_start[level + 1]
        t_r, t_olo, t_ohi, hist = self.t_r, self.t_olo, self.t_ohi, self.hist
        lo, hi, smin, smax, of_region = self.lo, self.hi, self.smin, self.smax, self.of_region
        activity, unfixed_activity = self.activity, self.unfixed_activity
        for t in range(len(t_r) - 1, mark - 1, -1):
            r = t_r[t]
            hist[r].pop()
            low, high = t_olo[t], t_ohi[t]
            if lo[r] != low:
                dlo = lo[r] - low
                for j in of_region[r]:
                    smin[j] -= dlo
                lo[r] = low
            if hi[r] != high:
                dhi = high - hi[r]
                for j in of_region[r]:
                    smax[j] += dhi
                hi[r] = high
            unfixed_activity[r] = activity[r] if low < high else -1.0
        del t_r[mark:], t_olo[mark:], t_ohi[mark:], self.t_nlo[mark:], self.t_nhi[mark:], self.t_why[mark:], self.t_lv[mark:]
        del self.level_start[level + 1:]
        self.level = level

    def _propagate(self) -> list[tuple[int, int, int]] | None:
        """節と式から範囲を狭める。矛盾したら、同時には成り立たない真の命題の一覧を返す。

        式 j の範囲の和を smin[j], smax[j] とすると、領域 r の上限は lo[r] + (value - smin[j])、下限は hi[r] - (smax[j] - value) まで狭まる。
        """
        queue, queued, values, smin, smax = self.queue, self.queued, self.values, self.smin, self.smax
        lo, hi, sizes, members, lo_up, hi_down = self.lo, self.hi, self.sizes, self.members, self.lo_up, self.hi_down
        while True:
            if lo_up or hi_down:
                conflict = self._watch_clauses()
                if conflict is not None:
                    return self._abort(conflict)
            if not queue:
                return None
            j = queue.pop()
            queued[j] = False
            up = values[j] - smin[j]
            down = smax[j] - values[j]
            if up < 0:
                return self._abort([(q, _GE, lo[q]) for q in members[j] if lo[q] > 0])
            if down < 0:
                return self._abort([(q, _LE, hi[q]) for q in members[j] if hi[q] < sizes[q]])
            slack = up if up < down else down
            for r in members[j]:
                if sizes[r] <= slack:
                    break
                low, high = lo[r], hi[r]
                if high - low > slack:
                    # 幅が slack = min(up, down) より大きいので、少なくとも片側は必ず狭まる。
                    nlo, nhi = high - down, low + up
                    self._set(r, nlo if nlo > low else low, nhi if nhi < high else high, j)

    def _abort(self, conflict: list[tuple[int, int, int]]) -> list[tuple[int, int, int]]:
        for j in self.queue:
            self.queued[j] = False
        self.queue.clear()
        self.lo_up.clear()
        self.hi_down.clear()
        return conflict

    def _watch_clauses(self) -> list[tuple[int, int, int]] | None:
        """範囲が変わった領域の命題を見張る節を調べ、偽になった見張りを付け替える。命題が1つしか残らなければそれを真にする。

        節を調べる回数が多く、関数呼び出しの手間が目立つので、_true・_false を呼ばずに同じ判定をここに書く。
        """
        lo, hi, clauses, w_ge, w_le = self.lo, self.hi, self.clauses, self.w_ge, self.w_le
        lo_up, hi_down = self.lo_up, self.hi_down
        while lo_up or hi_down:
            if hi_down:
                r = hi_down.pop()
                kind, watch, bound = _GE, w_ge, hi[r]
            else:
                r = lo_up.pop()
                kind, watch, bound = _LE, w_le, lo[r]
            old = watch[r]
            keep: list[int] = []
            watch[r] = keep
            for i, e in enumerate(old):
                lits = clauses[e >> 1]
                w = e & 1
                # もう片方の見張りが真か、見張りの命題 (r, kind, b) が bound で偽でなければ、見張りはそのまま。
                # ほとんどの節は前者で終わるので先に調べる。bound は一覧を調べ始めたときの範囲の端で、途中で範囲が変わっても更新しない。
                other = lits[1 - w]
                q, k, b = other
                if (lo[q] >= b) if k == _GE else (hi[q] <= b):
                    keep.append(e)
                    continue
                b = lits[w][2]
                if (bound >= b) if kind == _GE else (bound <= b):
                    keep.append(e)
                    continue
                for j in range(2, len(lits)):
                    q, k, b = lits[j]
                    if (hi[q] >= b) if k == _GE else (lo[q] <= b):
                        lits[w], lits[j] = lits[j], lits[w]
                        (w_ge if k == _GE else w_le)[q].append(e)
                        break
                else:
                    keep.append(e)
                    q, k, b = other
                    if (hi[q] < b) if k == _GE else (lo[q] > b):
                        keep.extend(old[i + 1:])
                        return [_neg(lit) for lit in lits]
                    self._enforce(other, -((e >> 1) + 2))
        return None

    def _learn(self, clause: list[tuple[int, int, int]]) -> None:
        """clause[0] は戻った先のレベルで唯一偽でない命題、clause[1] は残りで最も深いレベルで偽になった命題。"""
        c = len(self.clauses)
        self.clauses.append(clause)
        if len(clause) >= 2:
            for w in (0, 1):
                r, kind, _ = clause[w]
                (self.w_ge if kind == _GE else self.w_le)[r].append(2 * c + w)
        self._enforce(clause[0], -(c + 2))

    def _pos(self, lit: tuple[int, int, int]) -> int | None:
        """真の命題 lit が初めて成り立った trail の位置。範囲の初期値で成り立つなら None。"""
        r, kind, b = lit
        if b <= 0 if kind == _GE else b >= self.sizes[r]:
            return None
        hist = self.hist[r]
        bounds = self.t_nlo if kind == _GE else self.t_nhi
        a, z = 0, len(hist) - 1
        while a < z:
            mid = (a + z) // 2
            v = bounds[hist[mid]]
            if v >= b if kind == _GE else v <= b:
                z = mid
            else:
                a = mid + 1
        return hist[a]

    def _explain(self, t: int, kind: int) -> list[tuple[int, int, int]]:
        """trail の位置 t の項目が kind 側の範囲を狭めた理由：同時に成り立つとその範囲が導かれる、t より前に成り立った命題の一覧。"""
        why, r = self.t_why[t], self.t_r[t]
        if why >= 0:
            hist, t_nlo, t_nhi, sizes = self.hist, self.t_nlo, self.t_nhi, self.sizes
            out = []
            for q in self.members[why]:
                if q == r:
                    continue
                # t より前で領域 q を最後に変えた項目 k。なければ q は範囲の初期値のままで、理由に入らない。
                h = hist[q]
                a = bisect_left(h, t)
                if a:
                    k = h[a - 1]
                    if kind == _GE:
                        if t_nhi[k] < sizes[q]:
                            out.append((q, _LE, t_nhi[k]))
                    elif t_nlo[k] > 0:
                        out.append((q, _GE, t_nlo[k]))
            return out
        return [_neg(lit) for lit in self.clauses[-(why + 2)] if not (lit[0] == r and lit[1] == kind)]

    def _analyze(self, conflict: list[tuple[int, int, int]]) -> tuple[list[tuple[int, int, int]], int]:
        """矛盾の原因を今のレベルで1つの命題（UIP）になるまでさかのぼり、学ぶ節と戻る先のレベルを返す。"""
        level, t_lv, activity, bump = self.level, self.t_lv, self.activity, self.bump
        lo, hi, unfixed_activity = self.lo, self.hi, self.unfixed_activity
        # marked[t] は、今のレベルで原因に含まれる trail の位置 t と、その範囲の向き。count はその数。
        marked: dict[int, set[int]] = {}
        count = 0
        # 前のレベルで成り立った原因の命題の b と、それが成り立ったレベル。同じ領域・同じ向きの命題は、連言と同じになる強い方だけを残す。
        earlier: dict[tuple[int, int], tuple[int, int]] = {}

        def add(lits: list[tuple[int, int, int]]) -> None:
            nonlocal count
            for lit in lits:
                t = self._pos(lit)
                if t is None:
                    continue
                lv = t_lv[t]
                if lv == 0:
                    continue
                r, kind, b = lit
                activity[r] += bump
                if lo[r] < hi[r]:
                    unfixed_activity[r] = activity[r]
                if lv == level:
                    sides = marked.setdefault(t, set())
                    if kind not in sides:
                        sides.add(kind)
                        count += 1
                else:
                    key = (r, kind)
                    old = earlier.get(key)
                    if old is None or (b > old[0] if kind == _GE else b < old[0]):
                        earlier[key] = (b, lv)

        add(conflict)
        t = len(self.t_r) - 1
        while True:
            while t not in marked:
                t -= 1
            sides = marked.pop(t)
            if count == 1:
                (kind,) = sides
                r = self.t_r[t]
                uip = _neg((r, kind, self.t_nlo[t] if kind == _GE else self.t_nhi[t]))
                break
            for kind in sides:
                count -= 1
                add(self._explain(t, kind))
            t -= 1
        # UIP は同じ領域・同じ向きの前のレベルの命題より強いので、そちらは節から外す。
        earlier.pop((uip[0], 1 - uip[1]), None)
        # 深いレベルで成り立った命題から並べる。戻る先は、その最も深いレベル。
        causes = sorted(earlier.items(), key=lambda item: -item[1][1])
        rest = [_neg((r, kind, b)) for (r, kind), (b, _) in causes]
        back = causes[0][1][1] if causes else 0
        self.bump = bump / 0.95
        if self.bump > 1e100:
            self.activity = [a * 1e-100 for a in activity]
            self.unfixed_activity = [a if l < h else -1.0 for a, l, h in zip(self.activity, lo, hi)]
            self.bump *= 1e-100
        return [uip] + rest, back


def _neg(lit: tuple[int, int, int]) -> tuple[int, int, int]:
    r, kind, b = lit
    return (r, _LE, b - 1) if kind == _GE else (r, _GE, b + 1)


def _luby(i: int) -> int:
    """Luby 列の i 番目（1, 1, 2, 1, 1, 2, 4, ...）。"""
    k = 1
    while (1 << k) - 1 < i:
        k += 1
    while (1 << k) - 1 != i:
        i -= (1 << (k - 1)) - 1
        k = 1
        while (1 << k) - 1 < i:
            k += 1
    return 1 << (k - 1)
