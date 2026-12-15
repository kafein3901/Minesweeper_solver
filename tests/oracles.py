"""テスト用の答え合わせ。ソルバーの領域モデルや CP-SAT を使わず、定義どおりに総当たりする。"""

from itertools import combinations

from solver.knowledge import MINE, OPENED, UNKNOWN, Constraint, Knowledge


def possible_values(kn: Knowledge) -> dict[int, set[int]]:
    """開封済みマスの数字・確定地雷・全地雷数 M と矛盾しない地雷配置を全て列挙し、未確定マスごとに取りうる値を集める。"""
    nbrs = kn.neighbors
    unknown = [c for c in range(kn.N) if kn.status[c] == UNKNOWN]
    near = [c for c in unknown if any(kn.status[y] == OPENED for y in nbrs[c])]
    near_set = set(near)
    order = near + [c for c in unknown if c not in near_set]
    need = {c: kn.label[c] - sum(kn.status[y] == MINE for y in nbrs[c]) for c in range(kn.N) if kn.status[c] == OPENED}
    free = {c: sum(kn.status[y] == UNKNOWN for y in nbrs[c]) for c in need}
    seen = {c: set() for c in unknown}
    layout = {}

    def ok(cell):
        return all(0 <= need[y] <= free[y] for y in nbrs[cell] if y in need)

    def rec(i, mines_left):
        if mines_left < 0 or mines_left > len(order) - i:
            return
        if i == len(order):
            for c, v in layout.items():
                seen[c].add(v)
            return
        cell = order[i]
        for v in (0, 1):
            layout[cell] = v
            for y in nbrs[cell]:
                if y in need:
                    free[y] -= 1
                    need[y] -= v
            if ok(cell):
                rec(i + 1, mines_left - v)
            for y in nbrs[cell]:
                if y in need:
                    free[y] += 1
                    need[y] += v
        del layout[cell]

    rec(0, kn.M - kn.mines)
    return seen


def determined_by_layouts(kn: Knowledge) -> dict[int, int]:
    return {c: next(iter(vs)) for c, vs in possible_values(kn).items() if len(vs) == 1}


def satisfiable(constraints, fixed_cell, fixed_value) -> bool:
    """constraints の全てと fixed_cell = fixed_value を同時に満たす 0/1 の割り当てがあるか（素朴なバックトラック）。"""
    cells = sorted({y for c in constraints for y in c.scope} | {fixed_cell})
    index = {y: i for i, y in enumerate(cells)}
    scopes = [[index[y] for y in c.scope] for c in constraints]
    by_cell = [[] for _ in cells]
    for j, scope in enumerate(scopes):
        for i in scope:
            by_cell[i].append(j)
    need = [c.value for c in constraints]
    free = [len(s) for s in scopes]
    order = sorted(range(len(cells)), key=lambda i: -len(by_cell[i]))

    def rec(k):
        if k == len(order):
            return True
        i = order[k]
        choices = (fixed_value,) if cells[i] == fixed_cell else (0, 1)
        for v in choices:
            for j in by_cell[i]:
                free[j] -= 1
                need[j] -= v
            if all(0 <= need[j] <= free[j] for j in by_cell[i]) and rec(k + 1):
                result = True
            else:
                result = False
            for j in by_cell[i]:
                free[j] += 1
                need[j] += v
            if result:
                return True
        return False

    return rec(0)


def core_size_by_subsets(constraints, cell, value, bound):
    """cell = 1 - value と矛盾する制約の部分集合を小さい順に総当たりし、最小の大きさを返す。bound 以下になければ None。"""
    for size in range(1, bound + 1):
        for subset in combinations(constraints, size):
            if not satisfiable(subset, cell, 1 - value):
                return size
    return None


def raw_constraints(kn: Knowledge) -> list[Constraint]:
    """開封済みマスごとの制約（同じ scope でもまとめない）と G。"""
    out = []
    for c in range(kn.N):
        if kn.status[c] != OPENED:
            continue
        scope = frozenset(y for y in kn.neighbors[c] if kn.status[y] == UNKNOWN)
        if scope:
            out.append(Constraint(scope, kn.label[c] - sum(kn.status[y] == MINE for y in kn.neighbors[c])))
    unknown = frozenset(c for c in range(kn.N) if kn.status[c] == UNKNOWN)
    if unknown:
        out.append(Constraint(unknown, kn.M - kn.mines))
    return out
