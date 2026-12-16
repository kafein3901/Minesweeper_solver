"""1ゲームを解きながら、infer に渡した制約を順に pickle で保存する。python dump.py d periodic rho seed T outdir"""
import pickle, sys, time
from pathlib import Path
import solver.driver as drv
import solver.inference as inf

d, periodic, rho, seed, T, out = sys.argv[1:]
out = Path(out); out.mkdir(parents=True, exist_ok=True)
orig = inf.infer
n = [0]
def rec(constraints, complete=True):
    n[0] += 1
    p = out / f"{n[0]:04d}_{'c' if complete else 'p'}.pkl"
    p.write_bytes(pickle.dumps([(sorted(c.scope), c.value) for c in constraints]))
    t = time.perf_counter()
    r = orig(constraints, complete)
    print(p.name, len(constraints), f"{time.perf_counter()-t:.3f}s", flush=True)
    return r
drv.infer = rec
r = drv.solve(int(d), {2:64,3:16,4:8}[int(d)], periodic == "1", float(rho), int(seed), None if T == "inf" else int(T))
print(r.c_max, f"{r.seconds:.1f}s")
