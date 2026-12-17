"""実行中の進み具合の表示。python -m experiment run と bench/bench.py run が使う。"""

import math
import shutil
import sys
import threading
import time
import unicodedata
from bisect import bisect_right, insort
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from datetime import timedelta
from multiprocessing import Manager

REDRAW_SECONDS = 0.2
SHARE_SECONDS = 0.5  # ワーカーが共有の表に書く間隔と、親が表を写す間隔
STALL_SECONDS = 10  # 盤面が変わらない時間がこれ以上になったら、欄に出す


def display_width(text: str) -> int:
    """端末での表示幅。全角の文字（East Asian Width が W か F）を2桁、ほかを1桁と数える。"""
    return sum(2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in text)


def _clip(text: str, width: int) -> str:
    """表示幅が width を超えないように text の後ろを切る。∞ などの East Asian Width が A の文字は、
    日本語のフォントの conhost で2桁になるので、2桁と数える。"""
    used = 0
    for i, c in enumerate(text):
        used += 2 if unicodedata.east_asian_width(c) in ("W", "F", "A") else 1
        if used > width:
            return text[:i]
    return text


class Durations:
    """条件ごとの、終わったゲームの計算時間（秒）。これを標本にして残り時間を見積もる。"""

    def __init__(self) -> None:
        self._seconds: dict[int, list[float]] = defaultdict(list)  # 条件の番号 → 昇順の秒数

    def add(self, j: int, seconds: float) -> None:
        insort(self._seconds[j], seconds)

    def left(self, j: int, elapsed: float) -> float | None:
        """条件 j で elapsed 秒たった実行中のゲームの残り。標本のうち elapsed より長いゲームについての、
        その時間 − elapsed の平均。そういうゲームがなければ None。"""
        s = self._seconds[j]
        longer = s[bisect_right(s, elapsed):]
        return sum(longer) / len(longer) - elapsed if longer else None

    def total(self, waiting: Counter, running: list[tuple[int, float]], workers: int) -> tuple[float | None, bool]:
        """全体の残りの秒数と、それが下限か。waiting は条件ごとのまだ始まっていないゲームの数、
        running は実行中のゲームの (条件の番号, 経過秒数) の列。

        (始まっていないゲームの見込み時間（その条件の平均）の和 + 実行中のゲームの残りの和) ÷ workers と、
        実行中のゲームの残りの最大値の大きい方を返す。見積もれないゲームがあれば、見積もれた分だけで計算して下限とする。
        どのゲームも見積もれなければ (None, False)。"""
        work = longest = 0.0
        known = unknown = 0
        for j, n in waiting.items():
            s = self._seconds[j]
            if s:
                work += n * sum(s) / len(s)
                known += n
            else:
                unknown += n
        for j, elapsed in running:
            left = self.left(j, elapsed)
            if left is None:
                unknown += 1
            else:
                work += left
                longest = max(longest, left)
                known += 1
        if unknown and not known:
            return None, False
        return max(work / workers, longest), unknown > 0


def _enable_ansi() -> bool:
    """標準出力の端末で ANSI のカーソル移動を使えるようにし、使えるかを返す。
    Windows の conhost は既定でこれが無効なので、コンソールに ENABLE_VIRTUAL_TERMINAL_PROCESSING (0x4) を立てる。"""
    if sys.platform != "win32":
        return True
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32")
    k32.GetStdHandle.restype = wintypes.HANDLE
    k32.GetConsoleMode.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    k32.SetConsoleMode.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    handle = k32.GetStdHandle(-11)
    mode = wintypes.DWORD()
    return bool(k32.GetConsoleMode(handle, ctypes.byref(mode)) and k32.SetConsoleMode(handle, mode.value | 0x4))


