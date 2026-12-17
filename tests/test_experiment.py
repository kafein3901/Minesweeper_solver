import json
import os
import platform
import signal
import subprocess
import sys
import time

import pytest

import experiment.runner
from experiment.__main__ import main
from experiment.runner import run, snapshot
from experiment.shared import FORMAT
from experiment.spec import SpecError
from experiment.store import read_log
from solver import COMPAT, CMax, solve
from solver.version import info

OPEN = {"d": 2, "L": 5, "boundary": "open", "rho": 0.16, "T": 4}
PERIODIC = {"d": 2, "L": 5, "boundary": "periodic", "rho": 0.2, "T": None}
VERSION = {"version": "0.1.0", "commit": None, "dirty": None, "compat": 1}


def write_spec(tmp_path, conditions, name="exp"):
    path = tmp_path / "specs" / f"{name}.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"conditions": conditions}), encoding="utf-8")
    return path


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write_log(path, spec_path, seed_base, games, tail="", format=FORMAT):
    """実行の途中で止まった <名前>.jsonl を作る。games は (条件番号, ゲーム番号, 通し番号) の列。"""
    header = {
        "type": "experiment",
        "format": format,
        "name": spec_path.stem,
        "created": "2026-12-16T10:00:00+09:00",
        "seed_base": seed_base,
        "spec": read_json(spec_path),
    }
    path.parent.mkdir(exist_ok=True)
    lines = [header]
    for j, i, g in games:
        result = {"c_max": 99, "hardest": [], "alpha": 1.0, "seconds": -1.0}
        lines.append({"type": "game", "condition_index": j, "game_index": i, "seed": seed_base * 2**32 + g,
                      "solver_version": VERSION, "result": result})
    path.write_text("".join(json.dumps(x) + "\n" for x in lines) + tail, encoding="utf-8")


def test_complete_run_writes_json_and_removes_jsonl(tmp_path):
    spec = write_spec(tmp_path, [{**OPEN, "games": 4}, {**PERIODIC, "games": 3}])
    out = tmp_path / "out"
    run(spec, out, workers=2)

    assert not (out / "exp.jsonl").exists()
    doc = read_json(out / "exp.json")
    assert doc["format"] == FORMAT == 3
    assert doc["name"] == "exp"
    assert doc["spec"] == read_json(spec)
    assert doc["provisional"] is False
    assert doc["completed_games"] == doc["total_games"] == 7
    assert [(g["condition_index"], g["game_index"]) for g in doc["games"]] == [(0, i) for i in range(4)] + [(1, i) for i in range(3)]
    seed_base = doc["seed_base"]
    assert [g["seed"] for g in doc["games"]] == [seed_base * 2**32 + g for g in range(7)]
    for g in doc["games"]:
        assert g["condition"] == (OPEN if g["condition_index"] == 0 else PERIODIC)
        assert set(g["solver_version"]) == {"version", "commit", "dirty", "compat"}
        assert g["solver_version"]["compat"] == COMPAT
        r = g["result"]
        assert r["c_max"] in ("over_T", "infinite") or (isinstance(r["c_max"], int) and r["c_max"] >= 1)
        assert r["hardest"] == sorted(r["hardest"])
        assert 0 <= r["alpha"] <= 1 and r["seconds"] >= 0


def test_saved_seed_and_condition_reproduce_the_game(tmp_path):
    spec = write_spec(tmp_path, [{**OPEN, "games": 5}])
    run(spec, tmp_path / "out", workers=2)
    for g in read_json(tmp_path / "out" / "exp.json")["games"]:
        c = g["condition"]
        r = solve(c["d"], c["L"], c["boundary"] == "periodic", c["rho"], g["seed"], c["T"])
        c_max = r.c_max.value if isinstance(r.c_max, CMax) else r.c_max
        assert (c_max, sorted(r.hardest), r.alpha) == (g["result"]["c_max"], g["result"]["hardest"], g["result"]["alpha"])


