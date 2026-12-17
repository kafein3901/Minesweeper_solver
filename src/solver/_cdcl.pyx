# cython: language_level=3, boundscheck=False, wraparound=False, cdivision=True, initializedcheck=False
# distutils: language = c++
"""完全推論の CDCL 探索（inference.Model）。Python 版（commit 4502a1a の inference._Model）と同じ順番で探索し、同じ解を返す。"""

from libcpp.vector cimport vector
from libcpp.pair cimport pair
from libcpp.algorithm cimport sort

# 命題 (r, kind, b) は、kind が GE なら n_r >= b、LE なら n_r <= b。
cdef enum:
    GE = 0
    LE = 1
    # trail の理由。0 以上は式の番号、DECISION は探索で決めたこと、-(c + 2) は節 c。
    DECISION = -1
    # 再始動までの矛盾の数は、この数に Luby 列を掛けたもの。
    RESTART_UNIT = 64


cdef struct Lit:
    int r
    int kind
    int b


cdef inline Lit lit(int r, int kind, int b) noexcept nogil:
    cdef Lit out
    out.r = r
    out.kind = kind
    out.b = b
    return out


cdef inline Lit neg(Lit a) noexcept nogil:
    if a.kind == GE:
        return lit(a.r, LE, a.b - 1)
    return lit(a.r, GE, a.b + 1)


cdef long luby(long i) noexcept nogil:
    """Luby 列の i 番目（1, 1, 2, 1, 1, 2, 4, ...）。"""
    cdef long k = 1
    while (1 << k) - 1 < i:
        k += 1
    while (1 << k) - 1 != i:
        i -= (1 << (k - 1)) - 1
        k = 1
        while (1 << k) - 1 < i:
            k += 1
    return 1 << (k - 1)


