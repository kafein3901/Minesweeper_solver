"""実行中の進み具合の表示。python -m experiment run と bench/bench.py run が使う。"""

import math
import sys
import time
import unicodedata
from datetime import timedelta

REDRAW_SECONDS = 0.2


def display_width(text: str) -> int:
    """端末での表示幅。全角の文字（East Asian Width が W か F）を2桁、ほかを1桁と数える。"""
    return sum(2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in text)


class Progress:
    """最後の行に状態行（終わったゲーム数と割合、経過時間、ラベルごとの件数）を出し、出来事の行をその上に積む。

    端末に出すときは、状態行を \\r で上書きする。端末でないとき（ファイルへのリダイレクトなど）は \\r を使わず、
    状態行を interval 秒ごとに普通の行として出す。
    """

    def __init__(self, name: str, total: int, counts: dict[str, int], done: int = 0, stream=None, clock=time.monotonic, interval: float = 60.0):
        """counts は状態行に出すラベルと、その件数の初めの値。再開したときは done とともに、前回までの分を渡す。"""
        self.name = name
        self.total = total
        self.done = done
        self.counts = dict(counts)
        self.stream = stream or sys.stdout
        self.clock = clock
        self.interval = interval
        self.started = clock()
        self.tty = self.stream.isatty()
        self._shown = 0  # 端末に今出ている状態行の表示幅
        self._drawn_at = -math.inf
        self._next_line_at = self.started + interval

    def advance(self, label: str | None = None) -> None:
        """1ゲーム終わった。label を渡したら、そのラベルの件数も1増やす。"""
        self.done += 1
        if label is not None:
            self.counts[label] += 1
        self.refresh()

    def log(self, line: str) -> None:
        if self.tty:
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
            self._write(self._status_line() + "\n")
            self._next_line_at = now + self.interval

    def close(self) -> None:
        if self.tty:
            self._write("\r" + " " * self._shown + "\r")
            self._shown = 0
        else:
            self._write(self._status_line() + "\n")

    def _status_line(self) -> str:
        percent = self.done * 100 // self.total if self.total else 100
        elapsed = timedelta(seconds=int(self.clock() - self.started))
        counts = "".join(f"  {label} {n}" for label, n in self.counts.items())
        return f"{self.name}  {self.done}/{self.total} ({percent}%)  経過 {elapsed}{counts}"

    def _draw(self) -> None:
        self._overwrite(self._status_line())
        self._drawn_at = self.clock()

    def _overwrite(self, text: str) -> None:
        """行頭に戻って text を書き、前に出ていた状態行のほうが長ければ残りを空白で消す。"""
        width = display_width(text)
        self._write("\r" + text + " " * (self._shown - width))
        self._shown = width

    def _write(self, text: str) -> None:
        self.stream.write(text)
        self.stream.flush()