def test_experiments_get_different_seeds(tmp_path):
    a = write_spec(tmp_path, [{**OPEN, "games": 3}], "a")
    b = write_spec(tmp_path, [{**OPEN, "games": 3}], "b")
    run(a, tmp_path / "out", workers=2)
    run(b, tmp_path / "out", workers=2)
    seeds = [g["seed"] for name in ("a", "b") for g in read_json(tmp_path / "out" / f"{name}.json")["games"]]
    assert len(set(seeds)) == 6


def test_finished_run_is_not_rerun(tmp_path, capsys):
    spec = write_spec(tmp_path, [{**OPEN, "games": 2}])
    run(spec, tmp_path / "out", workers=2)
    before = (tmp_path / "out" / "exp.json").read_bytes()
    run(spec, tmp_path / "out", workers=2)
    assert (tmp_path / "out" / "exp.json").read_bytes() == before
    assert "終わっている" in capsys.readouterr().out


def test_resume_solves_only_the_missing_games(tmp_path):
    spec = write_spec(tmp_path, [{**OPEN, "games": 3}, {**PERIODIC, "games": 3}])
    write_log(tmp_path / "out" / "exp.jsonl", spec, 77, [(0, 1, 1), (1, 0, 3), (1, 2, 5)])
    run(spec, tmp_path / "out", workers=2)

    doc = read_json(tmp_path / "out" / "exp.json")
    assert doc["seed_base"] == 77
    assert doc["completed_games"] == 6
    saved = {(g["condition_index"], g["game_index"]) for g in doc["games"] if g["result"]["seconds"] == -1.0}
    assert saved == {(0, 1), (1, 0), (1, 2)}
    assert [g["seed"] for g in doc["games"]] == [77 * 2**32 + g for g in range(6)]


def test_run_reports_each_condition_it_finishes(tmp_path, capsys):
    spec = write_spec(tmp_path, [{**OPEN, "games": 2}, {**PERIODIC, "games": 3}])
    write_log(tmp_path / "out" / "exp.jsonl", spec, 77, [(0, 0, 0), (0, 1, 1), (1, 0, 2)])
    run(spec, tmp_path / "out", workers=2)

    out = capsys.readouterr().out.splitlines()
    assert "exp  5/5 (100%)" in [line.split("  経過")[0] for line in out]
    assert any(line.startswith("exp  5/5 (100%)") and "  残り 最悪 0:00:00  エラー 0  実行中 0" in line for line in out)
    done = [line for line in out if line.startswith("完了")]
    assert len(done) == 1
    assert done[0].startswith("完了 [1] d=2 L=5 periodic rho=0.2 T=∞: 3/3  ")
    assert "99:1" in done[0]


def test_resume_drops_a_half_written_last_line(tmp_path):
    spec = write_spec(tmp_path, [{**OPEN, "games": 3}])
    write_log(tmp_path / "out" / "exp.jsonl", spec, 5, [(0, 0, 0)], tail='{"type": "game", "condition_index": 0, "game_in')
    run(spec, tmp_path / "out", workers=2)

    doc = read_json(tmp_path / "out" / "exp.json")
    assert [g["game_index"] for g in doc["games"]] == [0, 1, 2]
    assert [g["result"]["seconds"] == -1.0 for g in doc["games"]] == [True, False, False]


def test_resume_refuses_a_different_spec(tmp_path):
    old = write_spec(tmp_path, [{**OPEN, "games": 3}], "old")
    write_log(tmp_path / "out" / "exp.jsonl", old, 5, [(0, 0, 0)])
    before = (tmp_path / "out" / "exp.jsonl").read_bytes()
    spec = write_spec(tmp_path, [{**OPEN, "games": 4}])
    with pytest.raises(SpecError):
        run(spec, tmp_path / "out", workers=2)
    assert (tmp_path / "out" / "exp.jsonl").read_bytes() == before


def test_resume_refuses_an_old_format_log(tmp_path):
    spec = write_spec(tmp_path, [{**OPEN, "games": 3}])
    write_log(tmp_path / "out" / "exp.jsonl", spec, 5, [(0, 0, 0)], format=1)
    before = (tmp_path / "out" / "exp.jsonl").read_bytes()
    with pytest.raises(SpecError):
        run(spec, tmp_path / "out", workers=2)
    assert (tmp_path / "out" / "exp.jsonl").read_bytes() == before
    assert not (tmp_path / "out" / "exp.json").exists()