cdef class Model:
    """領域ごとの地雷数 n_r の範囲 [lo[r], hi[r]] と、各式「含む領域の n_r の和 = value」の CDCL 探索。

    範囲を狭めるたびに、狭めた理由（式か節か探索の決定）を trail に積む。矛盾したら、trail をさかのぼって矛盾の原因になった命題を集め、
    「これらは同時には成り立たない」という節を学ぶ（1-UIP）。節は式から導かれるので、どの条件で探すときにも正しく、別の側を探すときにも使い回す。
    学んだ節は、原因の命題が決まった深さまで探索を一気に戻すのにも使う。同じ矛盾を、関係のない決定を変えながら何度も探し直さずに済む。
    """

    cdef int n
    cdef vector[int] sizes, values, lo, hi, smin, smax, phase
    # members[j] は式 j が含む領域を大きい順に並べたもの。式の余裕より小さい領域に来たら狭められる領域はもうないので打ち切る。
    cdef vector[vector[int]] members, of_region
    # trail の各項目：変えた領域、変える前と後の範囲、理由、決定の深さ（レベル）。hist[r] は領域 r を変えた項目の位置。
    cdef vector[int] t_r, t_olo, t_ohi, t_nlo, t_nhi, t_why, t_lv
    cdef vector[vector[int]] hist
    cdef int level
    cdef vector[int] level_start, queue, lo_up, hi_down
    cdef vector[char] queued
    cdef vector[vector[Lit]] clauses
    # 節は先頭の2つの命題を見張る。w_ge[r] は n_r >= b を見張る節（hi が下がると偽になりうる）、w_le[r] は n_r <= b を見張る節。
    # 一覧の要素は 2c + w で、節 c の w 番目（0 か 1）の命題を見張る。見張りを付け替えても命題を w 番目に入れ替えるので、w は変わらない。
    cdef vector[vector[int]] w_ge, w_le
    # 次に決める領域は、矛盾の原因に多く出てきた領域（activity が大きい領域）から選ぶ。
    cdef vector[double] activity
    cdef double bump
    cdef bint consistent
    # propagate が見つけた矛盾：同時には成り立たない真の命題の一覧。
    cdef vector[Lit] conflict
    # analyze の作業領域。marked[t] は trail の位置 t の原因の向き（ビット 1 << kind）。
    # earlier_b[2r + kind] は前のレベルで成り立った原因の命題の境界、earlier_lv はそれが成り立ったレベル。
    # earlier_keys はその (2r + kind) を入れた順に並べたもの。
    cdef vector[unsigned char] marked
    cdef vector[int] earlier_b, earlier_lv, earlier_keys
    cdef vector[char] has_earlier
    cdef vector[Lit] scratch

    def __init__(self, list sizes, list members, list values):
        cdef int n = len(sizes)
        cdef int m = len(members)
        cdef int j, r
        self.n = n
        self.sizes = sizes
        self.values = values
        self.members.resize(m)
        self.of_region.resize(n)
        for j in range(m):
            self.members[j] = sorted(members[j], key=lambda q: -sizes[q])
            for r in members[j]:
                self.of_region[r].push_back(j)
        self.lo.assign(n, 0)
        self.hi = sizes
        self.smin.assign(m, 0)
        self.smax = [sum(sizes[q] for q in mem) for mem in members]
        self.hist.resize(n)
        self.level = 0
        self.level_start.push_back(0)
        for j in range(m):
            self.queue.push_back(j)
        self.queued.assign(m, 1)
        self.w_ge.resize(n)
        self.w_le.resize(n)
        self.activity.resize(n)
        for r in range(n):
            self.activity[r] = <double>self.of_region[r].size()
        self.bump = 1.0
        self.phase.assign(n, 0)
        self.earlier_b.assign(2 * n, 0)
        self.earlier_lv.assign(2 * n, 0)
        self.has_earlier.assign(2 * n, 0)
        self.consistent = not self.propagate()

    def find(self, side, list guide):
        """side = (r, True) なら n_r > 0、(r, False) なら n_r < |r| を条件に、全ての式を満たす解を探す。なければ None。

        各領域は、最後に決まった値（最初は guide[r]）以下かを先に試す。guide が前に見つけた解なら、変える必要のある領域だけが変わる。
        """
        cdef bint has_assumption = side is not None
        cdef Lit assumption = lit(0, GE, 0)
        cdef int r
        if not self.consistent:
            return None
        self.phase = guide
        if has_assumption:
            r = side[0]
            assumption = lit(r, GE, 1) if side[1] else lit(r, LE, self.sizes[r] - 1)
        cdef bint found = self.search(has_assumption, assumption)
        solution = list(self.lo) if found else None
        self.backjump(0)
        return solution

    cdef bint search(self, bint has_assumption, Lit assumption):
        cdef long restarts = 1
        cdef long budget = RESTART_UNIT * luby(restarts)
        # 条件 assumption を置いたレベル。条件が最初から成り立つなら 0。
        cdef int assume_level = 0
        cdef int back, r, g
        cdef bint hopeless
        cdef vector[Lit] clause
        while True:
            if self.propagate():
                if self.level == 0:
                    self.consistent = False
                    return False
                back = self.analyze(clause)
                # 条件を置いただけで矛盾するなら、条件を満たす解はない。
                hopeless = self.level <= assume_level
                self.backjump(back)
                if back < assume_level:
                    assume_level = 0
                self.learn(clause)
                if hopeless:
                    return False
                budget -= 1
                continue
            if budget <= 0 and self.level > assume_level:
                restarts += 1
                budget = RESTART_UNIT * luby(restarts)
                self.backjump(assume_level)
                continue
            if has_assumption and assume_level == 0 and not self.is_true(assumption):
                if self.is_false(assumption):
                    return False
                self.decide(assumption)
                assume_level = self.level
                continue
            r = self.pick()
            if r < 0:
                return True
            g = min(max(self.phase[r], self.lo[r]), self.hi[r])
            self.decide(lit(r, LE, g) if g < self.hi[r] else lit(r, GE, g))

    cdef int pick(self) noexcept:
        cdef int best = -1
        cdef double score = -1.0
        cdef int r
        for r in range(self.n):
            if self.lo[r] < self.hi[r] and self.activity[r] > score:
                best = r
                score = self.activity[r]
        return best

    cdef void decide(self, Lit a) noexcept:
        self.level += 1
        self.level_start.push_back(<int>self.t_r.size())
        self.enforce(a, DECISION)

    cdef inline bint is_true(self, Lit a) noexcept:
        return self.lo[a.r] >= a.b if a.kind == GE else self.hi[a.r] <= a.b

    cdef inline bint is_false(self, Lit a) noexcept:
        return self.hi[a.r] < a.b if a.kind == GE else self.lo[a.r] > a.b

    cdef void enforce(self, Lit a, int why) noexcept:
        if a.kind == GE:
            self.set_range(a.r, a.b, self.hi[a.r], why)
        else:
            self.set_range(a.r, self.lo[a.r], a.b, why)

    cdef void set_range(self, int r, int nlo, int nhi, int why) noexcept:
        cdef int low = self.lo[r]
        cdef int high = self.hi[r]
        cdef int dlo, dhi, j
        cdef size_t k
        cdef vector[int]* js = &self.of_region[r]
        self.hist[r].push_back(<int>self.t_r.size())
        self.t_r.push_back(r)
        self.t_olo.push_back(low)
        self.t_ohi.push_back(high)
        self.t_nlo.push_back(nlo)
        self.t_nhi.push_back(nhi)
        self.t_why.push_back(why)
        self.t_lv.push_back(self.level)
        self.lo[r] = nlo
        self.hi[r] = nhi
        if nlo == nhi:
            self.phase[r] = nlo
        # 範囲は片側だけ狭まることがほとんどなので、変わった側の和だけを直す。
        dlo = nlo - low
        dhi = high - nhi
        if dlo:
            for k in range(js.size()):
                self.smin[js[0][k]] += dlo
            self.lo_up.push_back(r)
        if dhi:
            for k in range(js.size()):
                self.smax[js[0][k]] -= dhi
            self.hi_down.push_back(r)
        for k in range(js.size()):
            j = js[0][k]
            if not self.queued[j]:
                self.queued[j] = 1
                self.queue.push_back(j)

    cdef void backjump(self, int level) noexcept:
        cdef size_t mark
        cdef int r, dlo, dhi
        cdef size_t k, t
        cdef vector[int]* js
        if level >= self.level:
            return
        mark = self.level_start[level + 1]
        t = self.t_r.size()
        while t > mark:
            t -= 1
            r = self.t_r[t]
            self.hist[r].pop_back()
            dlo = self.lo[r] - self.t_olo[t]
            dhi = self.t_ohi[t] - self.hi[r]
            js = &self.of_region[r]
            if dlo:
                for k in range(js.size()):
                    self.smin[js[0][k]] -= dlo
            if dhi:
                for k in range(js.size()):
                    self.smax[js[0][k]] += dhi
            self.lo[r] = self.t_olo[t]
            self.hi[r] = self.t_ohi[t]
        self.t_r.resize(mark)
        self.t_olo.resize(mark)
        self.t_ohi.resize(mark)
        self.t_nlo.resize(mark)
        self.t_nhi.resize(mark)
        self.t_why.resize(mark)
        self.t_lv.resize(mark)
        self.level_start.resize(level + 1)
        self.level = level

    cdef bint propagate(self) noexcept:
        """節と式から範囲を狭める。矛盾したら self.conflict に原因を入れて True を返す。

        式 j の範囲の和を smin[j], smax[j] とすると、領域 r の上限は lo[r] + (value - smin[j])、下限は hi[r] - (smax[j] - value) まで狭まる。
        """
        cdef int j, r, q, up, down, slack, low, high, nlo, nhi
        cdef size_t k
        cdef vector[int]* mem
        while True:
            if self.watch_clauses():
                self.abort()
                return True
            if self.queue.empty():
                return False
            j = self.queue.back()
            self.queue.pop_back()
            self.queued[j] = 0
            up = self.values[j] - self.smin[j]
            down = self.smax[j] - self.values[j]
            mem = &self.members[j]
            if up < 0:
                self.conflict.clear()
                for k in range(mem.size()):
                    q = mem[0][k]
                    if self.lo[q] > 0:
                        self.conflict.push_back(lit(q, GE, self.lo[q]))
                self.abort()
                return True
            if down < 0:
                self.conflict.clear()
                for k in range(mem.size()):
                    q = mem[0][k]
                    if self.hi[q] < self.sizes[q]:
                        self.conflict.push_back(lit(q, LE, self.hi[q]))
                self.abort()
                return True
            slack = up if up < down else down
            for k in range(mem.size()):
                r = mem[0][k]
                if self.sizes[r] <= slack:
                    break
                low = self.lo[r]
                high = self.hi[r]
                if high - low > slack:
                    nlo = max(low, high - down)
                    nhi = min(high, low + up)
                    if nlo != low or nhi != high:
                        self.set_range(r, nlo, nhi, j)

    cdef void abort(self) noexcept:
        cdef size_t k
        for k in range(self.queue.size()):
            self.queued[self.queue[k]] = 0
        self.queue.clear()
        self.lo_up.clear()
        self.hi_down.clear()

    cdef bint watch_clauses(self) noexcept:
        """範囲が変わった領域の命題を見張る節を調べ、偽になった見張りを付け替える。命題が1つしか残らなければそれを真にする。

        矛盾したら self.conflict に原因を入れて True を返す。
        """
        cdef int r, kind, bound, c, w, e
        cdef size_t i, k, nk
        cdef vector[int] old
        cdef vector[vector[int]]* wl
        cdef vector[Lit]* lits
        cdef Lit a, other, tmp
        cdef bint kept
        while not self.lo_up.empty() or not self.hi_down.empty():
            if not self.hi_down.empty():
                r = self.hi_down.back()
                self.hi_down.pop_back()
                kind = GE
                wl = &self.w_ge
                bound = self.hi[r]
            else:
                r = self.lo_up.back()
                self.lo_up.pop_back()
                kind = LE
                wl = &self.w_le
                bound = self.lo[r]
            # 見張りの一覧を空にしてから、残す節をそこへ積み直す（付け替えで同じ一覧に積まれる節もそのまま並ぶ）。
            old.clear()
            old.swap(wl[0][r])
            for i in range(old.size()):
                e = old[i]
                c = e >> 1
                w = e & 1
                lits = &self.clauses[c]
                # もう片方の見張りが真か、見張りの命題が bound で偽でなければ、見張りはそのまま。ほとんどの節は前者で終わるので先に調べる。
                other = lits[0][1 - w]
                if self.is_true(other):
                    wl[0][r].push_back(e)
                    continue
                a = lits[0][w]
                if (bound >= a.b) if kind == GE else (bound <= a.b):
                    wl[0][r].push_back(e)
                    continue
                kept = True
                nk = lits.size()
                for k in range(2, nk):
                    if not self.is_false(lits[0][k]):
                        tmp = lits[0][w]
                        lits[0][w] = lits[0][k]
                        lits[0][k] = tmp
                        self.watch(e, lits[0][w])
                        kept = False
                        break
                if kept:
                    wl[0][r].push_back(e)
                    if self.is_false(other):
                        for k in range(i + 1, old.size()):
                            wl[0][r].push_back(old[k])
                        self.conflict.clear()
                        for k in range(nk):
                            self.conflict.push_back(neg(lits[0][k]))
                        return True
                    self.enforce(other, -(c + 2))
        return False

    cdef inline void watch(self, int e, Lit a) noexcept:
        if a.kind == GE:
            self.w_ge[a.r].push_back(e)
        else:
            self.w_le[a.r].push_back(e)

    cdef void learn(self, vector[Lit]& clause) noexcept:
        """clause[0] は戻った先のレベルで唯一偽でない命題、clause[1] は残りで最も深いレベルで偽になった命題。"""
        cdef int c = <int>self.clauses.size()
        self.clauses.push_back(clause)
        if clause.size() >= 2:
            self.watch(2 * c, clause[0])
            self.watch(2 * c + 1, clause[1])
        self.enforce(clause[0], -(c + 2))

    cdef int pos(self, Lit a) noexcept:
        """真の命題 a が初めて成り立った trail の位置。範囲の初期値で成り立つなら -1。"""
        cdef vector[int]* hist = &self.hist[a.r]
        cdef vector[int]* bounds = &self.t_nlo if a.kind == GE else &self.t_nhi
        cdef int lo_i = 0
        cdef int hi_i = <int>hist.size() - 1
        cdef int mid, v
        if (a.b <= 0) if a.kind == GE else (a.b >= self.sizes[a.r]):
            return -1
        while lo_i < hi_i:
            mid = (lo_i + hi_i) // 2
            v = bounds[0][hist[0][mid]]
            if (v >= a.b) if a.kind == GE else (v <= a.b):
                hi_i = mid
            else:
                lo_i = mid + 1
        return hist[0][lo_i]

    cdef void explain(self, int t, int kind, vector[Lit]& out) noexcept:
        """trail の位置 t の項目が kind 側の範囲を狭めた理由：同時に成り立つとその範囲が導かれる、t より前に成り立った命題の一覧。"""
        cdef int why = self.t_why[t]
        cdef int r = self.t_r[t]
        cdef int q, qlo, qhi, a_i, z_i, mid, h
        cdef size_t k
        cdef vector[int]* mem
        cdef vector[int]* hist
        cdef vector[Lit]* lits
        out.clear()
        if why >= 0:
            mem = &self.members[why]
            for k in range(mem.size()):
                q = mem[0][k]
                if q == r:
                    continue
                # 位置 t の項目を積む直前の、領域 q の範囲。
                hist = &self.hist[q]
                a_i = 0
                z_i = <int>hist.size()
                while a_i < z_i:
                    mid = (a_i + z_i) // 2
                    if hist[0][mid] < t:
                        a_i = mid + 1
                    else:
                        z_i = mid
                if a_i == 0:
                    qlo = 0
                    qhi = self.sizes[q]
                else:
                    h = hist[0][a_i - 1]
                    qlo = self.t_nlo[h]
                    qhi = self.t_nhi[h]
                if kind == GE:
                    if qhi < self.sizes[q]:
                        out.push_back(lit(q, LE, qhi))
                elif qlo > 0:
                    out.push_back(lit(q, GE, qlo))
            return
        lits = &self.clauses[-(why + 2)]
        for k in range(lits.size()):
            if not (lits[0][k].r == r and lits[0][k].kind == kind):
                out.push_back(neg(lits[0][k]))

    cdef int add_causes(self, vector[Lit]& lits) noexcept:
        """analyze の中で、原因の命題 lits を加える。今のレベルで新しく印を付けた数を返す。"""
        cdef int added = 0
        cdef size_t k
        cdef int t, key
        cdef Lit a
        for k in range(lits.size()):
            a = lits[k]
            t = self.pos(a)
            if t < 0 or self.t_lv[t] == 0:
                continue
            self.activity[a.r] += self.bump
            if self.t_lv[t] == self.level:
                if not (self.marked[t] & (1 << a.kind)):
                    self.marked[t] |= 1 << a.kind
                    added += 1
            else:
                # 同じ領域・同じ向きの命題は、連言と同じになる強い方だけを残す。
                key = 2 * a.r + a.kind
                if not self.has_earlier[key]:
                    self.has_earlier[key] = 1
                    self.earlier_keys.push_back(key)
                    self.earlier_b[key] = a.b
                    self.earlier_lv[key] = self.t_lv[t]
                elif (a.b > self.earlier_b[key]) if a.kind == GE else (a.b < self.earlier_b[key]):
                    self.earlier_b[key] = a.b
                    self.earlier_lv[key] = self.t_lv[t]
        return added

    cdef int analyze(self, vector[Lit]& clause) noexcept:
        """矛盾の原因を今のレベルで1つの命題（UIP）になるまでさかのぼり、学ぶ節を clause に入れて、戻る先のレベルを返す。"""
        cdef int count, t, kind, r, key, back, uip_key
        cdef unsigned char sides
        cdef size_t k
        cdef Lit uip
        cdef vector[pair[int, int]] order
        if self.marked.size() < self.t_r.size():
            self.marked.resize(self.t_r.size(), 0)
        self.earlier_keys.clear()
        count = self.add_causes(self.conflict)
        t = <int>self.t_r.size() - 1
        while True:
            while not self.marked[t]:
                t -= 1
            sides = self.marked[t]
            self.marked[t] = 0
            if count == 1:
                kind = GE if sides & (1 << GE) else LE
                r = self.t_r[t]
                uip = neg(lit(r, kind, self.t_nlo[t] if kind == GE else self.t_nhi[t]))
                break
            for kind in range(2):
                if sides & (1 << kind):
                    count -= 1
                    self.explain(t, kind, self.scratch)
                    count += self.add_causes(self.scratch)
            t -= 1
        # UIP は同じ領域・同じ向きの前のレベルの命題より強いので、そちらは節から外す。
        uip_key = 2 * uip.r + (1 - uip.kind)
        # 節の残りは、偽になったレベルが深い順（同じレベルなら加えた順）に並べる。
        for k in range(self.earlier_keys.size()):
            key = self.earlier_keys[k]
            self.has_earlier[key] = 0
            if key == uip_key:
                continue
            order.push_back(pair[int, int](-self.earlier_lv[key], <int>k))
        sort(order.begin(), order.end())
        clause.clear()
        clause.push_back(uip)
        for k in range(order.size()):
            key = self.earlier_keys[order[k].second]
            clause.push_back(neg(lit(key >> 1, key & 1, self.earlier_b[key])))
        back = -order[0].first if not order.empty() else 0
        self.bump = self.bump / 0.95
        if self.bump > 1e100:
            for r in range(self.n):
                self.activity[r] = self.activity[r] * 1e-100
            self.bump *= 1e-100
        return back
