"""ソルバーの速度を、版のあいだで比べられる決まった設定の組（スイート）で測る。性能の確認はすべてこのプログラムで行う。

    python bench/bench.py run --suite quick
    python bench/bench.py run --suite full --workers 5 --out bench/out/full.json
    python bench/bench.py compare bench/out/0.2.0+18eac0e-quick.json bench/out/0.2.1+1234567-quick.json
    python bench/bench.py profile 4 1 0 0.06 4

run はスイートの全設定を、設定ごとに seed 0 から決まった数だけ解き、1ゲームの計算時間（Result.seconds、盤面生成を除く）を
集計する。スイートの中身は SUITES にある。quick は 2D L=64、3D L=16（端ありと周期境界）、4D L=8（端あり）、
full は quick に 4D L=8 周期境界を足したもの。どれも T=4 で、密度は次元ごとに DENSITIES の2つ。
--dims、--rho、--T、--boundary、--games を使うと、その場で決めた設定で測り、スイート名は custom になる。

各ゲームは別プロセスで解き、設定ごとの1ゲームの打ち切り秒数を超えたゲームは打ち切りとして記録する。
1設定の計算時間の合計が --config-budget 秒を超えたら、その設定の残りのゲームは飛ばす。
測定全体の経過時間が --wall-budget 秒を超えたら、実行中のゲームを打ち切り、残りを飛ばして終える。
結果は必ず JSON に書く。--out を省くと bench/out/<版番号>+<コミット7桁>[.dirty]-<スイート名>.json に書く。

実行中は、状態行に、終わったゲーム数と割合、経過時間、エラー・打ち切り・飛ばしの数を出し続け、その下に実行中のゲームを
1行ずつ、経過時間の長い順に出す。ゲームの行には、経過時間、開けたマスと見つけた地雷の数、今作っている R_k と計算の段階（伝播、ペア、
コア探索 j=上限、完全推論。R_∞ を求めているあいだは R_∞ だけ）をこの順に、行のあいだで項目の桁を揃えて出す。
段階と盤面が 10 秒以上変わらなければ、行の最後に「変化なし」とその時間も出す。
完全推論とコア探索のあいだは、段階の後ろに 調べた数/全体（完全推論では解を探した回数と、それにこれから探す回数の上限を足した数、
コア探索では上限 j で調べた候補のマスの数と候補の総数）を出し、1回以上調べていれば、1回あたりの平均の時間で見積もった
この段階の残り（最悪時間ではない）を「この段階 約」として出す。
変化なしの時間が経過時間とともに伸び続けるゲームは、1つの重い計算の中にいる。ときどき 0 に戻るゲームは少しずつ進んでいる。
状態行の上には、エラー、打ち切り、飛ばしが起きたときと、設定の全ゲームが終わったとき（解けた数と時間の中央値・平均・最大）に
1行ずつ出す。ANSI のカーソル移動を使えない端末では、ゲームの行は出さず、状態行だけを出す。出力をファイルに送ったときは、
状態行とゲームの行を 60 秒ごとに出す。終わると設定ごとの集計を表で出す。
-v を付けると、1ゲームごとの結果も出す。

compare は2つの結果ファイルを、両方にある設定ごとに、両方で解き終えた seed だけで比べる。互換番号、計測機、
スイートが違えば警告する。互換番号が同じなのに同じ seed の C_max が違えば、正しさが変わった疑いがあるので
警告して終了コード 1 で終わる。

profile は1ゲームを cProfile 付きで解いて上位の関数を表示する。引数は 次元 周期境界(1/0) seed 密度 T(数か inf)。
"""

import argparse
import cProfile
import json
import math
import os
import platform
import pstats
import statistics
import sys
import time
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from pathlib import Path

from experiment.progress import Progress, RunningGames, display_width, watch
from solver import CMax, solve
from solver.version import info

FORMAT = 1
OUT_DIR = Path(__file__).parent / "out"
SHAPES = {2: 64, 3: 16, 4: 8}
DENSITIES = {2: (0.16, 0.20), 3: (0.16, 0.20), 4: (0.06, 0.08)}
LABELS = {"error": "エラー", "timeout": "打ち切り", "skipped": "飛ばし"}  # 解けなかったゲームの記録のキーと、表示での呼び名


