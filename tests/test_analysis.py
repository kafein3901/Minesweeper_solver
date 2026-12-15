import csv
import json
from pathlib import Path

import pytest

from analysis.__main__ import main
from analysis.load import CMax, ResultFileError, load_results
from analysis.stats import summarize, survival, wilson

V1 = {"version": "0.1.0", "commit": "737c296aaaa", "dirty": False}
V2 = {"version": "0.1.0", "commit": "0857524bbbb", "dirty": False}


def cond(d=2, L=8, boundary="open", rho=0.16, T=3):
    return {"d": d, "L": L, "boundary": boundary, "rho": rho, "T": T}


def write_result(path, name, seed_base, games, provisional=False):
    """docs/results-format.md の完了版・暫定版の形でファイルを書く。games は (condition, solver_version, c_max か "error")。"""
    conditions = []
    for c, _, _ in games:
        if c not in conditions:
            conditions.append(c)
    counters = {}
    rows = []
    for c, version, c_max in games:
        j = conditions.index(c)
        i = counters.get(j, 0)
        counters[j] = i + 1
        row = {"condition": c, "condition_index": j, "game_index": i, "seed": seed_base * 2**32 + len(rows), "solver_version": version}
        if c_max == "error":
            row["error"] = {"type": "SafetyViolation", "message": "m", "traceback": "t"}
        else:
            row["result"] = {"c_max": c_max, "hardest": [0], "alpha": 1.0, "seconds": 0.01}
        rows.append(row)
    doc = {
        "format": 1,
        "name": name,
        "created": "2026-12-16T10:00:00+09:00",
        "seed_base": seed_base,
        "spec": {"conditions": [dict(c, games=counters[j]) for j, c in enumerate(conditions)]},
        "provisional": provisional,
        "completed_games": len(rows),
        "total_games": len(rows) + (5 if provisional else 0),
        "games": rows,
    }
    path.write_text(json.dumps(doc), encoding="utf-8")
    return str(path)


def read_csv(path):
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


HAND = [1, 2, 2, 3, "over_T", "infinite", "error"]


def test_hand_computed_counts_survival_and_wilson(tmp_path):
    f = write_result(tmp_path / "exp.json", "exp", 1, [(cond(), V1, v) for v in HAND])
    _, games = load_results([f])
    [g] = summarize(games)

    assert g.n == 6
    assert g.errors == 1
    assert g.counts == {1: 1, 2: 2, 3: 1, CMax.OVER_T: 1, CMax.INFINITE: 1}
    # C_max > c のゲーム数：c=0 は全6、c=1 は 1 以外の5、c=2 は 3・T超・∞ の3、c=3 は T超・∞ の2
    assert survival(g.counts, 3) == [(0, 6), (1, 5), (2, 3), (3, 2)]

    # Wilson 区間の両端は (p̂ − p)² = z² p(1 − p)/n の2つの根。z = 1.959963984540054、n = 6 で解いた値
    expected = {
        0: (0.0, 0.39033428790216534),
        1: (0.030053369748306667, 0.5635028221864702),
        2: (0.0967714111057805, 0.7000066848616079),
        3: (0.1876163064826505, 0.8123836935173495),
        5: (0.4364971778135297, 0.9699466302516936),
        6: (0.6096657120978348, 1.0),
    }
    for k, (lo, hi) in expected.items():
        assert wilson(k, 6) == pytest.approx((lo, hi), abs=1e-12)

    out = tmp_path / "out"
    assert main([f, "--out", str(out)]) == 0
    surv = read_csv(out / "survival.csv")
    assert [(r["c"], r["k"], float(r["S"])) for r in surv] == [
        ("0", "6", 1.0),
        ("1", "5", pytest.approx(5 / 6)),
        ("2", "3", 0.5),
        ("3", "2", pytest.approx(2 / 6)),
    ]
    for r in surv:
        assert (float(r["lo"]), float(r["hi"])) == pytest.approx(expected[int(r["k"])], abs=1e-12)
        assert (r["n"], r["errors"], r["T"]) == ("6", "1", "3")
    [inf] = read_csv(out / "infeasible.csv")
    assert (inf["n"], inf["errors"], inf["k_infinite"]) == ("6", "1", "1")
    assert (float(inf["rate"]), float(inf["lo"]), float(inf["hi"])) == pytest.approx((1 / 6, *expected[1]), abs=1e-12)
    counts = read_csv(out / "counts.csv")
    assert [(r["c_max"], r["count"]) for r in counts] == [("1", "1"), ("2", "2"), ("3", "1"), ("over_T", "1"), ("infinite", "1")]


