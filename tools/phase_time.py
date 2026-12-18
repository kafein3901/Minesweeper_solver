"""1ゲームの段階に入った時刻を、関数を包まずに表示する。前後の比べに使う（関数ごとの時間は stage_time.py で測る）。

python phase_time.py d rho seed T [periodic|open]   T は整数か inf。PYTHONPATH の solver で解く

段階 (k, 名前) に初めて入るたびに、ゲームの開始からの秒を表示する。上限 j のコア探索が終わった時刻は、その次の段階に入った時刻。
"""
import sys
import time

from solver import solve


def main():
    d, rho, seed = int(sys.argv[1]), float(sys.argv[2]), int(sys.argv[3])
    T = None if sys.argv[4] == "inf" else int(sys.argv[4])
    periodic = len(sys.argv) < 6 or sys.argv[5] == "periodic"
    start = time.perf_counter()
    last = [None]

    def report(s):
        phase = (s.k, s.phase)
        if phase != last[0]:
            print("enter", round(time.perf_counter() - start, 1), s.k, s.phase, "opened", s.opened, flush=True)
            last[0] = phase

    r = solve(d, {2: 64, 3: 16, 4: 8}[d], periodic, rho, seed, T, report=report)
    print("result", r.c_max, "hardest", len(r.hardest), "alpha", r.alpha, "seconds", round(r.seconds, 2), flush=True)


if __name__ == "__main__":
    main()
