"""領域モデルの CDCL 試作。命題は (r, kind, b)：kind 0 は n_r >= b、kind 1 は n_r <= b。"""

GE, LE = 0, 1
DECISION = -1


class Cdcl:
    def __init__(self, sizes, members, values):
        self.sizes = sizes
        self.values = values
        n, m = len(sizes), len(members)
        self.members = [sorted(mem, key=lambda r: -sizes[r]) for mem in members]
        self.of_region = [[] for _ in range(n)]
        for j, mem in enumerate(members):
            for r in mem:
                self.of_region[r].append(j)
        self.lo = [0] * n
        self.hi = sizes[:]
        self.smin = [0] * m
        self.smax = [sum(sizes[r] for r in mem) for mem in members]
        # trail：変えた領域、変える前と後の範囲、理由（式 j、DECISION、節 c は -(c+2)）、決定レベル
        self.t_r, self.t_olo, self.t_ohi, self.t_nlo, self.t_nhi, self.t_why, self.t_lv = [], [], [], [], [], [], []
        self.hist = [[] for _ in range(n)]
        self.level = 0
        self.level_start = [0]
        self.queue = list(range(m))
        self.queued = [True] * m
        self.lo_up: list[int] = []
        self.hi_down: list[int] = []
        self.clauses: list[list[tuple[int, int, int]]] = []
        self.w_ge = [[] for _ in range(n)]  # n_r >= b を見張る節（hi が下がったら調べる）
        self.w_le = [[] for _ in range(n)]  # n_r <= b を見張る節（lo が上がったら調べる）
        self.activity = [float(len(js)) for js in self.of_region]
        self.bump = 1.0
        self.phase = [0] * n
        self.conflicts = 0
        self.live = 0
        self.max_live = 10**9
        self.consistent = self._propagate() is None

    # --- 命題の真偽
    def _true(self, lit):
        r, kind, b = lit
        return self.lo[r] >= b if kind == GE else self.hi[r] <= b

    def _false(self, lit):
        r, kind, b = lit
        return self.hi[r] < b if kind == GE else self.lo[r] > b

    # --- 範囲の変更と巻き戻し
    def _set(self, r, nlo, nhi, why):
        lo, hi = self.lo[r], self.hi[r]
        t = len(self.t_r)
        self.t_r.append(r); self.t_olo.append(lo); self.t_ohi.append(hi)
        self.t_nlo.append(nlo); self.t_nhi.append(nhi); self.t_why.append(why); self.t_lv.append(self.level)
        self.hist[r].append(t)
        self.lo[r] = nlo
        self.hi[r] = nhi
        if nlo == nhi:
            self.phase[r] = nlo
        dlo, dhi, fixed = nlo - lo, hi - nhi, nlo == nhi
        smin, smax, queued, queue = self.smin, self.smax, self.queued, self.queue
        for j in self.of_region[r]:
            smin[j] += dlo
            smax[j] -= dhi
            if not queued[j]:
                queued[j] = True
                queue.append(j)
        if dlo:
            self.lo_up.append(r)
        if dhi:
            self.hi_down.append(r)

    def _undo(self, mark):
        t_r, lo, hi, smin, smax, of_region = self.t_r, self.lo, self.hi, self.smin, self.smax, self.of_region
        while len(t_r) > mark:
            t = len(t_r) - 1
            r = t_r.pop()
            low, high = self.t_olo.pop(), self.t_ohi.pop()
            self.t_nlo.pop(); self.t_nhi.pop(); self.t_why.pop(); self.t_lv.pop()
            self.hist[r].pop()
            dlo, dhi = lo[r] - low, high - hi[r]
            for j in of_region[r]:
                smin[j] -= dlo
                smax[j] += dhi
            lo[r] = low
            hi[r] = high

    def _backjump(self, level):
        if level >= self.level:
            return
        self._undo(self.level_start[level + 1])
        del self.level_start[level + 1:]
        self.level = level

    # --- 伝播。矛盾があれば、同時には成り立たない真の命題の一覧を返す。
    def _propagate(self):
        queue, queued, values, smin, smax = self.queue, self.queued, self.values, self.smin, self.smax
        lo, hi, sizes, members = self.lo, self.hi, self.sizes, self.members
        while True:
            confl = self._clause_triggers()
            if confl is not None:
                return self._abort(confl)
            if not queue:
                return None
            j = queue.pop()
            queued[j] = False
            up = values[j] - smin[j]
            down = smax[j] - values[j]
            if up < 0:
                return self._abort([(q, GE, lo[q]) for q in members[j] if lo[q] > 0])
            if down < 0:
                return self._abort([(q, LE, hi[q]) for q in members[j] if hi[q] < sizes[q]])
            slack = up if up < down else down
            for r in members[j]:
                if sizes[r] <= slack:
                    break
                low, high = lo[r], hi[r]
                if high - low > slack:
                    nlo, nhi = max(low, high - down), min(high, low + up)
                    if nlo != low or nhi != high:
                        self._set(r, nlo, nhi, j)

    def _abort(self, confl):
        for j in self.queue:
            self.queued[j] = False
        self.queue.clear()
        self.lo_up.clear()
        self.hi_down.clear()
        return confl

    def _clause_triggers(self):
        lo, hi, clauses, true, false = self.lo, self.hi, self.clauses, self._true, self._false
        while self.lo_up or self.hi_down:
            if self.hi_down:
                r = self.hi_down.pop()
                kind, watch, bound = GE, self.w_ge, hi[r]
            else:
                r = self.lo_up.pop()
                kind, watch, bound = LE, self.w_le, lo[r]
            old = watch[r]
            keep = []
            watch[r] = keep
            for i, c in enumerate(old):
                lits = clauses[c]
                if lits is None:
                    continue
                w = 0 if lits[0][0] == r and lits[0][1] == kind else 1
                lit = lits[w]
                if lit[0] != r or lit[1] != kind:
                    continue
                if (bound >= lit[2]) if kind == GE else (bound <= lit[2]):
                    keep.append(c)
                    continue
                other = lits[1 - w]
                if true(other):
                    keep.append(c)
                    continue
                for k in range(2, len(lits)):
                    if not false(lits[k]):
                        lits[w], lits[k] = lits[k], lits[w]
                        self._watch(c, lits[w])
                        break
                else:
                    keep.append(c)
                    if false(other):
                        keep.extend(old[i + 1:])
                        return [_neg(l) for l in lits]
                    self._enforce(other, -(c + 2))
        return None

    def _reduce(self):
        """長い学習節の半分を捨てる。今の trail の理由になっている節は残す。"""
        locked = {-(w + 2) for w in self.t_why if w < -1}
        live = [c for c, l in enumerate(self.clauses) if l is not None and len(l) > 2 and c not in locked]
        live.sort(key=lambda c: len(self.clauses[c]))
        for c in live[len(live) // 2:]:
            self.clauses[c] = None
        self.live = len(live) - len(live[len(live) // 2:])

    def _watch(self, c, lit):
        (self.w_ge if lit[1] == GE else self.w_le)[lit[0]].append(c)

    def _enforce(self, lit, why):
        r, kind, b = lit
        if kind == GE:
            self._set(r, b, self.hi[r], why)
        else:
            self._set(r, self.lo[r], b, why)

    # --- 矛盾の分析（1-UIP）
    def _pos(self, lit):
        """lit が初めて成り立った trail の位置。最初から成り立つなら None。"""
        r, kind, b = lit
        hist = self.hist[r]
        vals = self.t_nlo if kind == GE else self.t_nhi
        if (kind == GE and b <= 0) or (kind == LE and b >= self.sizes[r]):
            return None
        a, z = 0, len(hist) - 1
        while a < z:
            mid = (a + z) // 2
            v = vals[hist[mid]]
            if (v >= b) if kind == GE else (v <= b):
                z = mid
            else:
                a = mid + 1
        return hist[a]

    def _before(self, q, t):
        """trail の位置 t の直前の q の範囲。"""
        hist = self.hist[q]
        a, z = 0, len(hist)
        while a < z:
            mid = (a + z) // 2
            if hist[mid] < t:
                a = mid + 1
            else:
                z = mid
        if a == 0:
            return 0, self.sizes[q]
        k = hist[a - 1]
        return self.t_nlo[k], self.t_nhi[k]

    def _explain(self, t, kind):
        """trail の位置 t で成り立った命題（kind 側の範囲）の理由：同時に成り立つと t の範囲が導かれる命題の一覧。"""
        why = self.t_why[t]
        r = self.t_r[t]
        if why >= 0:
            out = []
            for q in self.members[why]:
                if q == r:
                    continue
                qlo, qhi = self._before(q, t)
                if kind == GE:
                    if qhi < self.sizes[q]:
                        out.append((q, LE, qhi))
                elif qlo > 0:
                    out.append((q, GE, qlo))
            return out
        lits = self.clauses[-(why + 2)]
        return [_neg(l) for l in lits if not (l[0] == r and l[1] == kind)]

    def _analyze(self, confl):
        level, t_lv = self.level, self.t_lv
        marked: dict[int, set[int]] = {}
        count = 0
        learned: dict[tuple[int, int], int] = {}
        activity = self.activity

        def add(lits):
            nonlocal count
            for lit in lits:
                t = self._pos(lit)
                if t is None or t_lv[t] == 0:
                    continue
                r, kind, b = lit
                activity[r] += self.bump
                if t_lv[t] == level:
                    sides = marked.setdefault(t, set())
                    if kind not in sides:
                        sides.add(kind)
                        count += 1
                else:
                    # 学習する節は ¬lit。同じ領域・同じ向きの命題は、連言と同じになる強い方だけを残す。
                    key = (r, kind)
                    if key not in learned or (b > learned[key] if kind == GE else b < learned[key]):
                        learned[key] = b

        add(confl)
        t = len(self.t_r) - 1
        while True:
            while t not in marked:
                t -= 1
            sides = marked.pop(t)
            if count == 1:
                (kind,) = sides
                r = self.t_r[t]
                b = self.t_nlo[t] if kind == GE else self.t_nhi[t]
                uip = _neg((r, kind, b))
                break
            for kind in sides:
                count -= 1
                add(self._explain(t, kind))
            t -= 1
        learned.pop((uip[0], 1 - uip[1]), None)
        others = [_neg((r, kind, b)) for (r, kind), b in learned.items()]
        others.sort(key=lambda l: -t_lv[self._pos(_neg(l))])
        back = t_lv[self._pos(_neg(others[0]))] if others else 0
        self.bump /= 0.95
        if self.bump > 1e100:
            self.activity = [a * 1e-100 for a in self.activity]
            self.bump *= 1e-100
        return [uip] + others, back

    def _learn(self, lits):
        c = len(self.clauses)
        self.clauses.append(lits)
        if len(lits) >= 2:
            self._watch(c, lits[0])
            self._watch(c, lits[1])
        self._enforce(lits[0], -(c + 2))

    # --- 探索
    def find(self, side, guide):
        if not self.consistent:
            return None
        self.phase = guide[:]
        assumption = None
        if side is not None:
            r, mine_side = side
            assumption = (r, GE, 1) if mine_side else (r, LE, self.sizes[r] - 1)
        result = self._search(assumption)
        self._backjump(0)
        return result

    def _search(self, assumption):
        lo, hi = self.lo, self.hi
        restart_i, budget = 1, 64 * _luby(1)
        assume_level = 0
        while True:
            confl = self._propagate()
            if confl is not None:
                self.conflicts += 1
                if self.level == 0:
                    self.consistent = False
                    return None
                lits, back = self._analyze(confl)
                failed_here = self.level <= assume_level
                self._backjump(back)
                if back < assume_level:
                    assume_level = 0
                self._learn(lits)
                self.live += 1
                if self.live > self.max_live:
                    self._reduce()
                    self.max_live = int(self.max_live * 1.1)
                if failed_here:
                    return None
                budget -= 1
                continue
            if budget <= 0 and self.level > assume_level:
                restart_i += 1
                budget = 64 * _luby(restart_i)
                self._backjump(assume_level)
                continue
            if assumption is not None and assume_level == 0:
                if self._false(assumption):
                    return None
                if not self._true(assumption):
                    self._decide(assumption)
                    assume_level = self.level
                    continue
            r = self._pick()
            if r is None:
                return lo[:]
            g = min(max(self.phase[r], lo[r]), hi[r])
            self._decide((r, LE, g) if g < hi[r] else (r, GE, g))

    def _decide(self, lit):
        self.level += 1
        self.level_start.append(len(self.t_r))
        self._enforce(lit, DECISION)

    def _pick(self):
        lo, hi, act = self.lo, self.hi, self.activity
        best, score = None, -1.0
        for r in range(len(lo)):
            if lo[r] < hi[r] and act[r] > score:
                best, score = r, act[r]
        return best


def _neg(lit):
    r, kind, b = lit
    return (r, LE, b - 1) if kind == GE else (r, GE, b + 1)


def _luby(i):
    k = 1
    while (1 << k) - 1 < i:
        k += 1
    while (1 << k) - 1 != i:
        i -= (1 << (k - 1)) - 1
        k = 1
        while (1 << k) - 1 < i:
            k += 1
    return 1 << (k - 1)
