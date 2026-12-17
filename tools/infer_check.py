"""完全推論（infer）の確定マスを、OR-Tools の CP-SAT で求めた確定マスと状態ごとに比べる。

python tools/infer_check.py collect STATES.pkl GROUP [GROUP ...]   ゲームを解き、完全推論を呼んだ状態を全て書く
python tools/infer_check.py compare STATES.pkl                     各状態で infer と CP-SAT の確定マスを比べる

collect は PYTHONPATH の solver でゲームを解き、driver が完全推論（詰みの判定と R_∞）を呼んだ状態 (制約, 本当の地雷配置) を集める。
compare は各状態で infer(complete=True) と CP-SAT の確定マスを比べ、first_only=True の結果が確定マスの一部で、確定マスがあるときに
空でないことも確かめる。CP-SAT は1スレッドで、側ごとに解を探す（infer と同じ手順）。ortools は venv に入れる（ソルバーの依存には入れない）。
"""

import pickle
import sys
import time

GROUPS = {
    "p3_20": [(3, True, 0.20, 4, s) for s in range(40)],
    "o4_08": [(4, False, 0.08, 4, s) for s in range(10)],
    "p4_06": [(4, True, 0.06, 4, s) for s in (0, 1)],
    "p4_06s2": [(4, True, 0.06, 4, 2)],
}


def collect(out, groups):
    from solver import driver

    states = []
    orig = driver.infer

    def infer(constraints, complete=True, solution=None, step=None, first_only=False):
        # 詰みの判定（first_only）のあとで R_∞ が同じ状態をもう一度調べることがあるので、続けて同じ状態は1つにする。
        if complete and not (states and states[-1][0] == constraints):
            states.append((constraints, solution))
        return orig(constraints, complete, solution, step, first_only)

    driver.infer = infer
    for group in groups:
        for d, periodic, rho, T, seed in GROUPS[group]:
            before = len(states)
            r = driver.solve(d, {2: 64, 3: 16, 4: 8}[d], periodic, rho, seed, T)
            print(group, seed, r.c_max, f"{r.seconds:.1f}s", "states", len(states) - before, flush=True)
    with open(out, "wb") as f:
        pickle.dump(states, f)


def determined_cpsat(constraints):
    from ortools.sat.python import cp_model

    from solver.inference import regions_of

    regions = regions_of(constraints)
    sizes = [len(cells) for cells in regions.cells]
    model = cp_model.CpModel()
    n = [model.NewIntVar(0, s, f"n{r}") for r, s in enumerate(sizes)]
    for i, c in enumerate(constraints):
        model.Add(sum(n[r] for r in regions.members[i]) == c.value)
    solver = cp_model.CpSolver()
    solver.parameters.num_workers = 1
    has_mine = [False] * len(sizes)
    has_safe = [False] * len(sizes)

    def mark(values):
        for r, v in enumerate(values):
            has_mine[r] |= v > 0
            has_safe[r] |= v < sizes[r]

    assert solver.Solve(model) in (cp_model.OPTIMAL, cp_model.FEASIBLE)
    mark([solver.Value(x) for x in n])
    for r in range(len(sizes)):
        for mine_side, seen in ((True, has_mine), (False, has_safe)):
            if seen[r]:
                continue
            side = model.Clone()
            v = side.GetIntVarFromProtoIndex(n[r].Index())
            side.Add(v >= 1) if mine_side else side.Add(v <= sizes[r] - 1)
            status = solver.Solve(side)
            if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                mark([solver.Value(side.GetIntVarFromProtoIndex(x.Index())) for x in n])
            else:
                assert status == cp_model.INFEASIBLE, status
    return {y: int(has_mine[r]) for r, cells in enumerate(regions.cells) if not (has_mine[r] and has_safe[r]) for y in cells}


def compare(path):
    from solver.inference import infer

    with open(path, "rb") as f:
        states = pickle.load(f)
    differ = 0
    for i, (constraints, solution) in enumerate(states):
        t = time.perf_counter()
        got = infer(constraints, solution=solution).determined
        mid = time.perf_counter()
        want = determined_cpsat(constraints)
        end = time.perf_counter()
        first = infer(constraints, solution=solution, first_only=True).determined
        ok = got == want and first.items() <= want.items() and bool(first) == bool(want)
        differ += not ok
        print(
            f"state {i}: constraints {len(constraints)} determined {len(want)} infer {mid - t:.2f}s cpsat {end - mid:.2f}s",
            "same" if ok else "DIFFER",
            flush=True,
        )
    print(f"{len(states)} states, {differ} differ")
    sys.exit(1 if differ else 0)


if __name__ == "__main__":
    if sys.argv[1] == "collect":
        collect(sys.argv[2], sys.argv[3:])
    elif sys.argv[1] == "compare":
        compare(sys.argv[2])
    else:
        sys.exit(__doc__)
