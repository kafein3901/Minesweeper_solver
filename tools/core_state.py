"""1つの状態のコア探索を取り出して、上限ごと・マスごとの時間を測る。

python core_state.py dump d rho seed T opened OUT.pkl [periodic|open]
    PYTHONPATH の solver でゲームを進め、開けたマスが opened の状態で CoreSearch を作った時点の
    (制約, 推論, min_core) を OUT.pkl に書いて止まる。T は整数か inf。
python core_state.py full IN.pkl FULL.pkl
    書いた状態の完全推論を FULL.pkl に書く（4D 周期 ρ=0.06 seed 2 の開けたマス 300 の状態で約 170 秒）。
python core_state.py bench IN.pkl JMAX [JMIN [FULL.pkl]]
    書いた状態で CoreSearch を作り直し、上限 j = JMIN（既定 3）..JMAX の順に全ての候補のマスで at_most を呼ぶ。
    上限ごとの時間と、重いマスの時間と訂正集合の数を出す。driver の advance と同じく、上限を上げても同じ CoreSearch を使う。
    FULL.pkl を渡すと、driver が R_∞ の完全推論の後にするのと同じく、確定しない候補を最初に除く。
"""
import pickle
import sys
import time

import solver.driver as driver
from solver.core import CoreSearch


def dump(d, rho, seed, T, opened, out, periodic):
    orig = driver._Game._core_search

    def core_search(self):
        if self._search is None and self.kn.opened == opened:
            constraints = self._state()
            inference = self._inference or driver.infer(constraints, complete=False, solution=self.kn.solution())
            with open(out, "wb") as f:
                pickle.dump((constraints, inference, 3), f)
            print("dumped", len(constraints), "constraints", len(inference.determined), "candidates", flush=True)
            raise SystemExit(0)
        return orig(self)

    driver._Game._core_search = core_search
    driver.solve(d, {2: 64, 3: 16, 4: 8}[d], periodic, rho, seed, T)
    print("state not reached")


def full(path, out):
    with open(path, "rb") as f:
        constraints, inference, _ = pickle.load(f)
    with open(out, "wb") as f:
        pickle.dump(driver.infer(constraints, solution=inference.witness), f)


def bench(path, jmax, jmin, full_path):
    with open(path, "rb") as f:
        constraints, inference, min_core = pickle.load(f)
    search = CoreSearch(constraints, inference, min_core=min_core)
    if full_path:
        with open(full_path, "rb") as f:
            search.restrict(pickle.load(f).determined)
    for j in range(jmin, jmax + 1):
        start = time.perf_counter()
        per_cell = []
        found = 0
        for x in list(search.determined):
            t = time.perf_counter()
            r = search.at_most(x, j)
            per_cell.append((time.perf_counter() - t, x))
            found += r is not None
        total = time.perf_counter() - start
        per_cell.sort(reverse=True)
        top = ", ".join(f"{x}:{s:.2f}s/{len(search._progress[x].corrections)}" for s, x in per_cell[:5])
        print(f"j={j} {total:.2f}s found={found} cells={len(per_cell)} top[{top}]", flush=True)


def main():
    if sys.argv[1] == "dump":
        d, rho, seed = int(sys.argv[2]), float(sys.argv[3]), int(sys.argv[4])
        T = None if sys.argv[5] == "inf" else int(sys.argv[5])
        periodic = len(sys.argv) < 9 or sys.argv[8] == "periodic"
        dump(d, rho, seed, T, int(sys.argv[6]), sys.argv[7], periodic)
    elif sys.argv[1] == "full":
        full(sys.argv[2], sys.argv[3])
    else:
        args = sys.argv[2:] + [None] * 4
        bench(args[0], int(args[1]), int(args[2] or 3), args[3])


if __name__ == "__main__":
    main()