@dataclass(frozen=True)
class Spec:
    d: int
    L: int
    periodic: bool
    rho: float
    T: int | None
    games: int
    game_timeout: float

    @property
    def name(self):
        return f"{self.d}D L={self.L} {'periodic' if self.periodic else 'open'} rho={self.rho} T={self.T or 'inf'}"


def grid(d, boundaries, games, game_timeout, T=4):
    return [Spec(d, SHAPES[d], periodic, rho, T, games, game_timeout) for periodic in boundaries for rho in DENSITIES[d]]


QUICK = grid(2, (False, True), 100, 600) + grid(3, (False, True), 20, 600) + grid(4, (False,), 10, 600)
SUITES = {
    "quick": {"configs": QUICK, "config_budget": 600, "wall_budget": 3600},
    "full": {"configs": QUICK + grid(4, (True,), 5, 1800), "config_budget": 9000, "wall_budget": 14400},
}


def run_game(name, d, L, periodic, rho, seed, T):
    with watch(name) as report:
        try:
            r = solve(d, L, periodic, rho, seed, T, report=report)
        except Exception as e:  # 1ゲームの失敗で測定全体を止めず、失敗として数える
            return {"seed": seed, "error": repr(e)}
    kind = r.c_max.value if isinstance(r.c_max, CMax) else r.c_max
    return {"seed": seed, "c_max": kind, "alpha": r.alpha, "seconds": r.seconds}


@dataclass
class Config:
    spec: Spec
    games: list[dict] = field(default_factory=list)  # seed ごとの結果。解けたもの、error、timeout、skipped のどれか

    def summary(self):
        done = [g for g in self.games if "seconds" in g]
        secs = sorted(g["seconds"] for g in done)
        wins = sum(isinstance(g["c_max"], int) or g["c_max"] == "over_T" for g in done)
        return {
            "config": self.spec.name,
            "games": len(done),
            "errors": sum("error" in g for g in self.games),
            "timeouts": sum("timeout" in g for g in self.games),
            "skipped": sum("skipped" in g for g in self.games),
            "wins": wins,
            "stuck": sum(g["c_max"] == "infinite" for g in done),
            "over_T": sum(g["c_max"] == "over_T" for g in done),
            "c_max": sorted({str(g["c_max"]) for g in done}),
            "median_s": statistics.median(secs) if secs else None,
            "min_s": secs[0] if secs else None,
            "max_s": secs[-1] if secs else None,
            "mean_s": statistics.fmean(secs) if secs else None,
        }

    def finished_line(self):
        s = self.summary()
        parts = [s["config"], f"解けた {s['games']}/{self.spec.games}"]
        if s["games"]:
            parts += [f"中央値 {s['median_s']:.3f}s", f"平均 {s['mean_s']:.3f}s", f"最大 {s['max_s']:.3f}s"]
        for key, label in LABELS.items():
            n = sum(key in g for g in self.games)
            if n:
                parts.append(f"{label} {n}")
        return "  ".join(parts)


def game_name(c, seed):
    return f"{c.spec.name} seed {seed}"


