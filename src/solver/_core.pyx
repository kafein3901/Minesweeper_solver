# cython: language_level=3, boundscheck=False, wraparound=False, cdivision=True, initializedcheck=False
# distutils: language = c++
"""コアサイズの探索（core.CoreSearch と core.hitting_set）。Python 版（PR #10 の core.py）と同じ手順で探す。

ビット集合は uint64 の配列で持つ。制約の集合（訂正集合、ヒッティングセット）は制約の数のビット、columns[e] は訂正集合の数のビット。
"""

import math

from libc.stdint cimport uint64_t
from libcpp.vector cimport vector
from libcpp.pair cimport pair
from libcpp.algorithm cimport sort

cdef extern from *:
    """
    #if defined(_MSC_VER)
    #include <intrin.h>
    static inline int popcount64(unsigned long long x) { return (int)__popcnt64(x); }
    static inline int ctz64(unsigned long long x) { unsigned long i; _BitScanForward64(&i, x); return (int)i; }
    #else
    static inline int popcount64(unsigned long long x) { return __builtin_popcountll(x); }
    static inline int ctz64(unsigned long long x) { return __builtin_ctzll(x); }
    #endif
    """
    int popcount64(uint64_t x) nogil
    int ctz64(uint64_t x) nogil

# 候補から反転するマスを選ぶとき、先頭から見る数の下限。
cdef int SCAN_LIMIT = 64


cdef inline bint is_zero(const vector[uint64_t]& a) noexcept nogil:
    cdef size_t k
    for k in range(a.size()):
        if a[k]:
            return False
    return True


cdef inline int and_count(const vector[uint64_t]& a, const vector[uint64_t]& b) noexcept nogil:
    """a & b のビットの数。短い方にない語は 0 とみなす。"""
    cdef size_t k, n = a.size() if a.size() < b.size() else b.size()
    cdef int c = 0
    for k in range(n):
        c += popcount64(a[k] & b[k])
    return c


cdef struct HittingSet:
    # sets は訂正集合を we 語ずつ並べたもの。columns[e] は制約 e を含む訂正集合の番号のビット集合（語の数は足りないことがある）。
    const vector[uint64_t]* sets
    const vector[vector[uint64_t]]* columns
    int we


