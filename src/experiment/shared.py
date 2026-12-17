"""同じ実験を、複数のターミナルから同時に実行するための共有の状態。

out_dir の中に、<名前>.jsonl のほかに次のファイルを置く。

- <名前>.lock は空のファイルで、その先頭1バイトの排他ロックを実験のロックとする。共有のファイルを読んで書く処理は、
  すべてこのロックを持って行う。
- <名前>.claims/<j>-<i> は、条件 j のゲーム i を解いている実行が、解き終えるまで開いて排他ロックを持ち続けるファイル。
  実行のプロセスが死ぬと OS がロックを外すので、ロックを取れるファイルは死んだ実行の跡で、別の実行が引き継ぐ。
- <名前>.workers は、すべての実行を合わせて並列に解くゲームの数。なければ CPU の数とする。

ロックは Windows では msvcrt.locking、ほかでは fcntl.flock で取る。どちらも開いたファイルごとのロックなので、
同じプロセスが同じファイルを2回開いても、2つ目ではロックを取れない。
"""

import json
import os
import secrets
import shutil
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .spec import SpecError
from .store import append, document, read_log, write_json, write_new_log

FORMAT = 3
UPGRADABLE = 2  # ゲームの行の形が今と同じで、ヘッダの format を書き換えれば再開できる形式

if sys.platform == "win32":
    import msvcrt

    def _try_lock(f) -> bool:
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True

    def _unlock(f) -> None:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _try_lock(f) -> bool:
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True

    def _unlock(f) -> None:
        fcntl.flock(f.fileno(), fcntl.LOCK_UN)


