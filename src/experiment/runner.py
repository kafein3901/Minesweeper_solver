import os
import secrets
import sys
import time
import traceback
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, wait
from datetime import datetime
from pathlib import Path

from solver import CMax, solve
from solver.version import info

from .prior import read_prior
from .progress import Durations, Progress, RunningGames, align_rows, game_row, watch
from .spec import Condition, SpecError, load_spec
from .store import append, condition_line, document, read_log, summary, write_json, write_new_log

FORMAT = 2


def game_name(j: int, i: int) -> str:
    return f"[{j}] ゲーム {i}"


def play_game(name: str, cond: Condition, seed: int) -> dict:
    """1ゲームを解き、{"result": ...} か {"error": ...} を返す。ワーカーのプロセスで動く。"""
    with watch(name) as report:
        try:
            r = solve(cond.d, cond.L, cond.periodic, cond.rho, seed, cond.T, report=report)
        except Exception as e:
            return {"error": {"type": type(e).__name__, "message": str(e), "traceback": traceback.format_exc()}}
    c_max = r.c_max.value if isinstance(r.c_max, CMax) else r.c_max
    return {"result": {"c_max": c_max, "hardest": sorted(r.hardest), "alpha": r.alpha, "seconds": r.seconds}}


def run(spec_path: Path, out_dir: Path, workers: int | None = None, priors: list[Path] = ()) -> None:
    """指定ファイルの実験を、out_dir の中で始めるか続きから再開し、全ゲームが終わったら完了版の JSON を書く。
    priors は bench/bench.py run の結果のファイルで、同じ条件のゲームの時間を残り時間の見積もりに使う。"""
    raw, entries = load_spec(spec_path)
    name = spec_path.stem
    done_path = out_dir / f"{name}.json"
    log_path = out_dir / f"{name}.jsonl"
    if done_path.resolve() == spec_path.resolve():
        raise SpecError(f"完了版の {done_path} が指定ファイルと同じになる。--dir には指定ファイルと別のフォルダを渡す")
    if done_path.exists():
        log_path.unlink(missing_ok=True)
        print(f"{done_path} があるので、実験 {name} は終わっている")
        return
    version = info()
    durations = Durations()
    for path in priors:
        samples, line = read_prior(path, [cond for cond, _ in entries], version)
        print(line)
        for j, seconds in samples:
            durations.add(j, seconds)

    if log_path.exists():
        header, games, end = read_log(log_path)
        if header["format"] != FORMAT:
            raise SpecError(f"{log_path} は古い形式（format {header['format']}）のログなので再開できない。別の名前の実験として始め直す")
        if header["spec"] != raw:
            raise SpecError(f"{log_path} の指定が {spec_path} と違う。指定を変えるときは別の名前の実験にする")
        if end < log_path.stat().st_size:
            with open(log_path, "r+b") as f:
                f.truncate(end)
        print(f"実験 {name} を再開する")
    else:
        out_dir.mkdir(parents=True, exist_ok=True)
        header = {
            "type": "experiment",
            "format": FORMAT,
            "name": name,
            "created": datetime.now().astimezone().isoformat(timespec="seconds"),
            "seed_base": secrets.randbits(64),
            "spec": raw,
        }
        write_new_log(log_path, header)
        games = []
        print(f"実験 {name} を始める")

    finished = {(g["condition_index"], g["game_index"]) for g in games}
    todo = []
    g = 0
    for j, (cond, n) in enumerate(entries):
        for i in range(n):
            if (j, i) not in finished:
                todo.append((j, i, cond, header["seed_base"] * 2**32 + g))
            g += 1
    print(summary(header, games), flush=True)

    remaining = Counter(j for j, *_ in todo)
    condition_of = {game_name(j, i): j for j, i, *_ in todo}
    for g in games:
        if "result" in g:
            durations.add(g["condition_index"], g["result"]["seconds"])
    cpus = workers or os.process_cpu_count() or 1
    total = sum(n for _, n in entries)
    progress = Progress(name, total, {"エラー": sum("error" in g for g in games)}, done=len(games))
    progress.estimate(durations.total(remaining, [], cpus))
    live = RunningGames()
    pool = live.pool(workers)
    try:
        with open(log_path, "a", encoding="utf-8", newline="\n") as log:
            futures = {pool.submit(play_game, game_name(j, i), cond, seed): (j, i, seed) for j, i, cond, seed in todo}
            running = set(futures)
            while running:
                finished_now, running = wait(running, timeout=1, return_when=FIRST_COMPLETED)
                for future in finished_now:
                    j, i, seed = futures[future]
                    live.remove(game_name(j, i))
                    record = {"type": "game", "condition_index": j, "game_index": i, "seed": seed, "solver_version": version}
                    record.update(future.result())
                    append(log, record)
                    games.append(record)
                    if "result" in record:
                        durations.add(j, record["result"]["seconds"])
                    error = record.get("error")
                    progress.advance("エラー" if error else None)
                    if error:
                        progress.log(f"!! エラー [{j}] ゲーム {i} {error['type']}: {error['message']}（traceback は {log_path}）")
                    remaining[j] -= 1
                    if remaining[j] == 0:
                        cond, n = entries[j]
                        progress.log(f"完了 {condition_line(j, cond, n, games)}")
                now = time.time()
                shown = live.entries()
                ages = [(condition_of[name], now - started) for name, started, *_ in shown]
                progress.panel(align_rows([game_row(*entry, now, durations.left(*age)) for entry, age in zip(shown, ages)]))
                progress.estimate(durations.total(remaining - Counter(j for j, _ in ages), ages, cpus))
                progress.refresh()
    except KeyboardInterrupt:
        pool.shutdown(wait=False, cancel_futures=True)
        progress.close()
        live.close()
        print(f"\n中断した。終わったゲームは {log_path} にある。同じコマンドで再開できる", file=sys.stderr)
        raise SystemExit(130)
    progress.close()
    pool.shutdown()
    live.close()

    print(summary(header, games))
    header, games, _ = read_log(log_path)
    write_json(done_path, document(header, games, provisional=False))
    log_path.unlink()
    print(f"{done_path} を書いた")


def snapshot(log_path: Path) -> Path:
    header, games, _ = read_log(log_path)
    out = log_path.with_name(f"{header['name']}.provisional.json")
    write_json(out, document(header, games, provisional=True))
    return out