cdef bint hs_rec(HittingSet* h, const vector[uint64_t]& unhit, int budget, const vector[uint64_t]& banned,
                 vector[uint64_t]& chosen) noexcept nogil:
    """まだ交わっていない訂正集合 unhit の全てと交わる、budget 個以下の制約を chosen に足す。見つからなければ chosen を変えずに False。"""
    cdef int we = h.we
    cdef size_t k, nrows, i
    cdef int e, w, disjoint
    cdef uint64_t bits, word
    cdef vector[uint64_t] rows, common, covered, local_banned, next_unhit
    cdef vector[pair[int, int]] order
    cdef vector[pair[int, int]] elements
    cdef const vector[uint64_t]* col
    cdef bint any_overlap, nonzero
    if is_zero(unhit):
        return True
    if budget == 0:
        return False
    # unhit の訂正集合から banned の制約を除いた行。
    for k in range(unhit.size()):
        bits = unhit[k]
        while bits:
            i = k * 64 + ctz64(bits)
            bits &= bits - 1
            for w in range(we):
                rows.push_back(h.sets[0][i * we + w] & ~banned[w])
    nrows = rows.size() // we
    if budget == 1:
        common.assign(we, ~(<uint64_t>0))
        for i in range(nrows):
            nonzero = False
            for w in range(we):
                common[w] &= rows[i * we + w]
                if common[w]:
                    nonzero = True
            if not nonzero:
                return False
        for w in range(we):
            if common[w]:
                chosen[w] |= common[w] & (~common[w] + 1)
                return True
        return False
    # 要素の少ない行から並べる（同じ数なら元の順）。
    for i in range(nrows):
        e = 0
        for w in range(we):
            e += popcount64(rows[i * we + w])
        order.push_back(pair[int, int](e, <int>i))
    sort(order.begin(), order.end())
    if order[0].first == 0:
        return False
    # 互いに交わらない行が budget 個より多ければ、budget 個では足りない。
    covered.assign(we, 0)
    disjoint = 0
    for k in range(nrows):
        i = order[k].second
        any_overlap = False
        for w in range(we):
            if rows[i * we + w] & covered[w]:
                any_overlap = True
                break
        if not any_overlap:
            for w in range(we):
                covered[w] |= rows[i * we + w]
            disjoint += 1
            if disjoint > budget:
                return False
    # 最も小さい行の要素を、まだ交わっていない訂正集合を多く含む順に試す（同じ数なら番号の小さい順）。
    i = order[0].second
    for w in range(we):
        word = rows[i * we + w]
        while word:
            e = w * 64 + ctz64(word)
            word &= word - 1
            elements.push_back(pair[int, int](-and_count(h.columns[0][e], unhit), e))
    sort(elements.begin(), elements.end())
    local_banned = banned
    for k in range(elements.size()):
        e = elements[k].second
        bits = (<uint64_t>1) << (e & 63)
        col = &h.columns[0][e]
        next_unhit = unhit
        for w in range(<int>next_unhit.size()):
            if <size_t>w < col.size():
                next_unhit[w] &= ~col[0][w]
        chosen[e >> 6] |= bits
        if budget == 2:
            # 残り1個は、e を含まない行（まだ交わっていない訂正集合）の共通部分から、試し終えた要素を除いて選ぶ。再帰して行を作り直さない。
            if is_zero(next_unhit):
                return True
            common.resize(we)
            for w in range(we):
                common[w] = ~local_banned[w]
            nonzero = True
            for i in range(nrows):
                if rows[i * we + (e >> 6)] & bits:
                    continue
                nonzero = False
                for w in range(we):
                    common[w] &= rows[i * we + w]
                    if common[w]:
                        nonzero = True
                if not nonzero:
                    break
            if nonzero:
                for w in range(we):
                    if common[w]:
                        chosen[w] |= common[w] & (~common[w] + 1)
                        return True
        elif hs_rec(h, next_unhit, budget - 1, local_banned, chosen):
            return True
        chosen[e >> 6] &= ~((<uint64_t>1) << (e & 63))
        local_banned[e >> 6] |= (<uint64_t>1) << (e & 63)
    return False


