from dataclasses import dataclass

from ortools.sat.python import cp_model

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


_WITNESS_TIME = 1.0


def infer(constraints: list[Constraint]) -> Inference:
    """完全推論。領域ごとに「n_r > 0 の解」と「n_r < |r| の解」を探し、片方がなければその領域は確定する。

    まだ示せていない側を「どれか1つでも成り立つ」という条件にまとめ、成り立つ側の数を最大にする解を CP-SAT で探す。
    探索は決定的な時間の上限 _WITNESS_TIME で打ち切り、それまでに見つかった全ての解を証拠解として使う。
    条件付きで解がなければ、残った側はどれも成り立たないので、その領域はまとめて確定する。
    時間内に解も矛盾も示せなかったときは、残った側を1つずつ調べる。多数の側の「どれか1つ」の矛盾を示すより、1つずつの方が速いことが多いから。
    """
    regions = regions_of(constraints)
    sizes = [len(r) for r in regions.cells]
    base = cp_model.CpModel()
    counts = [base.new_int_var(0, s, "") for s in sizes]
    for c, mem in zip(constraints, regions.members):
        base.add(sum(counts[r] for r in mem) == c.value)
    plain = _solver()
    limited = _solver()
    limited.parameters.max_deterministic_time = _WITNESS_TIME

    solution = _solve(plain, base, counts)
    if solution is None:
        raise ValueError("制約が矛盾している")
    witness = solution
    has_mine = [n > 0 for n in solution]
    has_safe = [n < s for n, s in zip(solution, sizes)]

    def record(solution: list[int]) -> None:
        for r, n in enumerate(solution):
            has_mine[r] = has_mine[r] or n > 0
            has_safe[r] = has_safe[r] or n < sizes[r]

    def side(model: cp_model.CpModel, r: int, mine_side: bool):
        var = model.get_int_var_from_proto_index(counts[r].index)
        return var >= 1 if mine_side else var <= sizes[r] - 1

    while True:
        open_sides = [(r, True) for r, seen in enumerate(has_mine) if not seen]
        open_sides += [(r, False) for r, seen in enumerate(has_safe) if not seen]
        if not open_sides:
            break
        model = base.clone()
        lits = []
        for r, mine_side in open_sides:
            lit = model.new_bool_var("")
            model.add(side(model, r, mine_side)).only_enforce_if(lit)
            lits.append(lit)
        model.add_bool_or(lits)
        model.maximize(sum(lits))
        solutions = _improving_solutions(limited, model, counts)
        if solutions is None:
            for r, mine_side in open_sides:
                if not (has_mine if mine_side else has_safe)[r]:
                    model = base.clone()
                    model.add(side(model, r, mine_side))
                    solution = _solve(plain, model, counts)
                    if solution is not None:
                        witness = solution
                        record(solution)
            break
        if not solutions:
            break
        for solution in solutions:
            witness = solution
            record(solution)

    determined = {}
    for r, cells in enumerate(regions.cells):
        if not has_mine[r] or not has_safe[r]:
            value = 0 if not has_mine[r] else 1
            for y in cells:
                determined[y] = value
    mines = frozenset(y for r, cells in enumerate(regions.cells) for y in cells[: witness[r]])
    return Inference(determined, mines)


def _solver() -> cp_model.CpSolver:
    solver = cp_model.CpSolver()
    solver.parameters.num_workers = 1
    return solver


class _Collect(cp_model.CpSolverSolutionCallback):
    def __init__(self, counts: list) -> None:
        super().__init__()
        self.counts = counts
        self.solutions: list[list[int]] = []

    def on_solution_callback(self) -> None:
        self.solutions.append([self.value(v) for v in self.counts])


def _improving_solutions(solver: cp_model.CpSolver, model: cp_model.CpModel, counts: list) -> list[list[int]] | None:
    """目的関数を改善するたびに見つかった解を全て返す。解がないと示せたら空のリスト、時間内に何も分からなければ None。"""
    collect = _Collect(counts)
    status = solver.solve(model, collect)
    if status == cp_model.INFEASIBLE:
        return []
    if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return collect.solutions
    if status == cp_model.UNKNOWN:
        return None
    raise RuntimeError(f"CP-SAT が解を判定できなかった: {solver.status_name(status)}")


def _solve(solver: cp_model.CpSolver, model: cp_model.CpModel, counts: list) -> list[int] | None:
    status = solver.solve(model)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        if status != cp_model.INFEASIBLE:
            raise RuntimeError(f"CP-SAT が解を判定できなかった: {solver.status_name(status)}")
        return None
    return [solver.value(v) for v in counts]
