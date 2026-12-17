import io
import re
import time
import unicodedata
from collections import Counter

from experiment.progress import (
    SHARE_SECONDS,
    Durations,
    Progress,
    RunningGames,
    align_rows,
    display_width,
    game_row,
    watch,
)
from solver import Snapshot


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
    """端末に text を書いたときに見える行。\\r で行頭に戻って上書きし、全角の文字は2桁を使う。
    ESC [n A で n 行上がり、ESC [K でカーソルから行末までを、ESC [J でカーソルから画面の終わりまでを消す。"""
    lines = [[]]
    row = col = 0
    i = 0
    while i < len(text):
        m = re.match(r"\x1b\[(\d*)([AKJ])", text[i:])
        if m:
            n, op = m.groups()
            if op == "A":
                row = max(row - int(n or 1), 0)
            else:
                del lines[row][col:]
                if op == "J":
                    del lines[row + 1:]
            i += m.end()
            continue
        ch = text[i]
        i += 1
        if ch == "\n":
            row += 1
            col = 0
            if row == len(lines):
                lines.append([])
        elif ch == "\r":
            col = 0
        else:
            cells = [ch] + [""] * (unicodedata.east_asian_width(ch) in ("W", "F"))
            line = lines[row]
            line.extend([" "] * (col - len(line)))
            line[col:col + len(cells)] = cells
            col += len(cells)
    return ["".join(line).rstrip() for line in lines]


def test_terminal_overwrites_the_status_line_and_keeps_log_lines():
    out, clock = Stream(tty=True), Clock()
    p = Progress("quick", 4, {"エラー": 0, "打ち切り": 0}, stream=out, clock=clock, ansi=False)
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
    p = Progress("quick", 1000, {}, stream=out, clock=clock, ansi=False)
    for _ in range(500):
        p.advance()
    assert out.getvalue().count("quick") == 1
    clock.now += 0.2
    p.refresh()
    assert screen(out.getvalue()) == ["quick  500/1000 (50%)  経過 0:00:00"]


def test_terminal_without_ansi_shows_only_the_status_line():
    out, clock = Stream(tty=True), Clock()
    p = Progress("quick", 4, {}, stream=out, clock=clock, ansi=False)
    p.panel(["  2D seed 0  経過 0:01"])
    p.advance()
    p.log("完了 2D")
    assert screen(out.getvalue()) == ["完了 2D", "quick  1/4 (25%)  経過 0:00:00"]
    assert "\x1b" not in out.getvalue()


def test_ansi_terminal_redraws_the_panel_in_place_as_it_grows_and_shrinks(monkeypatch):
    monkeypatch.setenv("COLUMNS", "80")
    monkeypatch.setenv("LINES", "24")
    out, clock = Stream(tty=True), Clock()
    p = Progress("quick", 4, {"エラー": 0}, stream=out, clock=clock, ansi=True)
    status = "quick  0/4 (0%)  経過 0:00:00  エラー 0"
    p.panel(["  3D seed 0  経過 0:05  k=2 ペア", "  3D seed 1  経過 0:04", "  3D seed 2  経過 0:03"])
    p.refresh()
    assert screen(out.getvalue()) == [status, "  3D seed 0  経過 0:05  k=2 ペア", "  3D seed 1  経過 0:04", "  3D seed 2  経過 0:03"]
    clock.now += 0.2
    p.panel(["  4D"])
    p.refresh()
    assert screen(out.getvalue()) == [status, "  4D"]
    clock.now += 0.2
    p.panel([f"  4D seed {i}" for i in range(5)])
    p.advance()
    assert screen(out.getvalue()) == ["quick  1/4 (25%)  経過 0:00:00  エラー 0"] + [f"  4D seed {i}" for i in range(5)]
    clock.now += 0.2
    p.panel([])
    p.refresh()
    assert screen(out.getvalue()) == ["quick  1/4 (25%)  経過 0:00:00  エラー 0"]


def test_ansi_terminal_stacks_log_lines_above_the_panel_and_close_erases_the_panel(monkeypatch):
    monkeypatch.setenv("COLUMNS", "80")
    monkeypatch.setenv("LINES", "24")
    out, clock = Stream(tty=True), Clock()
    p = Progress("quick", 4, {}, stream=out, clock=clock, ansi=True)
    p.panel(["  2D seed 0", "  2D seed 1"])
    p.refresh()
    p.log("!! エラー 2D seed 2")
    p.panel(["  2D seed 0"])
    p.log("完了 2D")
    assert screen(out.getvalue()) == ["!! エラー 2D seed 2", "完了 2D", "quick  0/4 (0%)  経過 0:00:00", "  2D seed 0"]
    p.close()
    assert screen(out.getvalue()) == ["!! エラー 2D seed 2", "完了 2D", ""]