def run(name, configs, workers, config_budget, wall_budget, verbose=False):
    """wall_budget 秒を過ぎたら、実行中のゲームを打ち切りとして数え、残りは飛ばして終える。"""
    t0 = time.perf_counter()
    jobs = [(c, seed) for c in configs for seed in range(c.spec.games)]
    progress = Progress(name, len(jobs), dict.fromkeys(LABELS.values(), 0))

    def record(c, g):
        c.games.append(g)
        progress.advance(next((label for key, label in LABELS.items() if key in g), None))
        if verbose:
            progress.log(f"{c.spec.name} {g}")
        if len(c.games) == c.spec.games:
            progress.log(f"完了 {c.finished_line()}")

    live = RunningGames()
    pool = live.pool(workers)
    started = {}
    pending = {}
    queue = list(jobs)
    spent = {id(c): 0.0 for c in configs}
    try:
        while queue or pending:
            while queue and len(pending) < workers:
                c, seed = queue.pop(0)
                if spent[id(c)] > config_budget:
                    if not any("skipped" in g for g in c.games):
                        waiting = 1 + sum(q is c for q, _ in queue)
                        progress.log(f"!! 予算超過 {c.spec.name}（計算時間 {spent[id(c)]:.1f}s > {config_budget:g}s）。まだ始めていない {waiting} ゲームを飛ばす")
                    record(c, {"seed": seed, "skipped": True})
                    continue
                s = c.spec
                f = pool.submit(run_game, game_name(c, seed), s.d, s.L, s.periodic, s.rho, seed, s.T)
                pending[f] = (c, seed)
                started[f] = time.perf_counter()
            time.sleep(0.05)
            progress.panel(live.lines({game_name(c, seed) for c, seed in pending.values()}))
            progress.refresh()
            for f in [f for f in pending if f.done()]:
                c, seed = pending.pop(f)
                live.remove(game_name(c, seed))
                g = f.result()
                spent[id(c)] += g.get("seconds", 0.0)
                if "error" in g:
                    progress.log(f"!! エラー {c.spec.name} seed {seed} {g['error']}")
                record(c, g)
            if time.perf_counter() - t0 > wall_budget:
                progress.log(f"!! 全体の経過時間が {wall_budget:g}s を超えたので、実行中のゲームを打ち切り、残りを飛ばす")
                for f, (c, seed) in pending.items():
                    g = {"seed": seed, "timeout": round(time.perf_counter() - started[f])}
                    progress.log(f"!! 打ち切り {c.spec.name} seed {seed}（{g['timeout']}s）")
                    record(c, g)
                for c in configs:
                    seeds = [seed for q, seed in queue if q is c]
                    if seeds:
                        progress.log(f"!! 飛ばし {c.spec.name} の残り {len(seeds)} ゲーム")
                    for seed in seeds:
                        record(c, {"seed": seed, "skipped": True})
                queue.clear()
                pending.clear()
                for p in pool._processes.values():
                    p.terminate()
                break
            late = [f for f in pending if time.perf_counter() - started[f] > pending[f][0].spec.game_timeout]
            if late:
                for f in late:
                    c, seed = pending.pop(f)
                    live.remove(game_name(c, seed))
                    spent[id(c)] += c.spec.game_timeout
                    progress.log(f"!! 打ち切り {c.spec.name} seed {seed}（{c.spec.game_timeout:g}s）")
                    record(c, {"seed": seed, "timeout": c.spec.game_timeout})
                for f in pending:
                    queue.insert(0, pending[f])
                    live.remove(game_name(*pending[f]))
                pending.clear()
                for p in pool._processes.values():
                    p.terminate()
                pool.shutdown(wait=False, cancel_futures=True)
                pool = live.pool(workers)
    finally:
        progress.close()
        pool.shutdown(cancel_futures=True)
        live.close()


def summary_table(configs):
    """設定ごとの集計を、列の表示幅をそろえた表の行にする。設定の列は左寄せ、ほかは右寄せ。"""
    rows = [("設定", "解けた", "勝ち", "行き詰まり", "over_T", "エラー", "打ち切り", "飛ばし", "中央値 s", "平均 s", "最大 s")]
    for c in configs:
        s = c.summary()
        counts = (s["wins"], s["stuck"], s["over_T"], s["errors"], s["timeouts"], s["skipped"])
        secs = ("-" if s[k] is None else f"{s[k]:.3f}" for k in ("median_s", "mean_s", "max_s"))
        rows.append((s["config"], f"{s['games']}/{c.spec.games}", *map(str, counts), *secs))
    widths = [max(display_width(r[k]) for r in rows) for k in range(len(rows[0]))]
    lines = []
    for r in rows:
        cells = [(x, " " * (w - display_width(x))) for x, w in zip(r, widths)]
        lines.append("  ".join(x + space if k == 0 else space + x for k, (x, space) in enumerate(cells)))
    return lines


def custom_suite(args):
    Ts = [None if t == "inf" else int(t) for t in (args.T or ["4"])]
    boundaries = {"open": (False,), "periodic": (True,), "both": (False, True)}[args.boundary or "both"]
    configs = [
        Spec(d, SHAPES[d], periodic, rho, T, args.games or 3, 600)
        for d in (args.dims or [2, 3, 4])
        for periodic in boundaries
        for rho in (args.rho or DENSITIES[d])
        for T in Ts
    ]
    return {"configs": configs, "config_budget": 600, "wall_budget": 1800}


