import importlib.metadata
import secrets
import subprocess
import sys
import time
import traceback
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

import solver
from solver import CMax, solve

from .spec import Condition, SpecError, load_spec
from .store import append, document, read_log, summary, write_json, write_new_log

FORMAT = 2
PROGRESS_SECONDS = 10


def play_game(cond: Condition, seed: int) -> dict:
    """1ゲームを解き、{"result": ...} か {"error": ...} を返す。ワーカーのプロセスで動く。"""
    try:
        r = solve(cond.d, cond.L, cond.periodic, cond.rho, seed, cond.T)
    except Exception as e:
        return {"error": {"type": type(e).__name__, "message": str(e), "traceback": traceback.format_exc()}}
    c_max = r.c_max.value if isinstance(r.c_max, CMax) else r.c_max
    return {"result": {"c_max": c_max, "hardest": sorted(r.hardest), "alpha": r.alpha, "seconds": r.seconds}}


def solver_version() -> dict:
    repo = Path(solver.__file__).parent
    try:
        commit = _git(repo, "rev-parse", "HEAD")
        dirty = _git(repo, "status", "--porcelain", "--untracked-files=no") != ""
    except (OSError, subprocess.CalledProcessError):
        commit = dirty = None
    return {"version": importlib.metadata.version("solver"), "commit": commit, "dirty": dirty, "compat": solver.COMPAT}


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, encoding="utf-8", check=True)
    return out.stdout.strip()


def run(spec_path: Path, out_dir: Path, workers: int | None = None) -> None:
    """指定ファイルの実験を、out_dir の中で始めるか続きから再開し、全ゲームが終わったら完了版の JSON を書く。"""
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

    version = solver_version()
    pool = ProcessPoolExecutor(workers)
    try:
        with open(log_path, "a", encoding="utf-8", newline="\n") as log:
            futures = {pool.submit(play_game, cond, seed): (j, i, seed) for j, i, cond, seed in todo}
            next_print = time.monotonic() + PROGRESS_SECONDS
            for future in as_completed(futures):
                j, i, seed = futures[future]
                record = {"type": "game", "condition_index": j, "game_index": i, "seed": seed, "solver_version": version}
                record.update(future.result())
                append(log, record)
                games.append(record)
                if time.monotonic() >= next_print:
                    print(summary(header, games), flush=True)
                    next_print = time.monotonic() + PROGRESS_SECONDS
    except KeyboardInterrupt:
        pool.shutdown(wait=False, cancel_futures=True)
        print(f"\n中断した。終わったゲームは {log_path} にある。同じコマンドで再開できる", file=sys.stderr)
        raise SystemExit(130)
    pool.shutdown()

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