def test_ansi_terminal_clips_lines_to_the_terminal_width(monkeypatch):
    monkeypatch.setenv("COLUMNS", "30")
    monkeypatch.setenv("LINES", "24")
    out = Stream(tty=True)
    p = Progress("quick", 4, {"エラー": 0, "打ち切り": 0, "飛ばし": 0}, stream=out, clock=Clock(), ansi=True)
    p.panel(["  4D L=8 periodic rho=0.08 T=4 seed 3  経過 12:05", "  [0] ゲーム 1  経過 0:01  R_∞  開けた 3/9"])
    p.refresh()
    shown = screen(out.getvalue())
    assert len(shown) == 3
    assert all(display_width(line) <= 29 for line in shown)
    assert shown[1] == "  4D L=8 periodic rho=0.08 T="
    assert shown[2].startswith("  [0] ゲーム 1  経過 0:01  R_")


def test_ansi_terminal_keeps_the_panel_within_the_terminal_height(monkeypatch):
    monkeypatch.setenv("COLUMNS", "80")
    monkeypatch.setenv("LINES", "5")
    out = Stream(tty=True)
    p = Progress("exp", 20, {}, stream=out, clock=Clock(), ansi=True)
    p.panel([f"  [0] ゲーム {i}" for i in range(10)])
    p.refresh()
    assert screen(out.getvalue()) == ["exp  0/20 (0%)  経過 0:00:00", "  [0] ゲーム 0", "  [0] ゲーム 1", "  ほか 8 ゲーム"]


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


def test_redirected_output_prints_the_panel_under_each_interval_status_line():
    out, clock = Stream(tty=False), Clock()
    p = Progress("exp", 3, {}, stream=out, clock=clock, interval=60)
    p.panel(["  [0] ゲーム 1  経過 0:59", "  [0] ゲーム 2  経過 0:30"])
    clock.now += 59
    p.refresh()
    clock.now += 1
    p.refresh()
    p.panel([])
    clock.now += 60
    p.refresh()
    p.close()
    assert out.getvalue().splitlines() == [
        "exp  0/3 (0%)  経過 0:01:00",
        "  [0] ゲーム 1  経過 0:59",
        "  [0] ゲーム 2  経過 0:30",
        "exp  0/3 (0%)  経過 0:02:00",
        "exp  0/3 (0%)  経過 0:02:00",
    ]
    assert "\x1b" not in out.getvalue()


def test_status_line_shows_the_estimated_time_left_after_the_elapsed_time():
    out, clock = Stream(tty=False), Clock()
    p = Progress("exp", 3, {"エラー": 0}, stream=out, clock=clock, interval=60)
    for left in [(None, False), (5025.4, True), (5025.4, False)]:
        p.estimate(left)
        clock.now += 60
        p.refresh()
    assert out.getvalue().splitlines() == [
        "exp  0/3 (0%)  経過 0:01:00  残り 不明  エラー 0",
        "exp  0/3 (0%)  経過 0:02:00  残り 1:23:45 以上  エラー 0",
        "exp  0/3 (0%)  経過 0:03:00  残り 最悪 1:23:45  エラー 0",
    ]


def test_terminal_without_ansi_shows_the_estimated_time_left_on_the_status_line():
    out = Stream(tty=True)
    p = Progress("exp", 3, {}, stream=out, clock=Clock(), ansi=False)
    p.estimate((42.5, False))
    p.refresh()
    assert screen(out.getvalue()) == ["exp  0/3 (0%)  経過 0:00:00  残り 最悪 0:00:42"]


def test_nothing_to_do_counts_as_finished():
    out = Stream(tty=False)
    p = Progress("exp", 0, {}, stream=out, clock=Clock())
    p.close()
    assert out.getvalue() == "exp  0/0 (100%)  経過 0:00:00\n"


def game_line(*args):
    """1ゲームだけの欄の行。"""
    (line,) = align_rows([game_row(*args)])
    return line


def test_game_line_shows_the_board_the_step_and_how_long_it_has_not_changed():
    snapshot = Snapshot(3, "コア探索 j=3", 2810, 3980, 120, 400)
    assert game_line("4D L=8 periodic rho=0.08 T=4 seed 3", 1000.0, snapshot, 1475.0, 1725.0) == (
        "  4D L=8 periodic rho=0.08 T=4 seed 3  経過 12:05  開けた 2810/3980  地雷 120/400  k=3  コア探索 j=3  変化なし 4:10"
    )
    assert game_line("[2] ゲーム 7", 0.0, Snapshot(None, "R_∞", 5, 9, 1, 3), 3590.0, 3599.0) == (
        "  [2] ゲーム 7  経過 59:59  開けた 5/9  地雷 1/3  R_∞"
    )
    assert game_line("[2] ゲーム 8", 0.0, None, 0.0, 3600.0) == "  [2] ゲーム 8  経過 1:00:00  k=-  準備中  変化なし 1:00:00"


