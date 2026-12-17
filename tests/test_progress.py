import io
import unicodedata

from experiment.progress import Progress


class Stream(io.StringIO):
    def __init__(self, tty):
        super().__init__()
        self.tty = tty

    def isatty(self):
        return self.tty


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def screen(text):
    """端末に text を書いたときに見える行。\\r で行頭に戻って上書きし、全角の文字は2桁を使う。"""
    lines = [[]]
    col = 0
    for ch in text:
        if ch == "\n":
            lines.append([])
            col = 0
        elif ch == "\r":
            col = 0
        else:
            cells = [ch] + [""] * (unicodedata.east_asian_width(ch) in ("W", "F"))
            lines[-1][col:col + len(cells)] = cells
            col += len(cells)
    return ["".join(line).rstrip() for line in lines]


def test_terminal_overwrites_the_status_line_and_keeps_log_lines():
    out, clock = Stream(tty=True), Clock()
    p = Progress("quick", 4, {"エラー": 0, "打ち切り": 0}, stream=out, clock=clock)
    p.advance()
    clock.now += 1
    p.advance("エラー")
    p.log("!! エラー 2D seed 1")
    clock.now += 61
    p.advance()
    assert screen(out.getvalue()) == ["!! エラー 2D seed 1", "quick  3/4 (75%)  経過 0:01:02  エラー 1  打ち切り 0"]
    p.close()
    assert screen(out.getvalue()) == ["!! エラー 2D seed 1", ""]


def test_terminal_redraws_at_most_every_0_2_seconds():
    out, clock = Stream(tty=True), Clock()
    p = Progress("quick", 1000, {}, stream=out, clock=clock)
    for _ in range(500):
        p.advance()
    assert out.getvalue().count("quick") == 1
    clock.now += 0.2
    p.refresh()
    assert screen(out.getvalue()) == ["quick  500/1000 (50%)  経過 0:00:00"]


def test_redirected_output_prints_the_status_line_every_interval_without_carriage_returns():
    out, clock = Stream(tty=False), Clock()
    p = Progress("exp", 3, {"エラー": 0}, stream=out, clock=clock, interval=60)
    p.advance("エラー")
    p.log("!! エラー [0] ゲーム 0 ValueError: x")
    clock.now += 59
    p.refresh()
    clock.now += 1
    p.advance()
    clock.now += 30
    p.refresh()
    clock.now += 30
    p.refresh()
    p.advance()
    p.close()
    assert out.getvalue().splitlines() == [
        "!! エラー [0] ゲーム 0 ValueError: x",
        "exp  2/3 (66%)  経過 0:01:00  エラー 1",
        "exp  2/3 (66%)  経過 0:02:00  エラー 1",
        "exp  3/3 (100%)  経過 0:02:00  エラー 1",
    ]
    assert "\r" not in out.getvalue()


def test_nothing_to_do_counts_as_finished():
    out = Stream(tty=False)
    p = Progress("exp", 0, {}, stream=out, clock=Clock())
    p.close()
    assert out.getvalue() == "exp  0/0 (100%)  経過 0:00:00\n"
