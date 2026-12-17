"""1ゲームの段階と関数ごとの実時間を time.perf_counter で測る。

python stage_time.py d rho seed T [periodic|open]   T は整数か inf。PYTHONPATH の solver で解く

段階に入るたびに経過秒を表示するので、打ち切ったときも止まった段階がわかる。最後に結果、段階ごとの時間、関数ごとの時間と呼び出し数を出す。
at_most[j] は上限 j の呼び出しで、その中のヒッティングセットの探索は at_most から _correction、_swap、_share を引いた残り。
包む分だけ遅くなるので、前後の比べには使わず、律速を探すのに使う。
"""
import sys
import time
from collections import defaultdict

import solver.core as core
import solver.driver as driver
from solver import solve

seconds = defaultdict(float)
calls = defaultdict(int)


def wrap(owner, name, label=None):
    f = getattr(owner, name)

    def timed(*args, **kwargs):
        start = time.perf_counter()
        try:
            return f(*args, **kwargs)
        finally:
            key = label(*args) if label else name
            seconds[key] += time.perf_counter() - start
            calls[key] += 1

    setattr(owner, name, timed)


def main():
    d, rho, seed = int(sys.argv[1]), float(sys.argv[2]), int(sys.argv[3])
    T = None if sys.argv[4] == "inf" else int(sys.argv[4])
    periodic = len(sys.argv) < 6 or sys.argv[5] == "periodic"
    wrap(core.CoreSearch, "at_most", lambda self, cell, bound: f"at_most[{bound}]")
    wrap(core.CoreSearch, "_correction")
    wrap(core.CoreSearch, "_share")
    wrap(core, "_swap")
    wrap(driver, "infer")
    wrap(driver, "pair_determined")
    start = time.perf_counter()
    phases = defaultdict(float)
    last = [start, None]

    def report(s):
        now = time.perf_counter()
        phase = (s.k, s.phase)
        if last[1] is not None:
            phases[last[1]] += now - last[0]
        if phase != last[1]:
            print("enter", round(now - start, 1), s.k, s.phase, "opened", s.opened, flush=True)
        last[0], last[1] = now, phase

    r = solve(d, {2: 64, 3: 16, 4: 8}[d], periodic, rho, seed, T, report=report)
    phases[last[1]] += time.perf_counter() - last[0]
    print("result", r.c_max, "hardest", len(r.hardest), "alpha", r.alpha, "seconds", round(r.seconds, 2))
    for phase, s in sorted(phases.items(), key=lambda kv: -kv[1])[:15]:
        print("phase", phase, round(s, 2))
    for key in sorted(seconds, key=lambda k: -seconds[k]):
        print("fn", key, round(seconds[key], 2), calls[key])


if __name__ == "__main__":
    main()