def test_game_line_shows_the_estimated_time_left_after_the_elapsed_time():
    snapshot = Snapshot(None, "R_∞", 5, 9, 1, 3)
    assert game_line("[0] ゲーム 1", 0.0, snapshot, 4.0, 5.0, 75.5) == (
        "  [0] ゲーム 1  経過 0:05  残り 最悪 1:15  開けた 5/9  地雷 1/3  R_∞"
    )
    assert game_line("[0] ゲーム 2", 0.0, None, 0.0, 5.0, None) == "  [0] ゲーム 2  経過 0:05  残り 不明  k=-  準備中"


def test_game_line_shows_how_far_the_complete_inference_has_gone_and_its_time_left():
    # 完全推論に入って 170 秒で 340 回探したので1回 0.5 秒。残りの側 1660 個で 830 秒
    snapshot = Snapshot(3, "完全推論", 57, 3441, 0, 655, (340, 1660))
    assert game_line("[0] ゲーム 2", 0.0, snapshot, 100.0, 270.0, 600.0) == (
        "  [0] ゲーム 2  経過 4:30  残り 最悪 10:00  開けた 57/3441  地雷 0/655  k=3  完全推論  340/2000  この段階 約 13:50  変化なし 2:50"
    )


def test_game_line_shows_how_far_the_core_search_has_gone_and_its_time_left():
    # コア探索 j=3 に入って 60 秒で候補を 120 個調べたので1個 0.5 秒。残り 680 個で 340 秒
    snapshot = Snapshot(3, "コア探索 j=3", 2810, 3980, 120, 400, (120, 680))
    assert game_line("[1] ゲーム 4", 990.0, snapshot, 1000.0, 1060.0) == (
        "  [1] ゲーム 4  経過 1:10  開けた 2810/3980  地雷 120/400  k=3  コア探索 j=3  120/800  この段階 約 5:40  変化なし 1:00"
    )


def test_game_line_has_no_time_left_for_the_step_before_the_first_search():
    snapshot = Snapshot(None, "R_∞", 5, 9, 1, 3, (0, 12))
    assert game_line("[2] ゲーム 7", 0.0, snapshot, 3.0, 5.0) == "  [2] ゲーム 7  経過 0:05  開けた 5/9  地雷 1/3  R_∞  0/12"


def test_align_rows_pads_each_item_to_the_widest_in_its_column():
    # 全角は2桁。どの行でも空の3列目は詰め、行末の空白は消す。2行目の4列目と3行目の6列目は空でも、後ろの列の桁は揃う
    rows = [
        ["  a", "経過 0:05", "", "k=3", "完全推論", "54/301", "x"],
        ["  bb", "経過 12:05", "", "", "R_∞", "", "y"],
        ["  c", "経過 1:00", "", "k=10", "準備中", "", ""],
    ]
    assert align_rows(rows) == [
        "  a   経過 0:05   k=3   完全推論  54/301  x",
        "  bb  経過 12:05" + " " * 8 + "R_∞" + " " * 15 + "y",
        "  c   経過 1:00   k=10  準備中",
    ]


def test_game_rows_line_up_whatever_items_each_game_has():
    rows = [
        game_row("[0] ゲーム 2", 0.0, Snapshot(3, "完全推論", 57, 3441, 0, 655, (340, 1660)), 100.0, 270.0, 600.0),
        game_row("[0] ゲーム 13", 200.0, Snapshot(None, "R_∞", 1205, 3441, 61, 655), 265.0, 270.0, None),
        game_row("[1] ゲーム 4", 268.0, None, 268.0, 270.0, None),
    ]
    lines = align_rows(rows)
    # 各行で、項目が始まる表示上の桁。名前は「  [0] ゲーム 13」の 15 桁、経過は「経過 4:30」の 9 桁、残りは「残り 最悪 10:00」の 15 桁
    for label, column in [("経過", 17), ("残り", 28), ("開けた", 45), ("地雷", 63)]:
        assert display_width(lines[0][: lines[0].index(label)]) == column
        assert display_width(lines[1][: lines[1].index(label)]) == column
    assert display_width(lines[2][: lines[2].index("k=-")]) == display_width(lines[0][: lines[0].index("k=3")])
    assert display_width(lines[1][: lines[1].index("R_∞")]) == display_width(lines[0][: lines[0].index("完全推論")])
    assert display_width(lines[2][: lines[2].index("準備中")]) == display_width(lines[0][: lines[0].index("完全推論")])