def default_out(version, suite_name):
    commit = version["commit"][:7] if version["commit"] else "nocommit"
    mark = {False: "", True: ".dirty", None: ".unknown"}[version["dirty"]]
    return OUT_DIR / f"{version['version']}+{commit}{mark}-{suite_name}.json"


def cmd_run(args):
    custom = any(x is not None for x in (args.dims, args.rho, args.T, args.boundary, args.games))
    if custom == (args.suite is not None):
        sys.exit("--suite か、--dims・--rho・--T・--boundary・--games のどちらか一方を指定する")
    name = "custom" if custom else args.suite
    suite = custom_suite(args) if custom else SUITES[name]
    specs = suite["configs"]
    if args.game_timeout is not None:
        specs = [replace(s, game_timeout=args.game_timeout) for s in specs]
    config_budget = args.config_budget if args.config_budget is not None else suite["config_budget"]
    wall_budget = args.wall_budget if args.wall_budget is not None else suite["wall_budget"]
    version = info()
    out = args.out or default_out(version, name)

    configs = [Config(s) for s in specs]
    started = datetime.now().astimezone().isoformat(timespec="seconds")
    t0 = time.perf_counter()
    run(name, configs, args.workers, config_budget, wall_budget, args.verbose)
    wall = time.perf_counter() - t0
    summaries = [c.summary() for c in configs]
    for line in summary_table(configs):
        print(line)
    print(f"wall {wall:.0f}s with {args.workers} workers")

    data = {
        "format": FORMAT,
        "solver_version": version,
        "machine": {
            "platform": platform.platform(),
            "processor": platform.processor(),
            "cpu_count": os.cpu_count(),
            "python": platform.python_version(),
        },
        "suite": {
            "name": name,
            "configs": [asdict(s) for s in specs],
            "config_budget": config_budget,
            "wall_budget": wall_budget,
        },
        "workers": args.workers,
        "started": started,
        "finished": datetime.now().astimezone().isoformat(timespec="seconds"),
        "wall_s": wall,
        "summaries": summaries,
        "games": {c.spec.name: c.games for c in configs},
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{out} に書いた")


def load(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("format") != FORMAT:
        sys.exit(f"{path} は bench.py run の format {FORMAT} の出力ではない。改名前の bench_speed.py の出力は比べられない")
    return data


def label(data):
    v = data["solver_version"]
    return f"{default_out(v, data['suite']['name']).stem}（compat {v['compat']}、{data['started']}）"


def geomean(xs):
    return math.exp(statistics.fmean(math.log(x) for x in xs))


def cmd_compare(args):
    a, b = load(args.a), load(args.b)
    print(f"A: {label(a)}")
    print(f"B: {label(b)}")
    same_compat = a["solver_version"]["compat"] == b["solver_version"]["compat"]
    warnings = []
    if not same_compat:
        warnings.append("互換番号が違う。出力が違うソルバーどうしなので、同じ計算量を比べているとは限らない")
    if a["machine"] != b["machine"]:
        warnings.append(f"計測機が違う。時間の比は機械の差を含む\n    A {a['machine']}\n    B {b['machine']}")
    if a["suite"]["name"] != b["suite"]["name"]:
        warnings.append(f"スイートが違う（A {a['suite']['name']}、B {b['suite']['name']}）")
    elif a["suite"] != b["suite"]:
        warnings.append("スイート名は同じだが、設定か打ち切り秒数か予算が違う")
    if a["workers"] != b["workers"]:
        warnings.append(f"並行数が違う（A {a['workers']}、B {b['workers']}）")

    rows, mismatches = [], []
    for name, games_a in a["games"].items():
        if name not in b["games"]:
            continue
        done_a = {g["seed"]: g for g in games_a if "seconds" in g}
        done_b = {g["seed"]: g for g in b["games"][name] if "seconds" in g}
        seeds = sorted(done_a.keys() & done_b.keys())
        if same_compat:
            mismatches += [(name, s, done_a[s]["c_max"], done_b[s]["c_max"]) for s in seeds if done_a[s]["c_max"] != done_b[s]["c_max"]]
        if not seeds:
            rows.append((name, 0, None, None, None, len(done_a), len(done_b)))
            continue
        med_a = statistics.median(done_a[s]["seconds"] for s in seeds)
        med_b = statistics.median(done_b[s]["seconds"] for s in seeds)
        ratio = geomean(done_b[s]["seconds"] / done_a[s]["seconds"] for s in seeds)
        rows.append((name, len(seeds), med_a, med_b, ratio, len(done_a) - len(seeds), len(done_b) - len(seeds)))
    for name, seed, ca, cb in mismatches:
        warnings.append(f"互換番号が同じなのに C_max が違う: {name} seed {seed}（A {ca}、B {cb}）")

    for w in warnings:
        print(f"!! 警告: {w}")
    print()
    print(f"{'設定':<36} {'n':>3} {'A 中央値 s':>11} {'B 中央値 s':>11} {'B/A':>7}  片方だけ解けた seed 数 A/B")
    for name, n, med_a, med_b, ratio, only_a, only_b in rows:
        if n == 0:
            print(f"{name:<36} {0:>3} {'-':>11} {'-':>11} {'-':>7}  {only_a}/{only_b}")
        else:
            print(f"{name:<36} {n:>3} {med_a:>11.3f} {med_b:>11.3f} {ratio:>7.3f}  {only_a}/{only_b}")
    ratios = [r[4] for r in rows if r[4] is not None]
    if ratios:
        print(f"\n全体の B/A（設定ごとの B/A の幾何平均、{len(ratios)} 設定）: {geomean(ratios):.3f}")
    print("B/A は同じ seed の時間の比 B/A の幾何平均。1 より小さければ B が速い")
    return 1 if mismatches else 0


def cmd_profile(args):
    prof = cProfile.Profile()
    prof.enable()
    r = solve(args.d, SHAPES[args.d], args.periodic == "1", args.rho, args.seed, None if args.T == "inf" else int(args.T))
    prof.disable()
    print(r.c_max, f"{r.seconds:.2f}s")
    pstats.Stats(prof).sort_stats("tottime").print_stats(15)
    pstats.Stats(prof).sort_stats("cumulative").print_stats(15)


def main():
    ap = argparse.ArgumentParser(description="ソルバーの速度を決まったスイートで測り、版のあいだで比べる")
    sub = ap.add_subparsers(dest="command", required=True)

    r = sub.add_parser("run", help="スイートを測って JSON に書く")
    r.add_argument("--suite", choices=sorted(SUITES))
    r.add_argument("--workers", type=int, default=5)
    r.add_argument("--out", type=Path)
    r.add_argument("--dims", type=int, nargs="+", choices=sorted(SHAPES))
    r.add_argument("--rho", type=float, nargs="+", help="全ての次元で使う密度（省略時は次元ごとの既定値）")
    r.add_argument("--T", nargs="+", help="数か inf（省略時は 4）")
    r.add_argument("--boundary", choices=["open", "periodic", "both"])
    r.add_argument("--games", type=int, help="1設定のゲーム数（省略時は 3）")
    r.add_argument("--game-timeout", type=float, help="全設定の1ゲームの打ち切り秒数を、この値に置き換える")
    r.add_argument("--config-budget", type=float, help="1設定で使う計算時間の合計の上限（秒）")
    r.add_argument("--wall-budget", type=float, help="測定全体の経過時間の上限（秒）")
    r.add_argument("-v", "--verbose", action="store_true", help="1ゲームごとの結果も表示する")
    r.set_defaults(func=cmd_run)

    c = sub.add_parser("compare", help="2つの結果ファイルの時間を、同じ seed どうしで比べる")
    c.add_argument("a", type=Path)
    c.add_argument("b", type=Path)
    c.set_defaults(func=cmd_compare)

    p = sub.add_parser("profile", help="1ゲームを cProfile 付きで解く")
    p.add_argument("d", type=int, choices=sorted(SHAPES))
    p.add_argument("periodic", choices=["0", "1"])
    p.add_argument("seed", type=int)
    p.add_argument("rho", type=float)
    p.add_argument("T")
    p.set_defaults(func=cmd_profile)

    args = ap.parse_args()
    sys.exit(args.func(args))


if __name__ == "__main__":
    main()