def test_resume_upgrades_a_format_2_log(tmp_path):
    spec = write_spec(tmp_path, [{**OPEN, "games": 3}])
    log = tmp_path / "out" / "exp.jsonl"
    write_log(log, spec, 5, [(0, 1, 1)], tail='{"type": "ga', format=2)
    run(spec, tmp_path / "out", workers=2)

    doc = read_json(tmp_path / "out" / "exp.json")
    assert doc["format"] == 3
    assert [g["game_index"] for g in doc["games"]] == [0, 1, 2]
    assert [g["result"]["seconds"] == -1.0 for g in doc["games"]] == [False, True, False]


def test_snapshot_writes_provisional_and_keeps_jsonl(tmp_path):
    spec = write_spec(tmp_path, [{**OPEN, "games": 3}, {**PERIODIC, "games": 2}])
    log = tmp_path / "out" / "exp.jsonl"
    write_log(log, spec, 9, [(1, 1, 4), (0, 2, 2)], tail='{"type": "ga')
    before = log.read_bytes()
    out = snapshot(log)

    assert out == tmp_path / "out" / "exp.provisional.json"
    assert log.read_bytes() == before
    doc = read_json(out)
    assert doc["provisional"] is True
    assert doc["completed_games"] == 2
    assert doc["total_games"] == 5
    assert [(g["condition_index"], g["game_index"]) for g in doc["games"]] == [(0, 2), (1, 1)]
    assert doc["games"][1]["condition"] == PERIODIC


def write_bench(path, seconds):
    """OPEN の条件で seconds 秒かかった1ゲームと打ち切りの1ゲームを記録した、この PC と今の版の bench/bench.py run の結果を作る。"""
    spec = {"d": 2, "L": 5, "periodic": False, "rho": 0.16, "T": 4, "games": 2, "game_timeout": 600}
    data = {
        "format": 1,
        "solver_version": info(),
        "machine": {"platform": platform.platform(), "processor": platform.processor()},
        "suite": {"configs": [spec]},
        "summaries": [{"config": "open"}],
        "games": {"open": [{"seed": 0, "c_max": 2, "alpha": 1.0, "seconds": seconds}, {"seed": 1, "timeout": 600}]},
    }
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("resume", "first"),
    [
        # OPEN の2ゲームは bench の打ち切りの 600 秒が最悪。PERIODIC の2ゲームは見積もれないので下限。
        # W = 1200、P = 600 なので、1200 / 2 + (1 − 1/2) × 600 = 900
        (False, (900.0, True)),
        # ログに PERIODIC の1ゲーム（-1 秒）がある。W = 1200 − 1、P = 600 なので、1199 / 2 + 300 = 899.5
        (True, (899.5, False)),
    ],
)
def test_prior_bench_results_give_the_worst_case_from_the_start(tmp_path, capsys, monkeypatch, resume, first):
    estimates = []
    monkeypatch.setattr(experiment.runner.Progress, "estimate", lambda self, left: estimates.append(left))
    spec = write_spec(tmp_path, [{**OPEN, "games": 2}, {**PERIODIC, "games": 2}])
    if resume:
        write_log(tmp_path / "out" / "exp.jsonl", spec, 77, [(1, 0, 2)])
    bench = write_bench(tmp_path / "bench.json", 3.0)
    run(spec, tmp_path / "out", workers=2, priors=[bench])

    assert f"{bench} から 1 条件 2 ゲームを使う" in capsys.readouterr().out.splitlines()
    assert estimates[0] == first
    assert "bench.json" not in (tmp_path / "out" / "exp.json").read_text(encoding="utf-8")


def test_status_shows_progress_and_counts(tmp_path, capsys):
    spec = write_spec(tmp_path, [{**OPEN, "games": 3}, {**PERIODIC, "games": 2}])
    write_log(tmp_path / "out" / "exp.jsonl", spec, 9, [(0, 0, 0), (0, 2, 2)])
    main(["status", str(tmp_path / "out" / "exp.jsonl")])
    out = capsys.readouterr().out
    assert "2/5" in out
    assert "99:2" in out