class Progress:
    """状態行（終わったゲーム数と割合、経過時間、estimate で渡した全体の残り、ラベルごとの件数）と、その下の欄（panel で渡す、実行中のゲームごとの行）を出し、
    出来事の行をその上に積む。

    ANSI のカーソル移動が使える端末では、状態行と欄をひとまとまりとして描き、描き直すときはその先頭に戻って上書きする。
    使えない端末では、欄を出さず、状態行だけを \\r で上書きする。端末でないとき（ファイルへのリダイレクトなど）は
    \\r を使わず、状態行と欄を interval 秒ごとに普通の行として出す。
    """

    def __init__(
        self,
        name: str,
        total: int,
        counts: dict[str, int],
        done: int = 0,
        stream=None,
        clock=time.monotonic,
        interval: float = 60.0,
        ansi: bool | None = None,
    ):
        """counts は状態行に出すラベルと、その件数の初めの値。再開したときは done とともに、前回までの分を渡す。
        ansi は端末で ANSI のカーソル移動を使うか。None なら標準出力のコンソールで確かめる。"""
        self.name = name
        self.total = total
        self.done = done
        self.counts = dict(counts)
        self.stream = stream or sys.stdout
        self.clock = clock
        self.interval = interval
        self.started = clock()
        self.tty = self.stream.isatty()
        self.ansi = self.tty and (_enable_ansi() if ansi is None else ansi)
        self._panel: list[str] = []
        self._left: tuple[float | None, bool] | None = None  # estimate で渡した全体の残り。None なら状態行に出さない
        self._rows = 0  # ANSI の端末に今出ている塊（状態行と欄）の行数
        self._shown = 0  # ANSI なしの端末に今出ている状態行の表示幅
        self._drawn_at = -math.inf
        self._next_line_at = self.started + interval

    def advance(self, label: str | None = None) -> None:
        """1ゲーム終わった。label を渡したら、そのラベルの件数も1増やす。"""
        self.done += 1
        if label is not None:
            self.counts[label] += 1
        self.refresh()

    def panel(self, lines: list[str]) -> None:
        """状態行の下に出す欄の行を置き換える。次に状態行を描くときに出る。"""
        self._panel = lines

    def estimate(self, left: tuple[float | None, bool]) -> None:
        """状態行に出す全体の残り（Durations.total の値）を置き換える。次に状態行を描くときに出る。"""
        self._left = left

    def log(self, line: str) -> None:
        if self.ansi:
            self._draw(line + "\n")
        elif self.tty:
            self._overwrite(line)
            self._shown = 0
            self._write("\n")
            self._draw()
        else:
            self._write(line + "\n")

    def refresh(self) -> None:
        now = self.clock()
        if self.tty:
            if now - self._drawn_at >= REDRAW_SECONDS:
                self._draw()
        elif now >= self._next_line_at:
            self._write("".join(line + "\n" for line in [self._status_line(), *self._panel]))
            self._next_line_at = now + self.interval

    def close(self) -> None:
        if self.ansi:
            self._write(self._to_top() + "\x1b[J")
            self._rows = 0
        elif self.tty:
            self._write("\r" + " " * self._shown + "\r")
            self._shown = 0
        else:
            self._write(self._status_line() + "\n")

    def _status_line(self) -> str:
        percent = self.done * 100 // self.total if self.total else 100
        elapsed = timedelta(seconds=int(self.clock() - self.started))
        left = "" if self._left is None else f"  {_total_left(*self._left)}"
        counts = "".join(f"  {label} {n}" for label, n in self.counts.items())
        return f"{self.name}  {self.done}/{self.total} ({percent}%)  経過 {elapsed}{left}{counts}"

    def _draw(self, above: str = "") -> None:
        """above（出来事の行）を渡したら、塊を消した位置にそれを書き、その下に塊を描く。"""
        if self.ansi:
            self._write(self._to_top() + ("\x1b[J" + above if above else "") + self._block())
        else:
            self._overwrite(self._status_line())
        self._drawn_at = self.clock()

    def _to_top(self) -> str:
        """カーソルは塊の最後の行の末尾にある。塊の先頭の行の行頭に戻る。"""
        return (f"\x1b[{self._rows - 1}A" if self._rows > 1 else "") + "\r"

    def _block(self) -> str:
        """状態行と欄を、前に出ていた行を上書きしながら書き、余った行を消す。各行は端末の幅で切る。
        折り返すと、次に戻るときに上げる行数がずれるため。行数は端末の高さに収める。"""
        size = shutil.get_terminal_size()
        lines = [self._status_line(), *self._panel]
        limit = max(size.lines - 1, 2)
        if len(lines) > limit:
            lines = lines[: limit - 1] + [f"  ほか {len(lines) - limit + 1} ゲーム"]
        self._rows = len(lines)
        return "\x1b[K\n".join(_clip(line, size.columns - 1) for line in lines) + "\x1b[K\x1b[J"

    def _overwrite(self, text: str) -> None:
        """行頭に戻って text を書き、前に出ていた状態行のほうが長ければ残りを空白で消す。"""
        width = display_width(text)
        self._write("\r" + text + " " * (self._shown - width))
        self._shown = width

    def _write(self, text: str) -> None:
        self.stream.write(text)
        self.stream.flush()


def _total_left(seconds: float | None, lower: bool) -> str:
    if seconds is None:
        return "残り 不明"
    left = timedelta(seconds=int(seconds))
    return f"残り {left} 以上" if lower else f"残り 約 {left}"


def _minutes(seconds: float) -> str:
    """m:ss。1時間以上なら h:mm:ss。"""
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02}:{s:02}" if h else f"{m}:{s:02}"


_NOT_SHOWN = object()


