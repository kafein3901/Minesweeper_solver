"""領域モデルの LP 緩和。各領域の地雷数 n_r を実数にした「式ごとに Σ n_r = value、lo_r ≦ n_r ≦ hi_r」を、純 Python の有界変数の主単体法で解く。

完全推論は、CDCL では示しにくい側（n_r > 0 か n_r < |r| の解がないこと）を、ここで見つけた式の組み合わせ y で示す。
全ての式に y_i を掛けて足した Σ_r c_r n_r = β（c_r は領域 r を含む式の y_i の和、β = Σ y_i value_i）は全ての解で成り立つので、
そこから値が1つに決まる領域を整数の計算で確かめる（inference._implied）。単体法は浮動小数点で動くが、y は整数に丸めて返し、
それで言えることだけを使うので、丸めの誤差で間違った確定は起きない。誤差で示せなかった側は、CDCL がそのまま探す。
"""

from operator import itemgetter

# 基底変数の値が範囲から外れてよい幅と、ピボットにしてよい係数の大きさの下限。
_TOL = 1e-9
_PIVOT = 1e-7
# y を整数に丸めるときに掛ける数。
_SCALE = 1 << 20


class Relaxation:
    """LP 緩和の単体法の状態。基底は問い合わせをまたいで引き継ぐ。

    変数は領域 0..n-1 と、式ごとの人工変数 n..n+m-1（値は 0 に固定）。最初は人工変数を基底にし、領域は point の値に置く。
    同じ値の端に変数が集まる（退化する）と単体法が進まなくなるので、範囲の端を変数ごとにわずかに広げておく。
    binv[i] は基底行列の逆行列の行 i。
    """

    def __init__(self, sizes: list[int], members: list[list[int]], point: list[int]) -> None:
        n, m = len(sizes), len(members)
        self.n = n
        cols: list[list[int]] = [[] for _ in range(n)]
        for i, mem in enumerate(members):
            for r in mem:
                cols[r].append(i)
        self.cols = cols + [[i] for i in range(m)]
        self.rows = members
        self.getters = [itemgetter(*c) if len(c) > 1 else None for c in self.cols]
        # 端を広げる幅は変数ごとに変え、同じ値が並ばないようにする。乱数は使わない。
        self.widen = [1e-7 * (1 + (j * 0.6180339887) % 1) for j in range(n)]
        self.lo = [-e for e in self.widen] + [0.0] * m
        self.hi = [s + e for s, e in zip(sizes, self.widen)] + [0.0] * m
        self.x = [float(v) for v in point] + [0.0] * m
        self.basic = [n + i for i in range(m)]
        self.pos = [-1] * n + list(range(m))
        self.binv = [[1.0 if i == k else 0.0 for k in range(m)] for i in range(m)]

    def fix(self, r: int, value: int) -> None:
        """全ての解で n_r = value とわかった領域の範囲を狭める。今の点が新しい範囲の外にあれば狭めない（緩和のままで正しい）。"""
        lo, hi = value - self.widen[r], value + self.widen[r]
        if lo <= self.x[r] <= hi:
            self.lo[r], self.hi[r] = lo, hi

    def point(self, sizes: list[int]) -> list[int]:
        """今の LP の点を、領域ごとに最も近い整数に丸めたもの。"""
        return [min(max(round(v), 0), s) for v, s in zip(self.x, sizes)]

    def combination(self, r: int, upward: bool, target: int, limit: int) -> list[int] | None:
        """upward なら n_r を最大に、そうでなければ最小にし、target に届かないことを示す式の組み合わせ（整数の y）を返す。

        途中で n_r が target に届いたか、ピボットが limit 回を超えたら None。最適な基底の y は、目的 ±n_r の双対変数。
        入る変数は Devex の規則で選ぶ。縮約費用の2乗を、基底を替えるたびに見積もり直す辺の長さの2乗（weight）で割った値が最大の変数。
        """
        sign = 1.0 if upward else -1.0
        goal = sign * target - 1e-6
        x, lo, hi, pos, basic, binv = self.x, self.lo, self.hi, self.pos, self.basic, self.binv
        nv = len(x)
        # 縮約費用 d_j = c_j - y·a_j。y は r が基底なら sign * (逆行列の r の行)、非基底なら 0。
        d = [-sign * v for v in self._pivot_row(binv[pos[r]])] if pos[r] >= 0 else [0.0] * nv
        d[r] += sign
        weight = [1.0] * nv
        for _ in range(limit):
            if sign * x[r] >= goal:
                return None
            q, qs, best = -1, 0, 0.0
            for j in range(nv):
                dj = d[j]
                if -1e-9 < dj < 1e-9 or pos[j] >= 0:
                    continue
                if dj > 0:
                    if x[j] >= hi[j] - _TOL:
                        continue
                elif x[j] <= lo[j] + _TOL:
                    continue
                score = dj * dj / weight[j]
                if score > best:
                    q, qs, best = j, (1 if dj > 0 else -1), score
            if q < 0:
                p = pos[r]
                return [round(sign * v * _SCALE) for v in binv[p]] if p >= 0 else [0] * len(binv)
            alpha = self._ftran(q)
            p, t = self._leaving(q, qs, alpha)
            if t:
                for i, a in enumerate(alpha):
                    if a:
                        x[basic[i]] -= qs * a * t
                x[q] += qs * t
            if p < 0:
                continue
            b = basic[p]
            ap = alpha[p]
            x[b] = lo[b] if qs * ap > 0 else hi[b]
            row = self._pivot_row(binv[p])
            ratio = d[q] / ap
            wq = weight[q]
            for j, a in enumerate(row):
                if a and pos[j] < 0:
                    d[j] -= ratio * a
                    w = (a / ap) ** 2 * wq
                    if w > weight[j]:
                        weight[j] = w
            d[q] = 0.0
            d[b] = -ratio
            weight[b] = max(wq / (ap * ap), 1.0)
            prow = [v / ap for v in binv[p]]
            for i, a in enumerate(alpha):
                if a and i != p:
                    binv[i] = [u - a * v for u, v in zip(binv[i], prow)]
            binv[p] = prow
            pos[b] = -1
            basic[p] = q
            pos[q] = p
        return None

    def _pivot_row(self, rho: list[float]) -> list[float]:
        """全ての変数 j について rho·a_j（rho は基底の逆行列の行）。"""
        out = [0.0] * len(self.x)
        n, rows = self.n, self.rows
        for k, v in enumerate(rho):
            if v:
                for j in rows[k]:
                    out[j] += v
                out[n + k] = v
        return out

    def _ftran(self, q: int) -> list[float]:
        """基底の逆行列に変数 q の列を掛けたもの。"""
        g = self.getters[q]
        if g is None:
            k = self.cols[q][0]
            return [row[k] for row in self.binv]
        return [sum(g(row)) for row in self.binv]

    def _leaving(self, q: int, qs: int, alpha: list[float]) -> tuple[int, float]:
        """入る変数 q を qs の向きに動かせる量 t と、端に着いて基底を出る行（q が自分の端に着くなら -1）。

        Harris の2段の比の検定：誤差の幅 _TOL を許して最小の比を求め、その比以下の行のうち係数が最も大きい行を選ぶ。
        """
        x, lo, hi, basic = self.x, self.lo, self.hi, self.basic
        tmax = hi[q] - x[q] if qs > 0 else x[q] - lo[q]
        bound = tmax
        for i, a in enumerate(alpha):
            if -_PIVOT < a < _PIVOT:
                continue
            b = basic[i]
            move = qs * a
            limit = (x[b] - lo[b] + _TOL) / move if move > 0 else (hi[b] - x[b] + _TOL) / -move
            if limit < bound:
                bound = limit
        if bound >= tmax:
            return -1, tmax
        p, size = -1, 0.0
        for i, a in enumerate(alpha):
            if -_PIVOT < a < _PIVOT:
                continue
            b = basic[i]
            move = qs * a
            limit = (x[b] - lo[b]) / move if move > 0 else (hi[b] - x[b]) / -move
            if limit <= bound and abs(a) > size:
                p, size = i, abs(a)
        b = basic[p]
        move = qs * alpha[p]
        t = (x[b] - lo[b]) / move if move > 0 else (hi[b] - x[b]) / -move
        return p, max(t, 0.0)