def test_solver_error_is_recorded_and_the_run_continues(tmp_path, capsys):
    # 周期境界で L = 2 の盤面はソルバーが ValueError を出す
    broken = {"d": 2, "L": 2, "boundary": "periodic", "rho": 0.1, "T": 3}
    spec = write_spec(tmp_path, [{**broken, "games": 2}, {**OPEN, "games": 3}])
    run(spec, tmp_path / "out", workers=2)

    shown = sorted(line for line in capsys.readouterr().out.splitlines() if line.startswith("!! エラー"))
    assert [line.split(" ValueError: ")[0] for line in shown] == ["!! エラー [0] ゲーム 0", "!! エラー [0] ゲーム 1"]

    doc = read_json(tmp_path / "out" / "exp.json")
    assert doc["completed_games"] == 5
    errors = [g for g in doc["games"] if g["condition_index"] == 0]
    assert all("result" not in g and g["error"]["type"] == "ValueError" for g in errors)
    assert all(g["error"]["message"] and "Traceback" in g["error"]["traceback"] for g in errors)
    assert all("error" not in g and "result" in g for g in doc["games"] if g["condition_index"] == 1)


@pytest.mark.parametrize(
    "spec",
    [
        [],
        {"conditions": []},
        {"conditions": [OPEN | {"games": 1}], "extra": 1},
        {"conditions": [OPEN]},
        {"conditions": [OPEN | {"games": 1, "seed": 3}]},
        {"conditions": [OPEN | {"games": 0}]},
        {"conditions": [OPEN | {"games": 1.0}]},
        {"conditions": [OPEN | {"games": 1, "T": 0}]},
        {"conditions": [OPEN | {"games": 1, "T": "inf"}]},
        {"conditions": [OPEN | {"games": 1, "T": True}]},
        {"conditions": [OPEN | {"games": 1, "boundary": "torus"}]},
        {"conditions": [OPEN | {"games": 1, "d": "2"}]},
        {"conditions": [OPEN | {"games": 1, "rho": "0.1"}]},
        {"conditions": [OPEN | {"games": 1}, OPEN | {"games": 2}]},
    ],
)
def test_invalid_spec_is_rejected_before_anything_is_written(tmp_path, spec):
    path = tmp_path / "exp.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    with pytest.raises(SpecError):
        run(path, tmp_path / "out", workers=2)
    assert not (tmp_path / "out").exists()


def test_result_dir_must_not_hold_the_spec_itself(tmp_path):
    spec = write_spec(tmp_path, [{**OPEN, "games": 1}])
    with pytest.raises(SpecError):
        run(spec, spec.parent, workers=2)
    assert spec.with_suffix(".jsonl").exists() is False


SLOW = {"d": 2, "L": 300, "boundary": "open", "rho": 0.2, "T": None}  # seed_base 5 では1ゲーム 0.5 秒ほど。ほかのシードでは数分かかることがある