def test_infinite_T_runs_survival_to_largest_finite_value(tmp_path):
    f = write_result(tmp_path / "exp.json", "exp", 1, [(cond(T=None), V1, v) for v in [1, 4, "infinite"]])
    out = tmp_path / "out"
    assert main([f, "--out", str(out)]) == 0
    surv = read_csv(out / "survival.csv")
    assert [(r["T"], r["c"], r["k"]) for r in surv] == [("inf", str(c), str(k)) for c, k in [(0, 3), (1, 2), (2, 2), (3, 2), (4, 1)]]


def test_different_T_or_rho_are_not_mixed(tmp_path):
    games = [(cond(T=3), V1, 1), (cond(T=4), V1, 2), (cond(rho=0.2), V1, 3)]
    _, loaded = load_results([write_result(tmp_path / "exp.json", "exp", 1, games)])
    groups = summarize(loaded)
    assert sorted((g.condition.rho, g.condition.T, g.n) for g in groups) == [(0.16, 3, 1), (0.16, 4, 1), (0.2, 3, 1)]


def test_experiments_merge_only_with_identical_solver_version(tmp_path):
    a = write_result(tmp_path / "a.json", "a", 1, [(cond(), V1, 1)])
    b = write_result(tmp_path / "b.json", "b", 2, [(cond(), V1, 2)])
    c = write_result(tmp_path / "c.json", "c", 3, [(cond(), V2, 3)])
    d = write_result(tmp_path / "d.json", "d", 4, [(cond(), dict(V1, dirty=True), 3)])
    _, games = load_results([a, b, c, d])
    groups = summarize(games)
    by_version = {(g.solver_version.commit, g.solver_version.dirty): g.counts for g in groups}
    assert by_version == {
        ("737c296aaaa", False): {1: 1, 2: 1},
        ("0857524bbbb", False): {3: 1},
        ("737c296aaaa", True): {3: 1},
    }


def test_same_experiment_loaded_twice_is_an_error(tmp_path):
    games = [(cond(), V1, 1)]
    partial = write_result(tmp_path / "exp.provisional.json", "exp", 7, games, provisional=True)
    complete = write_result(tmp_path / "exp.json", "exp", 7, games + [(cond(), V1, 2)])
    with pytest.raises(ResultFileError):
        load_results([partial, complete])
    assert main([partial, complete, "--out", str(tmp_path / "out")]) == 1
    assert not (tmp_path / "out").exists()


def test_provisional_flag_reaches_tables_and_figure_title(tmp_path):
    a = write_result(tmp_path / "a.provisional.json", "a", 1, [(cond(), V1, 1)], provisional=True)
    b = write_result(tmp_path / "b.json", "b", 2, [(cond(), V1, 2), (cond(d=3, L=4), V1, 2)])
    out = tmp_path / "out"
    assert main([a, b, "--out", str(out)]) == 0
    flags = {(r["d"], r["provisional"]) for r in read_csv(out / "infeasible.csv")}
    assert flags == {("2", "true"), ("3", "false")}
    sources = json.loads((out / "sources.json").read_text(encoding="utf-8"))
    assert [(s["name"], s["provisional"]) for s in sources] == [("a", True), ("b", False)]


def test_outputs_are_identical_across_runs_and_inputs_untouched(tmp_path):
    files = [
        write_result(tmp_path / "x.json", "x", 1, [(cond(d=d, L=L), V1, v) for d, L in [(2, 8), (3, 4)] for v in HAND]),
        write_result(tmp_path / "y.provisional.json", "y", 2, [(cond(d=4, L=3), V1, v) for v in [1, 1, "infinite"]], True),
    ]
    before = {f: Path(f).read_bytes() for f in files}

    def run(out):
        assert main(files + ["--out", str(out)]) == 0
        return {p.name: p.read_bytes() for p in sorted(out.iterdir())}

    first = run(tmp_path / "out1")
    second = run(tmp_path / "out2")
    assert first == second
    assert {"counts.csv", "survival.csv", "infeasible.csv", "sources.json"} <= set(first)
    assert any(name.endswith(".png") for name in first)
    assert {f: Path(f).read_bytes() for f in files} == before


def test_out_dir_holding_an_input_file_is_refused(tmp_path):
    f = write_result(tmp_path / "sources.json", "sources", 1, [(cond(), V1, 1)])
    before = Path(f).read_bytes()
    assert main([f, "--out", str(tmp_path)]) == 2
    assert Path(f).read_bytes() == before