def game_line(name: str, started: float, snapshot, changed_at: float, now: float, left=_NOT_SHOWN) -> str:
    """実行中の1ゲームの欄の行。snapshot は solver.Snapshot で、まだ報告がなければ None。
    left は Durations.left の値で、渡すと経過の後ろに残りを出す（None なら不明）。
    盤面の状態（R_k、段階、開けたマスと見つけた地雷の数）が STALL_SECONDS 以上変わっていなければ、その時間も出す。"""
    parts = [f"  {name}", f"経過 {_minutes(now - started)}"]
    if left is not _NOT_SHOWN:
        parts.append("残り 不明" if left is None else f"残り 約 {_minutes(left)}")
    if snapshot is None:
        parts.append("k=- 準備中")
    else:
        step = snapshot.phase if snapshot.k is None else f"k={snapshot.k} {snapshot.phase}"
        parts += [step, f"開けた {snapshot.opened}/{snapshot.safe}", f"地雷 {snapshot.mines}/{snapshot.M}"]
    if now - changed_at >= STALL_SECONDS:
        parts.append(f"変化なし {_minutes(now - changed_at)}")
    return "  ".join(parts)


class RunningGames:
    """実行中のゲームの表。ワーカーが watch で書き、親が entries か lines で読む。

    表は multiprocessing.Manager の dict で、キーはゲームの名前、値は (始めた時刻, Snapshot か None, 盤面が最後に変わった時刻)。
    時刻はプロセスをまたいで比べるので time.time()。表への書き込みは manager のプロセスが行うので、
    bench が打ち切ったゲームのワーカーを terminate しても表は壊れない。
    """

    def __init__(self) -> None:
        self._manager = Manager()
        self.table = self._manager.dict()
        self._copy: dict = {}
        self._copied_at = -math.inf

    def pool(self, workers: int | None) -> ProcessPoolExecutor:
        """ワーカーが表に書けるプロセスプール。"""
        return ProcessPoolExecutor(workers, initializer=share, initargs=(self.table,))

    def remove(self, name: str) -> None:
        self.table.pop(name, None)
        self._copy.pop(name, None)

    def entries(self, running=None) -> list[tuple]:
        """実行中のゲームの (名前, 始めた時刻, Snapshot か None, 盤面が最後に変わった時刻) を、経過時間の長い順に返す。
        表を写すのは SHARE_SECONDS に1回まで。

        running（名前の集合）を渡すと、そこにあるゲームだけを返す。terminate したワーカーが書きかけていた値が、
        remove の後に表に残ることがあるため。"""
        now = time.time()
        if now - self._copied_at >= SHARE_SECONDS:
            self._copy = self.table.copy()
            self._copied_at = now
        return sorted(
            ((name, *entry) for name, entry in self._copy.items() if running is None or name in running),
            key=lambda entry: entry[1],
        )

    def lines(self, running=None) -> list[str]:
        """entries の各ゲームの欄の行。"""
        now = time.time()
        return [game_line(*entry, now) for entry in self.entries(running)]

    def close(self) -> None:
        self._manager.shutdown()


_table = None  # ワーカーのプロセスで、親と共有する実行中のゲームの表
_lock = threading.Lock()
_current = None  # ワーカーで今解いているゲームの _Watched


class _Watched:
    def __init__(self, name: str, started: float) -> None:
        self.name = name
        self.entry = self.written = (started, None, started)

    def report(self, snapshot) -> None:
        started, last, _ = self.entry
        if snapshot != last:
            self.entry = (started, snapshot, time.time())


def share(table) -> None:
    """RunningGames.pool の initializer。ワーカーのプロセスで表を受け取り、表に書くスレッドを始める。"""
    global _table
    _table = table
    threading.Thread(target=_write_every_interval, daemon=True).start()


def _write_every_interval() -> None:
    """今のゲームの最新の報告を、SHARE_SECONDS ごとに表に書く。報告のたびに書くと、速いゲームで書き込みが多くなる。
    報告のときに書くかを決めると、重い計算に入る直前の報告が、計算が終わるまで書かれないことがある。"""
    while True:
        time.sleep(SHARE_SECONDS)
        with _lock:
            game = _current
            if game is None or game.entry is game.written:
                continue
            entry = game.entry
            try:
                _table[game.name] = entry
            except (OSError, EOFError):
                return  # 中断などで、親が先に manager を止めた
            game.written = entry


@contextmanager
def watch(name: str):
    """ワーカーで1ゲームを解くあいだ使い、solve に渡す report を返す。share を呼んでいないプロセスでは None を返す。
    抜けるときは、表に書くスレッドがこのゲームを書き終えるのを待つ。親が結果を受け取って remove した後に書かないため。"""
    global _current
    if _table is None:
        yield None
        return
    game = _Watched(name, time.time())
    with _lock:
        _table[name] = game.entry
        _current = game
    try:
        yield game.report
    finally:
        with _lock:
            _current = None