def start_run(spec, out, *args):
    return subprocess.Popen([sys.executable, "-m", "experiment", "run", str(spec), "--dir", str(out), *args],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")


def wait_for(condition, timeout=30):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def test_two_runs_of_the_same_experiment_share_the_games(tmp_path):
    spec = write_spec(tmp_path, [{**SLOW, "games": 6}, {**OPEN, "games": 10}])
    out = tmp_path / "out"
    write_log(out / "exp.jsonl", spec, 5, [])
    runs = [start_run(spec, out, "--workers", "2") for _ in range(2)]
    for p in runs:
        p.communicate(timeout=120)
        assert p.returncode == 0

    doc = read_json(out / "exp.json")
    keys = [(g["condition_index"], g["game_index"]) for g in doc["games"]]
    assert keys == [(0, i) for i in range(6)] + [(1, i) for i in range(10)]
    assert sorted(p.name for p in out.iterdir()) == ["exp.json"]


def test_a_dead_runs_games_are_taken_over(tmp_path):
    spec = write_spec(tmp_path, [{**OPEN, "games": 3}])
    write_log(tmp_path / "out" / "exp.jsonl", spec, 5, [(0, 0, 0)])
    claims = tmp_path / "out" / "exp.claims"
    claims.mkdir()
    (claims / "0-0").touch()  # 終わったゲームの印
    (claims / "0-1").touch()  # 解いている途中で死んだ実行の印
    run(spec, tmp_path / "out", workers=2)

    doc = read_json(tmp_path / "out" / "exp.json")
    assert [g["game_index"] for g in doc["games"]] == [0, 1, 2]
    assert [g["result"]["seconds"] == -1.0 for g in doc["games"]] == [True, False, False]
    assert not claims.exists()


def test_first_interrupt_finishes_the_running_games_and_stops(tmp_path):
    spec = write_spec(tmp_path, [{**SLOW, "games": 4}])
    out = tmp_path / "out"
    write_log(out / "exp.jsonl", spec, 5, [])
    p = start_run(spec, out, "--workers", "1")
    claims = out / "exp.claims"
    wait_for(lambda: claims.exists() and any(claims.iterdir()))
    p.send_signal(signal.SIGINT)
    stdout, _ = p.communicate(timeout=60)

    assert p.returncode == 0
    assert "新しいゲームを取らず" in stdout
    header, games, _ = read_log(out / "exp.jsonl")
    assert 1 <= len(games) < 4
    assert list(claims.iterdir()) == []
    run(spec, out, workers=2)
    assert read_json(out / "exp.json")["completed_games"] == 4


def test_second_interrupt_stops_at_once(tmp_path):
    spec = write_spec(tmp_path, [{**SLOW, "games": 4}])
    out = tmp_path / "out"
    write_log(out / "exp.jsonl", spec, 5, [])
    p = start_run(spec, out, "--workers", "1")
    claims = out / "exp.claims"
    wait_for(lambda: claims.exists() and any(claims.iterdir()))
    p.send_signal(signal.SIGINT)
    time.sleep(0.05)
    p.send_signal(signal.SIGINT)
    _, stderr = p.communicate(timeout=60)

    assert p.returncode == 130
    assert "中断した" in stderr
    assert list(claims.iterdir()) == []


def test_workers_command_limits_a_running_experiment(tmp_path):
    spec = write_spec(tmp_path, [{**SLOW, "games": 4}])
    out = tmp_path / "out"
    write_log(out / "exp.jsonl", spec, 5, [])
    main(["workers", str(out / "exp.jsonl"), "1"])
    assert (out / "exp.workers").read_text(encoding="utf-8").strip() == "1"

    p = start_run(spec, out)
    claims = out / "exp.claims"
    most = 0
    while p.poll() is None:
        if claims.exists():
            most = max(most, len(list(claims.iterdir())))
        time.sleep(0.01)
    assert p.returncode == 0
    assert most == 1
    assert read_json(out / "exp.json")["completed_games"] == 4


@pytest.mark.skipif((os.process_cpu_count() or 1) < 2, reason="1つの実行は CPU の数までしか並列に解かない")
def test_workers_command_raises_the_limit_while_running(tmp_path):
    spec = write_spec(tmp_path, [{**SLOW, "games": 8}])
    out = tmp_path / "out"
    write_log(out / "exp.jsonl", spec, 5, [])
    p = start_run(spec, out, "--workers", "1")
    claims = out / "exp.claims"
    wait_for(lambda: claims.exists() and any(claims.iterdir()))
    main(["workers", str(out / "exp.jsonl"), "2"])
    wait_for(lambda: len(list(claims.iterdir())) == 2)
    p.communicate(timeout=60)
    assert p.returncode == 0


def test_workers_command_refuses_a_finished_experiment(tmp_path):
    spec = write_spec(tmp_path, [{**OPEN, "games": 1}])
    run(spec, tmp_path / "out", workers=1)
    with pytest.raises(SystemExit):
        main(["workers", str(tmp_path / "out" / "exp.jsonl"), "2"])