class Experiment:
    """out_dir の中の、1つの実験のファイルの場所と、実験のロック。"""

    def __init__(self, log_path: Path) -> None:
        self.log_path = log_path
        self.done_path = log_path.with_suffix(".json")
        self.lock_path = log_path.with_suffix(".lock")
        self.claims_dir = log_path.with_suffix(".claims")
        self.workers_path = log_path.with_suffix(".workers")

    @contextmanager
    def locked(self):
        with open(self.lock_path, "a+b") as f:
            while not _try_lock(f):
                time.sleep(0.05)
            try:
                yield
            finally:
                _unlock(f)

    def read_workers(self) -> int:
        try:
            return int(self.workers_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return os.process_cpu_count() or 1

    def write_workers(self, n: int) -> None:
        tmp = self.workers_path.with_name(self.workers_path.name + ".tmp")
        tmp.write_text(f"{n}\n", encoding="utf-8")
        os.replace(tmp, self.workers_path)

    def claim_path(self, key: tuple[int, int]) -> Path:
        return self.claims_dir / f"{key[0]}-{key[1]}"

    def clean_up(self) -> None:
        """完了版を書いた後に、実行中にだけ使うファイルを消す。ロックのファイルは消さない（remove_lock）。"""
        self.log_path.unlink(missing_ok=True)
        shutil.rmtree(self.claims_dir, ignore_errors=True)
        self.workers_path.unlink(missing_ok=True)

    def remove_lock(self) -> None:
        """実験が終わった後、ロックのファイルを消す。Windows でほかの実行が開いているときは消せないので、残す。"""
        try:
            self.lock_path.unlink(missing_ok=True)
        except OSError:
            pass


def set_workers(log_path: Path, n: int) -> None:
    """実行中か中断中の実験の、すべての実行を合わせて並列に解くゲームの数を n にする。"""
    exp = Experiment(log_path)
    if not log_path.exists():
        raise SpecError(f"{log_path} がない。実行中か中断中の実験の .jsonl を渡す")
    with exp.locked():
        if exp.done_path.exists():
            raise SpecError(f"{exp.done_path} があるので、実験は終わっている")
        exp.write_workers(n)


@dataclass
class Step:
    """SharedRun.step の結果。"""

    new: list[dict] = field(default_factory=list)  # 前回から増えたゲームの行（ほかの実行の分も含む）
    claimed: list[tuple[int, int]] = field(default_factory=list)  # 新しく取ったゲーム
    others: int = 0  # ほかの実行が解いているゲームの数
    workers: int = 0  # すべての実行を合わせて並列に解くゲームの数
    done: bool = False  # 完了版がある
    completed: bool = False  # 完了版をこの実行が書いた


class SharedRun:
    """1つの実行から見た、共有の実験の状態。<名前>.jsonl を前回読んだところから読み足し、ゲームを取り、結果を書く。"""

    def __init__(self, exp: Experiment, entries) -> None:
        self.exp = exp
        self.keys = [(j, i) for j, (_, n) in enumerate(entries) for i in range(n)]  # 通し番号 g の順
        self.header: dict | None = None
        self.games: list[dict] = []
        self.finished: set[tuple[int, int]] = set()
        self.claims: dict[tuple[int, int], object] = {}  # この実行が取ったゲームと、ロックを持っているファイル
        self._offset = 0

    def join(self, raw: dict, name: str, workers: int | None) -> str:
        """実験を始めるか、途中の実験に加わる。"done"、"new"、"resume" のどれかを返す。"""
        exp = self.exp
        with exp.locked():
            if exp.done_path.exists():
                exp.clean_up()
                return "done"
            if exp.log_path.exists():
                header, games, _ = read_log(exp.log_path)
                if header["format"] not in (FORMAT, UPGRADABLE):
                    raise SpecError(f"{exp.log_path} は古い形式（format {header['format']}）のログなので再開できない。別の名前の実験として始め直す")
                if header["spec"] != raw:
                    raise SpecError(f"{exp.log_path} の指定が実験の指定ファイルと違う。指定を変えるときは別の名前の実験にする")
                if header["format"] == UPGRADABLE:
                    header["format"] = FORMAT
                    try:
                        write_new_log(exp.log_path, header, games)
                    except PermissionError:
                        raise SpecError(f"{exp.log_path} を format {FORMAT} に書き換えられない。古い版の実行が開いていれば、止めてから再開する") from None
                state = "resume"
            else:
                header = {
                    "type": "experiment",
                    "format": FORMAT,
                    "name": name,
                    "created": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "seed_base": secrets.randbits(64),
                    "spec": raw,
                }
                write_new_log(exp.log_path, header)
                state = "new"
            if workers is not None:
                exp.write_workers(workers)
            self._sync()
        return state

    def step(self, claim: bool, capacity: int) -> Step:
        """ログを読み足し、claim なら、空いている枠の数（capacity とすべての実行の枠の残りの小さいほう）だけゲームを取る。
        全ゲームが終わっていて完了版がなければ、完了版を書く。"""
        exp = self.exp
        with exp.locked():
            if exp.done_path.exists():
                return Step(done=True)
            new = self._sync()
            if len(self.finished) == len(self.keys):
                header, games, _ = read_log(exp.log_path)
                write_json(exp.done_path, document(header, games, provisional=False))
                exp.clean_up()
                return Step(new=new, done=True, completed=True)
            workers = exp.read_workers()
            others = self._others()
            free = min(workers - len(others) - len(self.claims), capacity) if claim else 0
            claimed = []
            if free > 0:
                exp.claims_dir.mkdir(exist_ok=True)
            for key in self.keys:
                if len(claimed) >= free:
                    break
                if key in self.finished or key in self.claims or key in others:
                    continue
                f = open(exp.claim_path(key), "a+b")
                if not _try_lock(f):
                    f.close()
                    continue
                self.claims[key] = f
                claimed.append(key)
        return Step(new=new, claimed=claimed, others=len(others), workers=workers)

    def record(self, records: list[dict]) -> list[dict]:
        """この実行が解き終えたゲームの行を書き、そのゲームを手放す。ログを読み足して、増えた行を返す。"""
        with self.exp.locked():
            with open(self.exp.log_path, "a", encoding="utf-8", newline="\n") as log:
                for record in records:
                    append(log, record)
            for record in records:
                self._release((record["condition_index"], record["game_index"]))
            return self._sync()

    def release_all(self) -> None:
        """この実行が取ったゲームを、解き終えないまま手放す。"""
        with self.exp.locked():
            for key in list(self.claims):
                self._release(key)

    def _release(self, key: tuple[int, int]) -> None:
        f = self.claims.pop(key)
        _unlock(f)
        f.close()
        self.exp.claim_path(key).unlink(missing_ok=True)

    def _others(self) -> set[tuple[int, int]]:
        """ほかの生きている実行が解いているゲーム。死んだ実行が残した、終わったゲームの印のファイルは消す。"""
        live = set()
        if not self.exp.claims_dir.exists():
            return live
        for path in self.exp.claims_dir.iterdir():
            j, _, i = path.name.partition("-")
            key = (int(j), int(i))
            if key in self.claims:
                continue
            with open(path, "a+b") as f:
                if not _try_lock(f):
                    live.add(key)
                    continue
                _unlock(f)
            if key in self.finished:
                path.unlink(missing_ok=True)
        return live

    def _sync(self) -> list[dict]:
        """ログを前回読んだところから読み、増えたゲームの行を返す。書き込みはすべて実験のロックの中で行うので、
        改行で終わらない最後の行は、書いている途中で死んだ実行の書きかけ。それはここで切り捨てる。"""
        with open(self.exp.log_path, "r+b") as f:
            f.seek(self._offset)
            data = f.read()
            end = data.rfind(b"\n") + 1
            if end < len(data):
                f.truncate(self._offset + end)
        self._offset += end
        lines = [json.loads(line) for line in data[:end].decode("utf-8").splitlines()]
        if self.header is None:
            self.header = lines.pop(0)
        for g in lines:
            self.finished.add((g["condition_index"], g["game_index"]))
        self.games += lines
        return lines
