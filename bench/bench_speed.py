"""総マス数4096の盤面（64^2, 16^3, 8^4）を解き、1ゲームの計算時間（Result.seconds、盤面生成を除く）を集計する。

    python bench/bench_speed.py --games 10 --workers 5 --out bench/out/run.json
    python bench/bench_speed.py --profile 4 8 1 0.07 4

各ゲームは別プロセスで解き、--game-timeout 秒を超えたゲームは打ち切って「打ち切り」として数える。
--profile は1ゲームを cProfile 付きで解いて上位の関数を表示する。この時間は集計に使わない。
"""

import argparse
import cProfile
import json
import pstats
import statistics
import time
from concurrent.futures import ProcessPoolExecutor, TimeoutError
from dataclasses import dataclass, field
from pathlib import Path

from solver import CMax, solve

SHAPES = {2: 64, 3: 16, 4: 8}
DENSITIES = {2: (0.16, 0.20), 3: (0.16, 0.20), 4: (0.06, 0.08)}


def run_game(d, periodic, rho, seed, T):
    try:
        r = solve(d, SHAPES[d], periodic, rho, seed, T)
    except Exception as e:  # 1ゲームの失敗で測定全体を止めず、失敗として数える
        return {"seed": seed, "error": repr(e)}
    kind = r.c_max.value if isinstance(r.c_max, CMax) else r.c_max
    return {"seed": seed, "c_max": kind, "alpha": r.alpha, "seconds": r.seconds}


@dataclass
class Config:
    d: int
    periodic: bool
    rho: float
    T: int | None
    games: list[dict] = field(default_factory=list)
    timeouts: int = 0
    skipped: int = 0

    @property
    def name(self):
        return f"{self.d}D L={SHAPES[self.d]} {'periodic' if self.periodic else 'open'} rho={self.rho} T={self.T or 'inf'}"

    def summary(self):
        done = [g for g in self.games if "seconds" in g]
        secs = sorted(g["seconds"] for g in done)
        wins = sum(isinstance(g["c_max"], int) or g["c_max"] == "over_T" for g in done)
        return {
            "config": self.name,
            "games": len(done),
            "errors": sum("error" in g for g in self.games),
            "timeouts": self.timeouts,
            "skipped": self.skipped,
            "wins": wins,
            "stuck": sum(g["c_max"] == "infinite" for g in done),
            "over_T": sum(g["c_max"] == "over_T" for g in done),
            "c_max": sorted({str(g["c_max"]) for g in done}),
            "median_s": statistics.median(secs) if secs else None,
            "min_s": secs[0] if secs else None,
            "max_s": secs[-1] if secs else None,
            "mean_s": statistics.fmean(secs) if secs else None,
        }


def run(configs, games, workers, game_timeout, config_budget, wall_budget):
    """wall_budget 秒を過ぎたら、実行中のゲームを打ち切りとして数え、残りは飛ばして終える。"""
    t0 = time.perf_counter()
    jobs = [(c, seed) for c in configs for seed in range(games)]
    pool = ProcessPoolExecutor(workers)
    started = {}
    pending = {}
    queue = list(jobs)
    spent = {id(c): 0.0 for c in configs}
    try:
        while queue or pending:
            while queue and len(pending) < workers:
                c, seed = queue.pop(0)
                if spent[id(c)] > config_budget:
                    c.skipped += 1
                    continue
                f = pool.submit(run_game, c.d, c.periodic, c.rho, seed, c.T)
                pending[f] = (c, seed)
                started[f] = time.perf_counter()
            time.sleep(0.05)
            for f in [f for f in pending if f.done()]:
                c, seed = pending.pop(f)
                g = f.result()
                c.games.append(g)
                spent[id(c)] += g.get("seconds", 0.0)
                print(c.name, g, flush=True)
            if time.perf_counter() - t0 > wall_budget:
                for f in pending:
                    c, seed = pending[f]
                    c.timeouts += 1
                    print(c.name, {"seed": seed, "timeout": round(time.perf_counter() - started[f])}, flush=True)
                for c, seed in queue:
                    c.skipped += 1
                queue.clear()
                pending.clear()
                for p in pool._processes.values():
                    p.terminate()
                break
            late = [f for f in pending if time.perf_counter() - started[f] > game_timeout]
            if late:
                for f in late:
                    c, seed = pending.pop(f)
                    c.timeouts += 1
                    spent[id(c)] += game_timeout
                    print(c.name, {"seed": seed, "timeout": game_timeout}, flush=True)
                for f in pending:
                    queue.insert(0, pending[f])
                pending.clear()
                for p in pool._processes.values():
                    p.terminate()
                pool.shutdown(wait=False, cancel_futures=True)
                pool = ProcessPoolExecutor(workers)
    finally:
        pool.shutdown(cancel_futures=True)


def profile(d, periodic, rho, T, seed=0):
    prof = cProfile.Profile()
    prof.enable()
    r = solve(d, SHAPES[d], periodic, rho, seed, T)
    prof.disable()
    print(r.c_max, f"{r.seconds:.2f}s")
    pstats.Stats(prof).sort_stats("tottime").print_stats(15)
    pstats.Stats(prof).sort_stats("cumulative").print_stats(15)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--games", type=int, default=8)
    ap.add_argument("--workers", type=int, default=5)
    ap.add_argument("--dims", type=int, nargs="+", default=[2, 3, 4])
    ap.add_argument("--rho", type=float, nargs="+", help="全ての次元で使う密度（省略時は次元ごとの既定値）")
    ap.add_argument("--T", nargs="+", default=["4", "inf"])
    ap.add_argument("--boundary", choices=["open", "periodic", "both"], default="both")
    ap.add_argument("--game-timeout", type=float, default=600.0)
    ap.add_argument("--config-budget", type=float, default=600.0, help="1設定で使う計算時間の合計の上限（秒）")
    ap.add_argument("--wall-budget", type=float, default=1800.0, help="測定全体の経過時間の上限（秒）")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--profile", nargs=5, metavar=("D", "PERIODIC", "SEED", "RHO", "T"))
    args = ap.parse_args()
    if args.profile:
        d, periodic, seed, rho, T = args.profile
        profile(int(d), periodic == "1", float(rho), None if T == "inf" else int(T), int(seed))
        return
    Ts = [None if t == "inf" else int(t) for t in args.T]
    configs = [
        Config(d, periodic, rho, T)
        for d in args.dims
        for periodic in {"open": (False,), "periodic": (True,), "both": (False, True)}[args.boundary]
        for rho in (args.rho or DENSITIES[d])
        for T in Ts
    ]
    t0 = time.perf_counter()
    run(configs, args.games, args.workers, args.game_timeout, args.config_budget, args.wall_budget)
    wall = time.perf_counter() - t0
    summaries = [c.summary() for c in configs]
    for s in summaries:
        print(json.dumps(s, ensure_ascii=False))
    print(f"wall {wall:.0f}s with {args.workers} workers")
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        data = {"wall_s": wall, "workers": args.workers, "summaries": summaries, "games": {c.name: c.games for c in configs}}
        args.out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
