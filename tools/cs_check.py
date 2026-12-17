"""コアサイズ探索の変更で出力が変わらないことを確かめる。

python cs_check.py run OUT.jsonl GROUP [GROUP ...]   PYTHONPATH の solver でゲームを解き、結果を JSON 行で書く
python cs_check.py compare A.jsonl B.jsonl          2つの結果を (d, periodic, rho, T, seed) ごとに比べる

各ゲームで c_max, hardest, alpha に加え、at_most の呼び出し (cell, bound, 結果) の列の SHA-256 も残す。
コアサイズが厳密なら、driver の呼び出し順も結果も変わらないので、この列は元のコードと一致するはず。
"""
import hashlib
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed

GROUPS = {
    "p3_16": [(3, True, 0.16, 4, s) for s in range(8)],
    "p4_06": [(4, True, 0.06, 4, s) for s in (0, 1)],
    "o3_20": [(3, False, 0.20, 4, s) for s in range(8)],
    "p3_20": [(3, True, 0.20, 4, s) for s in range(8)],
    "o4_06": [(4, False, 0.06, 4, s) for s in range(4)],
    "p3_16inf": [(3, True, 0.16, None, s) for s in range(8) if s != 4],  # seed 4 は R_inf が勝利で k が大きくなり、10 分を超える
    "p3_16s4T6": [(3, True, 0.16, 6, 4)],
    "p2_20": [(2, True, 0.20, 4, s) for s in range(4)],
}


def one(job):
    import solver.core as core
    from solver import solve

    d, periodic, rho, T, seed = job
    log = []
    orig = core.CoreSearch.at_most

    def at_most(self, cell, bound):
        r = orig(self, cell, bound)
        log.append((cell, bound, r))
        return r

    core.CoreSearch.at_most = at_most
    try:
        r = solve(d, {2: 64, 3: 16, 4: 8}[d], periodic, rho, seed, T)
    finally:
        core.CoreSearch.at_most = orig
    c = r.c_max if isinstance(r.c_max, int) else r.c_max.value
    return {"d": d, "periodic": periodic, "rho": rho, "T": "inf" if T is None else T, "seed": seed, "c_max": c,
            "hardest": sorted(r.hardest), "alpha": r.alpha, "seconds": round(r.seconds, 3),
            "at_most_calls": len(log), "at_most_found": sum(x[2] is not None for x in log),
            "at_most_sha": hashlib.sha256(repr(log).encode()).hexdigest()[:16]}


def key(g):
    return (g["d"], g["periodic"], g["rho"], str(g["T"]), g["seed"])


def run(out, groups):
    jobs = [job for g in groups for job in GROUPS[g]]
    # 重いゲームを先に投げて、全体が早く終わるようにする
    jobs.sort(key=lambda j: -(j[0] == 4))
    workers = int(os.environ.get("CS_WORKERS", "4"))
    with ProcessPoolExecutor(workers) as pool, open(out, "a", encoding="utf-8") as f:
        for fut in as_completed([pool.submit(one, job) for job in jobs]):
            g = fut.result()
            print(json.dumps({k: v for k, v in g.items() if k != "hardest"}), flush=True)
            f.write(json.dumps(g) + "\n")
            f.flush()


def load(path):
    with open(path, encoding="utf-8") as f:
        return {key(g): g for g in map(json.loads, f) if g}


def compare(a_path, b_path):
    a, b = load(a_path), load(b_path)
    common = sorted(set(a) & set(b), key=str)
    bad = 0
    for k in common:
        fields = ["c_max", "hardest", "alpha"] + (["at_most_calls", "at_most_sha"] if "at_most_sha" in a[k] and "at_most_sha" in b[k] else [])
        diff = [f for f in fields if a[k][f] != b[k][f]]
        bad += bool(diff)
        print("DIFF" if diff else "same", k, diff or "", f"{a[k]['seconds']}s -> {b[k]['seconds']}s")
    print(f"{len(common)} games compared, {bad} differ, only in A: {len(set(a) - set(b))}, only in B: {len(set(b) - set(a))}")
    return bad


if __name__ == "__main__":
    cmd, *args = sys.argv[1:]
    if cmd == "run":
        run(args[0], args[1:])
    else:
        sys.exit(1 if compare(*args) else 0)
