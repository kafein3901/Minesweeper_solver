import json
import platform

import pytest

from experiment.prior import read_prior
from experiment.spec import Condition, SpecError

VERSION = {"version": "0.4.0", "commit": "abc", "dirty": False, "compat": 7}
OPEN = Condition(3, 16, "open", 0.16, 4)
PERIODIC = Condition(3, 16, "periodic", 0.16, None)


def bench_file(tmp_path, configs, version=VERSION, machine=None, name="bench.json"):
    """bench/bench.py run の出力の形のファイルを作る。configs は (d, L, periodic, rho, T, ゲームの記録の列) の列。"""
    machine = machine or {"platform": platform.platform(), "processor": platform.processor(), "cpu_count": 4, "python": "3.14.0"}
    specs = [{"d": d, "L": L, "periodic": p, "rho": rho, "T": T, "games": len(games), "game_timeout": 600} for d, L, p, rho, T, games in configs]
    names = [f"config {k}" for k in range(len(configs))]
    data = {
        "format": 1,
        "solver_version": {**version, "commit": "def", "dirty": True},
        "machine": machine,
        "suite": {"name": "custom", "configs": specs, "config_budget": 600, "wall_budget": 1800},
        "summaries": [{"config": n} for n in names],
        "games": {n: c[-1] for n, c in zip(names, configs)},
    }
    path = tmp_path / name
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


SOLVED = [{"seed": 0, "c_max": 2, "alpha": 1.0, "seconds": 1.5}, {"seed": 1, "c_max": 3, "alpha": 0.5, "seconds": 4.0}]


def test_games_of_the_same_condition_are_used_and_others_are_not(tmp_path):
    path = bench_file(tmp_path, [
        (3, 16, False, 0.16, 4, SOLVED),
        (3, 16, False, 0.20, 4, [{"seed": 0, "c_max": 2, "alpha": 1.0, "seconds": 99.0}]),
        (3, 16, True, 0.16, None, [{"seed": 0, "c_max": 2, "alpha": 1.0, "seconds": 7.0}]),
        (3, 16, True, 0.16, 4, [{"seed": 0, "c_max": 2, "alpha": 1.0, "seconds": 98.0}]),
    ])
    samples, line = read_prior(path, [PERIODIC, OPEN], VERSION)
    assert sorted(samples) == [(0, 7.0), (1, 1.5), (1, 4.0)]
    assert line == f"{path} から 2 条件 3 ゲームを使う"


def test_a_timed_out_game_counts_with_its_timeout_and_errors_and_skips_do_not(tmp_path):
    games = [{"seed": 0, "timeout": 600}, {"seed": 1, "error": "ValueError()"}, {"seed": 2, "skipped": True}, SOLVED[0]]
    samples, line = read_prior(bench_file(tmp_path, [(3, 16, False, 0.16, 4, games)]), [OPEN], VERSION)
    assert sorted(samples) == [(0, 1.5), (0, 600)]
    assert line.endswith(" から 1 条件 2 ゲームを使う")


@pytest.mark.parametrize(
    ("version", "machine", "reason"),
    [
        ({**VERSION, "version": "0.3.1"}, None, "は版 0.3.1 の結果なので使わない"),
        ({**VERSION, "compat": 6}, None, "は互換番号 6 の結果なので使わない"),
        (VERSION, {"platform": "Windows-11-10.0.26100-SP0", "processor": platform.processor()}, "は別の計測機（Windows-11-10.0.26100-SP0、"),
        (VERSION, {"platform": platform.platform(), "processor": "another cpu"}, "は別の計測機（"),
    ],
)
def test_results_of_another_version_or_machine_are_not_used(tmp_path, version, machine, reason):
    path = bench_file(tmp_path, [(3, 16, False, 0.16, 4, SOLVED)], version=version, machine=machine)
    samples, line = read_prior(path, [OPEN], VERSION)
    assert samples == []
    assert line.startswith(f"{path} {reason}")


def test_commit_and_uncommitted_changes_do_not_matter(tmp_path):
    samples, _ = read_prior(bench_file(tmp_path, [(3, 16, False, 0.16, 4, SOLVED)]), [OPEN], {**VERSION, "commit": "xyz", "dirty": False})
    assert len(samples) == 2


def test_no_matching_condition_is_reported(tmp_path):
    path = bench_file(tmp_path, [(3, 16, False, 0.20, 4, SOLVED), (3, 16, False, 0.16, 4, [{"seed": 0, "skipped": True}])])
    assert read_prior(path, [OPEN], VERSION) == ([], f"{path} に同じ条件の使える記録がない")


def test_a_file_of_another_format_is_not_used(tmp_path):
    path = tmp_path / "old.json"
    path.write_text(json.dumps({"format": 2}), encoding="utf-8")
    assert read_prior(path, [OPEN], VERSION) == ([], f"{path} は bench.py run の format 1 の出力ではないので使わない")


def test_a_missing_file_is_an_error(tmp_path):
    with pytest.raises(SpecError):
        read_prior(tmp_path / "missing.json", [OPEN], VERSION)
