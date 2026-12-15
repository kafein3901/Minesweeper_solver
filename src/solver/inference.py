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


def infer(constraints: list[Constraint]) -> Inference:
    """完全推論。領域ごとに「n_r > 0 の解」と「n_r < |r| の解」を探し、片方がなければその領域は確定する。"""
    regions = regions_of(constraints)
    sizes = [len(r) for r in regions.cells]
    base = cp_model.CpModel()
    counts = [base.new_int_var(0, s, "") for s in sizes]
    for c, mem in zip(constraints, regions.members):
        base.add(sum(counts[r] for r in mem) == c.value)
    solver = cp_model.CpSolver()
    solver.parameters.num_workers = 1

    solution = _solve(solver, base, counts)
    if solution is None:
        raise ValueError("制約が矛盾している")
    has_mine = [n > 0 for n in solution]
    has_safe = [n < s for n, s in zip(solution, sizes)]
    witness = solution
    while True:
        open_sides = [(r, True) for r, seen in enumerate(has_mine) if not seen]
        open_sides += [(r, False) for r, seen in enumerate(has_safe) if not seen]
        if not open_sides:
            break
        model = base.clone()
        lits = []
        for r, mine_side in open_sides:
            var = model.get_int_var_from_proto_index(counts[r].index)
            lit = model.new_bool_var("")
            model.add(var >= 1 if mine_side else var <= sizes[r] - 1).only_enforce_if(lit)
            lits.append(lit)
        model.add_bool_or(lits)
        solution = _solve(solver, model, counts)
        if solution is None:
            break
        witness = solution
        for r, n in enumerate(solution):
            has_mine[r] = has_mine[r] or n > 0
            has_safe[r] = has_safe[r] or n < sizes[r]

    determined = {}
    for r, cells in enumerate(regions.cells):
        if not has_mine[r] or not has_safe[r]:
            value = 0 if not has_mine[r] else 1
            for y in cells:
                determined[y] = value
    mines = frozenset(y for r, cells in enumerate(regions.cells) for y in cells[: witness[r]])
    return Inference(determined, mines)


def _solve(solver: cp_model.CpSolver, model: cp_model.CpModel, counts: list) -> list[int] | None:
    status = solver.solve(model)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        if status != cp_model.INFEASIBLE:
            raise RuntimeError(f"CP-SAT が解を判定できなかった: {solver.status_name(status)}")
        return None
    return [solver.value(v) for v in counts]