cdef bint hs_find(const vector[uint64_t]& sets, int count, const vector[vector[uint64_t]]& columns, int we, int size,
                  vector[uint64_t]& chosen) noexcept nogil:
    """count 個の訂正集合 sets の全てと交わる、size 個以下の制約の集合を chosen に入れる。なければ False。"""
    cdef HittingSet h
    cdef vector[uint64_t] unhit, banned
    cdef int i
    h.sets = &sets
    h.columns = &columns
    h.we = we
    unhit.assign((count + 63) // 64, 0)
    for i in range(count):
        unhit[i >> 6] |= (<uint64_t>1) << (i & 63)
    banned.assign(we, 0)
    chosen.assign(we, 0)
    return hs_rec(&h, unhit, size, banned, chosen)


def hitting_set(list sets, dict columns, size):
    """sets（ビット集合の列）の全てと交わる、要素数 size 以下の集合を1つ返す。なければ None。

    columns[e] は要素 e を含む集合の番号のビット集合。ビット集合は Python の int で受け取って返す。
    """
    cdef int n = max([s.bit_length() for s in sets] + [max(columns, default=-1) + 1, 1])
    cdef int we = (n + 63) // 64
    cdef vector[uint64_t] flat, chosen
    cdef vector[vector[uint64_t]] cols
    cdef int w, e
    for s in sets:
        for w in range(we):
            flat.push_back((s >> (64 * w)) & 0xFFFFFFFFFFFFFFFF)
    cols.resize(n)
    for e, c in columns.items():
        for w in range((c.bit_length() + 63) // 64):
            cols[e].push_back((c >> (64 * w)) & 0xFFFFFFFFFFFFFFFF)
    if not hs_find(flat, len(sets), cols, we, size, chosen):
        return None
    out = 0
    for w in range(we):
        out |= chosen[w] << (64 * w)
    return out


cdef class Progress:
    """1マスの IHS の途中経過。corrections は訂正集合を we 語ずつ並べたもの、count はその数。columns[e] は制約 e を含む訂正集合の番号のビット集合。"""

    cdef vector[uint64_t] corrections
    cdef int count
    cdef vector[vector[uint64_t]] columns
    cdef double lower
    cdef int core

    def __cinit__(self):
        self.count = 0
        self.lower = 0
        self.core = -1

    cdef void add(self, const vector[uint64_t]& mask, const vector[int]& violated, int n_con) noexcept:
        cdef int bit = self.count
        cdef size_t k
        cdef int e
        if self.columns.empty():
            self.columns.resize(n_con)
        for k in range(mask.size()):
            self.corrections.push_back(mask[k])
        self.count += 1
        for k in range(violated.size()):
            e = violated[k]
            if self.columns[e].size() <= <size_t>(bit >> 6):
                self.columns[e].resize((bit >> 6) + 1, 0)
            self.columns[e][bit >> 6] |= (<uint64_t>1) << (bit & 63)


cdef bint swap(Progress p, int we, vector[uint64_t]& hs) noexcept:
    """最後の訂正集合以外の全てと交わる hs の要素を1つ、最後の訂正集合の要素と入れ替えて、全ての訂正集合と交わる集合にする。できなければ False。

    IHS で hs が最小ヒッティングセットなら、できた集合も同じ大きさなので最小になる。最初から探すより速い。
    """
    cdef int nw = (p.count + 63) // 64
    cdef int last = p.count - 1
    cdef int f, w, a, e, low
    cdef size_t i, j
    cdef uint64_t word, row
    cdef bint ok
    cdef vector[int] elements
    cdef vector[uint64_t] need
    cdef const vector[uint64_t]* col
    for w in range(we):
        word = hs[w]
        while word:
            elements.push_back(w * 64 + ctz64(word))
            word &= word - 1
    for i in range(elements.size()):
        a = elements[i]
        # need は、a 以外の hs の要素と交わらない訂正集合。
        need.assign(nw, 0)
        for f in range(p.count):
            need[f >> 6] |= (<uint64_t>1) << (f & 63)
        for j in range(elements.size()):
            if j != i:
                col = &p.columns[elements[j]]
                for w in range(<int>col.size()):
                    need[w] &= ~col[0][w]
        # 入れる要素は need の訂正集合の全てに含まれるので、最後の訂正集合と need の最初の訂正集合の共通部分から探す。
        f = 0
        while not need[f >> 6] & ((<uint64_t>1) << (f & 63)):
            f += 1
        for w in range(we):
            row = p.corrections[last * we + w] & p.corrections[f * we + w]
            while row:
                low = w * 64 + ctz64(row)
                row &= row - 1
                col = &p.columns[low]
                ok = True
                for e in range(nw):
                    if need[e] & ~(col[0][e] if <size_t>e < col.size() else 0):
                        ok = False
                        break
                if ok:
                    hs[a >> 6] ^= (<uint64_t>1) << (a & 63)
                    hs[low >> 6] |= (<uint64_t>1) << (low & 63)
                    return True
    return False


cdef struct Region:
    uint64_t signature
    int size
    int witness_count
    # cells の範囲 [start, end)。implicit なら、最大の制約だけに含まれるマスで、リストにしない。
    int start
    int end
    bint implicit


cdef class CoreSearch:
    """1つの状態の制約について、確定したマスのコアサイズを上限付きで求める。マスごとに訂正集合を残し、上限を上げたら続きから探す。

    inference.determined は確定しないマスを含む候補でもよい。確定しないマスは、全ての制約を満たす割り当てが見つかった時点でコアサイズ ∞ とする。
    """

    cdef public dict determined
    cdef public object witness
    cdef int n_con, n_cells, we
    # scopes[j] は制約 j のマスを frozenset を回す順に並べたもの。member[y] はマス y を含む制約。
    cdef vector[vector[int]] scopes, member, private
    cdef vector[int] values, witness_count
    cdef vector[char] in_w
    cdef vector[signed char] det
    cdef list progress
    # _correction の作業領域。
    cdef vector[int] delta, touched, flipped, sig_cells, region_cells
    cdef vector[char] in_delta, flipped_mark, chosen_mark, excluded
    cdef vector[uint64_t] sig
    cdef vector[Region] regions

    def __init__(self, list constraints, inference):
        cdef int j, y
        self.determined = inference.determined
        self.witness = inference.witness
        self.n_con = len(constraints)
        self.we = max((self.n_con + 63) // 64, 1)
        scopes = [list(c.scope) for c in constraints]
        self.n_cells = max([max(s) + 1 for s in scopes if s] + [0])
        self.scopes = scopes
        self.values = [c.value for c in constraints]
        self.member.resize(self.n_cells)
        self.private.resize(self.n_con)
        self.in_w.assign(self.n_cells, 0)
        for y in self.witness:
            self.in_w[y] = 1
        self.det.assign(self.n_cells, -1)
        for y, v in self.determined.items():
            self.det[y] = v
        # private[j] は制約 j だけに含まれるマス。マスを初めて見た順に並べる。
        first_seen = []
        for j in range(self.n_con):
            for y in scopes[j]:
                if self.member[y].empty():
                    first_seen.append(y)
                self.member[y].push_back(j)
        for y in first_seen:
            if self.member[y].size() == 1:
                self.private[self.member[y][0]].push_back(y)
        self.witness_count.assign(self.n_con, 0)
        for j in range(self.n_con):
            for y in scopes[j]:
                self.witness_count[j] += self.in_w[y]
        self.progress = [None] * self.n_cells
        self.delta.assign(self.n_con, 0)
        self.in_delta.assign(self.n_con, 0)
        self.chosen_mark.assign(self.n_con, 0)
        self.flipped_mark.assign(self.n_cells, 0)
        self.excluded.assign(self.n_cells, 0)
        self.sig.assign(self.n_cells, 0)

    cdef Progress progress_of(self, int cell):
        p = self.progress[cell]
        if p is None:
            p = Progress()
            self.progress[cell] = p
        return <Progress>p

    def at_most(self, int cell, bound):
        """cell のコアサイズが bound 以下ならその値、そうでなければ None。"""
        cdef Progress p = self.progress_of(cell)
        cdef vector[uint64_t] hs
        cdef vector[int] chosen
        cdef int w
        cdef uint64_t word
        cdef bint found = False
        while p.core < 0:
            if p.lower > bound:
                return None
            # 前の繰り返しの hs と交わらないのは、そのとき加えた訂正集合だけなので、入れ替えで直せないか先に試す。
            if found:
                found = swap(p, self.we, hs)
            if not found:
                found = hs_find(p.corrections, p.count, p.columns, self.we, <int>p.lower, hs)
            if not found:
                p.lower += 1
                continue
            chosen.clear()
            if p.lower > 64:
                raise ValueError("コアサイズが 64 を超える探索には対応していない")
            for w in range(self.we):
                word = hs[w]
                while word:
                    chosen.push_back(w * 64 + ctz64(word))
                    word &= word - 1
            if not self.correction(cell, chosen):
                p.core = <int>chosen.size()
        return p.core if p.core <= bound else None

    cdef inline bint contains(self, int y, int j) noexcept:
        cdef vector[int]* js = &self.member[y]
        cdef size_t k
        for k in range(js.size()):
            if js[0][k] == j:
                return True
        return False

    cdef void flip(self, int y, int direction) noexcept:
        cdef vector[int]* js = &self.member[y]
        cdef size_t k
        cdef int j
        self.flipped_mark[y] = 1
        self.flipped.push_back(y)
        for k in range(js.size()):
            j = js[0][k]
            if not self.in_delta[j]:
                self.in_delta[j] = 1
                self.touched.push_back(j)
            self.delta[j] += direction

    cdef int score(self, int y, int direction) noexcept:
        """y を反転したときに、chosen にない制約の変化量の絶対値の和が増える量。"""
        cdef vector[int]* js = &self.member[y]
        cdef size_t k
        cdef int j, d, s = 0
        for k in range(js.size()):
            j = js[0][k]
            if not self.chosen_mark[j]:
                d = self.delta[j]
                s += abs(d + direction) - abs(d)
        return s

    cdef void pick(self, vector[int]& candidates, int count, int direction) noexcept:
        """候補の先頭から max(count, SCAN_LIMIT) 個までを見て、破る制約が増えにくい count 個を反転する。"""
        cdef vector[pair[int, int]] scored
        cdef size_t k
        for k in range(candidates.size()):
            scored.push_back(pair[int, int](self.score(candidates[k], direction), candidates[k]))
        sort(scored.begin(), scored.end())
        for k in range(<size_t>count if <size_t>count < scored.size() else scored.size()):
            self.flip(scored[k].second, direction)

    cdef void candidates(self, int r, int big, bint to_mine, int limit, vector[int]& out) noexcept:
        """領域 r で、証拠解から to_mine の向きに反転できるマスを先頭から limit 個まで out に入れる。

        implicit な領域は、最大の制約 big だけに含まれるマスで、ほかのどの制約にも含まれないマスを先に返す（反転しても chosen 以外の制約を破らない）。
        """
        cdef Region* region = &self.regions[r]
        cdef int k, y
        cdef size_t i
        cdef vector[int]* lst
        out.clear()
        if not region.implicit:
            for k in range(region.start, region.end):
                y = self.region_cells[k]
                if self.in_w[y] != to_mine:
                    out.push_back(y)
                    if <int>out.size() >= limit:
                        return
            return
        lst = &self.private[big]
        for i in range(lst.size()):
            y = lst[0][i]
            if not self.excluded[y] and self.in_w[y] != to_mine:
                out.push_back(y)
                if <int>out.size() >= limit:
                    return
        lst = &self.scopes[big]
        for i in range(lst.size()):
            y = lst[0][i]
            if not self.excluded[y] and self.member[y].size() > 1 and self.in_w[y] != to_mine:
                out.push_back(y)
                if <int>out.size() >= limit:
                    return

    cdef void repair(self) noexcept:
        """chosen にない制約の変化量を、その制約だけに含まれるマスを反転して 0 に戻す。"""
        cdef size_t n = self.touched.size()
        cdef size_t a, k
        cdef int j, d, direction, y
        cdef bint is_mine
        cdef vector[int]* lst
        for a in range(n):
            j = self.touched[a]
            d = self.delta[j]
            if not d or self.chosen_mark[j]:
                continue
            direction = -1 if d > 0 else 1
            lst = &self.private[j]
            for k in range(lst.size()):
                if self.delta[j] == 0:
                    break
                y = lst[0][k]
                is_mine = self.in_w[y] != self.flipped_mark[y]
                if not self.flipped_mark[y] and is_mine == (direction < 0):
                    self.flip(y, direction)

    cdef bint correction(self, int x, vector[int]& chosen):
        """chosen の制約と x = 1 - v を満たす割り当てを証拠解から作り、それが破る制約の集合を x の訂正集合に加える。満たせなければ False。

        証拠解では確定したマスは全て確定した値を取るので、この割り当てで反転した確定マス y にとっても、破る制約の集合は y の訂正集合になる。
        それでも y には加えない。y の訂正集合が増えて追加とヒッティングセットの探索が重くなり、繰り返しが減る分より遅くなる
        （4次元周期境界 ρ=0.06 の seed 0 と 1 で、y にも加えると at_most は1割強遅かった）。
        全ての制約を満たす割り当てになったら、反転したマスは確定しない（determined が候補のとき）ので、コアサイズを ∞ とする。
        """
        cdef int v = self.det[x]
        cdef size_t k
        cdef int j, y, r, change
        cdef bint ok = True
        cdef vector[int] counts, cand, violated
        cdef vector[uint64_t] mask
        cdef int big = -1
        for k in range(chosen.size()):
            self.chosen_mark[chosen[k]] = 1
        self.flip(x, 1 - 2 * v)
        if not chosen.empty():
            big = self.build_model(x, chosen)
            if not self.solve_model(x, 1 - v, chosen, counts):
                ok = False
            else:
                for r in range(<int>self.regions.size()):
                    change = counts[r] - self.regions[r].witness_count
                    if change:
                        self.candidates(r, big, change > 0, max(abs(change), SCAN_LIMIT), cand)
                        self.pick(cand, abs(change), 1 if change > 0 else -1)
        if ok:
            self.repair()
            for k in range(self.touched.size()):
                j = self.touched[k]
                if self.delta[j]:
                    violated.push_back(j)
            if violated.empty():
                for k in range(self.flipped.size()):
                    y = self.flipped[k]
                    if self.det[y] >= 0:
                        self.progress_of(y).lower = math.inf
            else:
                mask.assign(self.we, 0)
                for k in range(violated.size()):
                    j = violated[k]
                    mask[j >> 6] |= (<uint64_t>1) << (j & 63)
                self.progress_of(x).add(mask, violated, self.n_con)
        # 作業領域を戻す。
        for k in range(chosen.size()):
            self.chosen_mark[chosen[k]] = 0
        for k in range(self.touched.size()):
            j = self.touched[k]
            self.delta[j] = 0
            self.in_delta[j] = 0
        self.touched.clear()
        for k in range(self.flipped.size()):
            self.flipped_mark[self.flipped[k]] = 0
        self.flipped.clear()
        for k in range(self.sig_cells.size()):
            y = self.sig_cells[k]
            self.sig[y] = 0
            self.excluded[y] = 0
        self.excluded[x] = 0
        self.sig_cells.clear()
        return ok

    cdef int build_model(self, int x, vector[int]& chosen) noexcept:
        """chosen の制約だけの領域モデルを regions に作り、最大の制約を返す。x は値を固定して領域から除く。

        領域は、chosen のうち最大でない制約に含まれるかの組（signature）が同じマスをまとめたもの。最大の制約だけに含まれるマスは
        リストにせず、数だけ持つ（implicit な領域）。
        """
        cdef int big = chosen[0]
        cdef int big_pos = 0
        cdef size_t p, k, q
        cdef int j, y, inside, inside_w, implicit_size, implicit_w
        cdef uint64_t s, big_bit
        cdef bint x_in_big
        cdef Region region
        cdef vector[int]* sc
        cdef vector[uint64_t] keys
        cdef vector[vector[int]] groups
        for p in range(chosen.size()):
            if self.scopes[chosen[p]].size() > self.scopes[big].size():
                big = chosen[p]
                big_pos = <int>p
        big_bit = (<uint64_t>1) << big_pos
        for p in range(chosen.size()):
            j = chosen[p]
            if j == big:
                continue
            sc = &self.scopes[j]
            for k in range(sc.size()):
                y = sc[0][k]
                if not self.sig[y]:
                    self.sig_cells.push_back(y)
                self.sig[y] |= (<uint64_t>1) << p
        # x は領域に入れない。
        inside = 0
        inside_w = 0
        for k in range(self.sig_cells.size()):
            y = self.sig_cells[k]
            if y == x:
                continue
            s = self.sig[y]
            if self.contains(y, big):
                s |= big_bit
                inside += 1
                inside_w += self.in_w[y]
            q = 0
            while q < keys.size() and keys[q] != s:
                q += 1
            if q == keys.size():
                keys.push_back(s)
                groups.resize(groups.size() + 1)
            groups[q].push_back(y)
        self.regions.clear()
        self.region_cells.clear()
        for q in range(keys.size()):
            sort(groups[q].begin(), groups[q].end())
            region.signature = keys[q]
            region.size = <int>groups[q].size()
            region.witness_count = 0
            region.start = <int>self.region_cells.size()
            for k in range(groups[q].size()):
                y = groups[q][k]
                self.region_cells.push_back(y)
                region.witness_count += self.in_w[y]
            region.end = <int>self.region_cells.size()
            region.implicit = False
            self.regions.push_back(region)
        x_in_big = self.contains(x, big)
        implicit_size = <int>self.scopes[big].size() - inside - x_in_big
        if implicit_size:
            implicit_w = self.witness_count[big] - inside_w - (x_in_big and self.in_w[x])
            region.signature = big_bit
            region.size = implicit_size
            region.witness_count = implicit_w
            region.start = 0
            region.end = 0
            region.implicit = True
            self.regions.push_back(region)
        for k in range(self.sig_cells.size()):
            self.excluded[self.sig_cells[k]] = 1
        self.excluded[x] = 1
        return big

    cdef bint solve_model(self, int x, int xv, vector[int]& chosen, vector[int]& counts) noexcept:
        """各式「含む領域の地雷数の和 = target」を満たす領域ごとの地雷数を、証拠解の数に近い順に探して counts に入れる。なければ False。"""
        cdef int n_eq = <int>chosen.size()
        cdef int n_reg = <int>self.regions.size()
        cdef int p, r, need, excess, step
        cdef size_t k
        cdef uint64_t s
        cdef vector[int] targets, slack_cap, open_cap, assigned
        cdef vector[vector[int]] slack_of, eqs_of
        cdef vector[int] multi
        cdef vector[pair[pair[int, int], int]] order
        targets.resize(n_eq)
        for p in range(n_eq):
            targets[p] = self.values[chosen[p]] - (xv if self.contains(x, chosen[p]) else 0)
        slack_cap.assign(n_eq, 0)
        slack_of.resize(n_eq)
        eqs_of.resize(n_reg)
        for r in range(n_reg):
            s = self.regions[r].signature
            while s:
                eqs_of[r].push_back(ctz64(s))
                s &= s - 1
            if eqs_of[r].size() == 1:
                slack_cap[eqs_of[r][0]] += self.regions[r].size
                slack_of[eqs_of[r][0]].push_back(r)
            else:
                order.push_back(pair[pair[int, int], int](pair[int, int](-<int>eqs_of[r].size(), self.regions[r].size), r))
        # 多くの式に含まれる領域から、同じなら小さい領域から決める（同じなら元の順）。
        sort(order.begin(), order.end())
        for k in range(order.size()):
            multi.push_back(order[k].second)
        open_cap = slack_cap
        for k in range(multi.size()):
            r = multi[k]
            for p in eqs_of[r]:
                open_cap[p] += self.regions[r].size
        assigned.assign(n_eq, 0)
        counts.assign(n_reg, 0)
        for p in range(n_eq):
            if not (assigned[p] <= targets[p] <= assigned[p] + open_cap[p]):
                return False
        if not self.assign(0, multi, eqs_of, targets, open_cap, assigned, counts):
            return False
        for p in range(n_eq):
            need = targets[p] - assigned[p]
            for r in slack_of[p]:
                counts[r] = self.regions[r].witness_count
            excess = -need
            for r in slack_of[p]:
                excess += counts[r]
            for r in slack_of[p]:
                if excess > 0:
                    step = excess if excess < counts[r] else counts[r]
                elif excess < 0:
                    step = excess if excess > counts[r] - self.regions[r].size else counts[r] - self.regions[r].size
                else:
                    break
                counts[r] -= step
                excess -= step
        return True

    cdef bint assign(self, size_t i, vector[int]& multi, vector[vector[int]]& eqs_of, vector[int]& targets,
                     vector[int]& open_cap, vector[int]& assigned, vector[int]& counts) noexcept:
        """multi[i:] の領域の地雷数を、証拠解の数に近い順に決める。"""
        cdef int r, size, center, n, step, p, side
        cdef bint ok
        if i == multi.size():
            return True
        r = multi[i]
        size = self.regions[r].size
        center = self.regions[r].witness_count
        for p in eqs_of[r]:
            open_cap[p] -= size
        step = 0
        while step <= size:
            # center, center - 1, center + 1, center - 2, ... の順。
            for side in range(1 if step == 0 else 2):
                n = center - step if side == 0 else center + step
                if n < 0 or n > size:
                    continue
                for p in eqs_of[r]:
                    assigned[p] += n
                ok = True
                for p in eqs_of[r]:
                    if not (assigned[p] <= targets[p] <= assigned[p] + open_cap[p]):
                        ok = False
                        break
                if ok:
                    ok = self.assign(i + 1, multi, eqs_of, targets, open_cap, assigned, counts)
                if ok:
                    counts[r] = n
                    return True
                for p in eqs_of[r]:
                    assigned[p] -= n
            step += 1
        for p in eqs_of[r]:
            open_cap[p] += size
        return False