def inferring_game(name):
    """ワーカーで、完全推論に入り、sides だけが変わる報告を続けた後、盤面が変わる報告をする。報告の間は表に書かれるだけ待つ。"""
    board = Snapshot(3, "完全推論", 4, 10, 2, 5)
    with watch(name) as report:
        for snapshot in (board, board._replace(sides=(0, 3)), board._replace(sides=(1, 1)), Snapshot(4, "伝播", 6, 10, 3, 5)):
            report(snapshot)
            time.sleep(3 * SHARE_SECONDS)
    return name


def test_running_games_keep_the_time_the_board_changed_while_only_the_sides_change():
    games = RunningGames()
    try:
        with games.pool(1) as pool:
            future = pool.submit(inferring_game, "a")
            seen = {}
            finished = False
            while not finished:
                finished = future.done()
                time.sleep(SHARE_SECONDS)
                for _, _, snapshot, changed_at in games.entries():
                    if snapshot is not None:
                        seen[snapshot] = changed_at
            future.result()
    finally:
        games.close()
    inside = [changed_at for snapshot, changed_at in seen.items() if snapshot.phase == "完全推論"]
    assert len(inside) == 3 and len(set(inside)) == 1
    assert seen[Snapshot(4, "伝播", 6, 10, 3, 5)] > inside[0]


def reporting_game(name, seconds):
    """ワーカーで、2回報告してから重い計算の代わりに seconds 秒待つ。"""
    with watch(name) as report:
        report(Snapshot(1, "伝播", 1, 10, 0, 5))
        report(Snapshot(3, "コア探索 j=3", 4, 10, 2, 5))
        time.sleep(seconds)
    return name


def test_running_games_show_the_last_report_of_each_worker_until_removed():
    with watch("ここはワーカーではない") as report:
        assert report is None
    games = RunningGames()
    try:
        with games.pool(2) as pool:
            futures = [pool.submit(reporting_game, name, 3) for name in ("a", "b")]
            deadline = time.time() + 20
            while time.time() < deadline:
                lines = games.lines()
                if len(lines) == 2 and all("k=3" in line for line in lines):
                    break
                time.sleep(0.1)
            assert sorted(line.split("  経過")[0] for line in lines) == ["  a", "  b"]
            assert all(line.endswith("開けた 4/10  地雷 2/5  k=3  コア探索 j=3") for line in lines)
            assert games.lines(running={"b"})[0].startswith("  b  ")
            for future in futures:
                games.remove(future.result())
        time.sleep(0.5)
        assert games.lines() == []
    finally:
        games.close()


def durations():
    """条件 0 で 10 秒、20 秒、60 秒のゲームが終わっている。条件 1 はまだ1つも終わっていない。"""
    d = Durations()
    for seconds in (60.0, 10.0, 20.0):
        d.add(0, seconds)
    return d


def test_running_game_may_take_as_long_as_the_longest_finished_game():
    d = durations()
    assert d.left(0, 0.0) == 60.0
    assert d.left(0, 15.0) == 45.0
    assert d.left(0, 59.0) == 1.0


def test_running_game_has_no_estimate_once_it_outlasts_every_finished_game():
    d = durations()
    assert d.left(0, 60.0) is None
    assert d.left(0, 61.0) is None
    assert d.left(1, 0.0) is None


def test_total_lets_the_last_waiting_game_start_after_the_workers_share_the_rest():
    # 始まっていない2ゲームが最悪 60 秒ずつ、実行中の1ゲームが最悪の残り 45 秒。
    # W = 165、P = 60 なので、165 / 2 + (1 - 1/2) × 60 = 112.5
    assert durations().total(Counter({0: 2}), [(0, 15.0)], workers=2) == (112.5, False)


def test_total_without_waiting_games_is_the_shared_work_or_the_longest_running_game():
    # 最悪の残りが 45 秒と 50 秒（経過 10 秒）。(45 + 50) / 2 = 47.5 が 50 より短いので 50
    assert durations().total(Counter(), [(0, 15.0), (0, 10.0)], workers=2) == (50.0, False)
    # 1台なら順に解くので 45 + 50
    assert durations().total(Counter(), [(0, 15.0), (0, 10.0)], workers=1) == (95.0, False)


def test_total_is_a_lower_bound_when_some_games_have_no_estimate():
    # 条件 1 の3ゲームと、標本の最長を過ぎた実行中の1ゲームは見積もれない。残るのは条件 0 の1ゲームの 60 秒
    assert durations().total(Counter({0: 1, 1: 3}), [(0, 60.0)], workers=1) == (60.0, True)


def test_total_is_unknown_when_no_game_has_an_estimate():
    assert durations().total(Counter({1: 2}), [(0, 61.0)], workers=2) == (None, False)


def test_total_is_zero_when_no_game_is_left():
    assert durations().total(Counter(), [], workers=2) == (0.0, False)
