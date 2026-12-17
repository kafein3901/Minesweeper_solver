"""実行中の進み具合の表示。python -m experiment run と bench/bench.py run が使う。"""

import math
import shutil
import sys
import time
import unicodedata
from datetime import timedelta

REDRAW_SECONDS = 0.2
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
    """状態行（終わったゲーム数と割合、経過時間、ラベルごとの件数）と、その下の欄（panel で渡す、実行中のゲームごとの行）を出し、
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
        counts = "".join(f"  {label} {n}" for label, n in self.counts.items())
        return f"{self.name}  {self.done}/{self.total} ({percent}%)  経過 {elapsed}{counts}"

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


def _minutes(seconds: float) -> str:
    """m:ss。1時間以上なら h:mm:ss。"""
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02}:{s:02}" if h else f"{m}:{s:02}"


def game_line(name: str, started: float, snapshot, changed_at: float, now: float) -> str:
    """実行中の1ゲームの欄の行。snapshot は solver.Snapshot で、まだ報告がなければ None。
    盤面の状態（R_k、段階、開けたマスと見つけた地雷の数）が STALL_SECONDS 以上変わっていなければ、その時間も出す。"""
    parts = [f"  {name}", f"経過 {_minutes(now - started)}"]
    if snapshot is None:
        parts.append("k=- 準備中")
    else:
        step = snapshot.phase if snapshot.k is None else f"k={snapshot.k} {snapshot.phase}"
        parts += [step, f"開けた {snapshot.opened}/{snapshot.safe}", f"地雷 {snapshot.mines}/{snapshot.M}"]
    if now - changed_at >= STALL_SECONDS:
        parts.append(f"変化なし {_minutes(now - changed_at)}")
    return "  ".join(parts)

