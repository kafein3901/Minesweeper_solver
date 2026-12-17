import functools
import os
import signal
import sys
import time
import traceback
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, wait
from pathlib import Path

from solver import CMax, solve
from solver.version import info

from .prior import read_prior
from .progress import Durations, Progress, RunningGames, align_rows, game_row, watch
from .shared import Experiment, SharedRun
from .spec import Condition, SpecError, load_spec
from .store import condition_line, document, read_any, read_log, summary, write_json


def game_name(j: int, i: int) -> str:
    return f"[{j}] ゲーム {i}"


@functools.cache
def _solver_version() -> dict:
    return info()


def play_game(name: str, cond: Condition, seed: int) -> dict:
    """1ゲームを解き、{"solver_version": ..., "result": ...} か {"solver_version": ..., "error": ...} を返す。
    ワーカーのプロセスで動く。Windows ではワーカーを必要になってから起動し、そのときのファイルからソルバーを読むので、
    版はワーカーで求める。"""
    version = _solver_version()
    with watch(name) as report:
        try:
            r = solve(cond.d, cond.L, cond.periodic, cond.rho, seed, cond.T, report=report)
        except Exception as e:
            return {"solver_version": version, "error": {"type": type(e).__name__, "message": str(e), "traceback": traceback.format_exc()}}
    c_max = r.c_max.value if isinstance(r.c_max, CMax) else r.c_max
    return {"solver_version": version, "result": {"c_max": c_max, "hardest": sorted(r.hardest), "alpha": r.alpha, "seconds": r.seconds}}


def run(spec_path: Path, out_dir: Path, workers: int | None = None, priors: list[Path] = ()) -> None:
    """指定ファイルの実験を、out_dir の中で始めるか続きから再開し、全ゲームが終わったら完了版の JSON を書く。
    priors は bench/bench.py run の結果のファイルで、同じ条件のゲームの時間を残り時間の見積もりに使う。

    同じ実験を別のターミナルで実行していれば、それと分け合って解く。workers を渡したら、すべての実行を合わせて
    並列に解くゲームの数をそれにする。Ctrl+C を1回押すと新しいゲームを取らなくなり、実行中のゲームを解き終えたら終わる。
    """
    raw, entries = load_spec(spec_path)
    name = spec_path.stem
    exp = Experiment(out_dir / f"{name}.jsonl")
    if exp.done_path.resolve() == spec_path.resolve():
        raise SpecError(f"完了版の {exp.done_path} が指定ファイルと同じになる。--dir には指定ファイルと別のフォルダを渡す")
    out_dir.mkdir(parents=True, exist_ok=True)
    shared = SharedRun(exp, entries)
    state = shared.join(raw, name, workers)
    if state == "done":
        exp.remove_lock()
        print(f"{exp.done_path} があるので、実験 {name} は終わっている")
        return
    print(f"実験 {name} を{'始める' if state == 'new' else '再開する'}")
    print(summary(shared.header, shared.games), flush=True)
    durations = Durations()
    for path in priors:
        samples, line = read_prior(path, [cond for cond, _ in entries], info())
        print(line)
        for j, seconds in samples:
            durations.add(j, seconds)
    for g in shared.games:
        if "result" in g:
            durations.add(g["condition_index"], g["result"]["seconds"])

    seeds = {key: shared.header["seed_base"] * 2**32 + g for g, key in enumerate(shared.keys)}
    remaining = Counter(j for j, _ in shared.keys)
    remaining.subtract(j for j, _ in shared.finished)
    condition_of = {game_name(*key): key[0] for key in shared.keys}
    capacity = max(os.process_cpu_count() or 1, workers or 0)
    progress = Progress(name, len(shared.keys), {"エラー": sum("error" in g for g in shared.games)}, done=len(shared.games))
    with exp.locked():
        progress.estimate(durations.total(remaining, [], exp.read_workers()))
    live = RunningGames()
    pool = live.pool(capacity, ignore_interrupt=True)
    futures = {}
    interrupt = _Interrupt()

    def show(new: list[dict]) -> None:
        for g in new:
            progress.advance("エラー" if "error" in g else None)
            j = g["condition_index"]
            if "result" in g:
                durations.add(j, g["result"]["seconds"])
            remaining[j] -= 1
            if remaining[j] == 0:
                cond, n = entries[j]
                progress.log(f"完了 {condition_line(j, cond, n, shared.games)}")

    try:
        draining = False
        while True:
            if interrupt.draining and not draining:
                draining = True
                progress.log(f"新しいゲームを取らず、実行中の {len(futures)} ゲームが終わったら終了する。すぐ止めるにはもう一度 Ctrl+C")
            step = shared.step(claim=not draining, capacity=capacity - len(futures))
            if step.done:
                break
            show(step.new)
            for key in step.claimed:
                futures[pool.submit(play_game, game_name(*key), entries[key[0]][0], seeds[key])] = key
            if not futures:
                if draining:
                    break
                time.sleep(1)
            else:
                finished_now, _ = wait(futures, timeout=1, return_when=FIRST_COMPLETED)
                records = []
                for future in finished_now:
                    j, i = futures.pop(future)
                    live.remove(game_name(j, i))
                    record = {"type": "game", "condition_index": j, "game_index": i, "seed": seeds[j, i]}
                    record.update(future.result())
                    records.append(record)
                    error = record.get("error")
                    if error:
                        progress.log(f"!! エラー [{j}] ゲーム {i} {error['type']}: {error['message']}（traceback は {exp.log_path}）")
                if records:
                    show(shared.record(records))
            progress.note = f"実行中 {len(futures)}  全体 {len(futures) + step.others}/{step.workers}"
            if draining:
                progress.note += "  新しいゲームを取らない"
            now = time.time()
            shown = live.entries({game_name(*key) for key in futures.values()})
            ages = [(condition_of[name], now - started) for name, started, *_ in shown]
            progress.panel(align_rows([game_row(*entry, now, durations.left(*age)) for entry, age in zip(shown, ages)]))
            progress.estimate(durations.total(remaining - Counter(j for j, _ in ages), ages, step.workers))
            progress.refresh()
    except KeyboardInterrupt:
        for p in pool._processes.values():
            p.terminate()
        pool.shutdown(wait=False, cancel_futures=True)
        shared.release_all()
        progress.close()
        live.close()
        print(f"\n中断した。終わったゲームは {exp.log_path} にある。同じコマンドで再開できる", file=sys.stderr)
        raise SystemExit(130)
    finally:
        interrupt.restore()
    progress.close()
    pool.shutdown()
    live.close()

    if not step.done:
        print(f"新しいゲームを取らずに終了した。終わったゲームは {exp.log_path} にある。同じコマンドで再開できる")
        return
    exp.remove_lock()
    print(summary(*read_any(exp.done_path)))
    if step.completed:
        print(f"{exp.done_path} を書いた")
    else:
        print(f"{exp.done_path} をほかの実行が書いたので、実験 {name} は終わっている")


class _Interrupt:
    """run のあいだの Ctrl+C。1回目は draining を立て、2回目は KeyboardInterrupt を出す。"""

    def __init__(self) -> None:
        self.draining = False
        self._previous = signal.signal(signal.SIGINT, self._handle)

    def _handle(self, signum, frame) -> None:
        if self.draining:
            raise KeyboardInterrupt
        self.draining = True

    def restore(self) -> None:
        signal.signal(signal.SIGINT, self._previous)


def snapshot(log_path: Path) -> Path:
    header, games, _ = read_log(log_path)
    out = log_path.with_name(f"{header['name']}.provisional.json")
    write_json(out, document(header, games, provisional=True))
    return out
