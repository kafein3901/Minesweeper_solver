import pickle, sys, time, random
sys.path.insert(0, r"C:/Users/Shige/AppData/Local/Temp/claude/s/525353545877/scratchpad")
from cdcl import Cdcl
from solver.knowledge import Constraint
from solver.inference import regions_of
cs = [Constraint(frozenset(s), v) for s, v in pickle.load(open(sys.argv[1], "rb"))]
reg = regions_of(cs); sizes = [len(c) for c in reg.cells]; vals = [c.value for c in cs]; R = len(sizes)
m = Cdcl(sizes, reg.members, vals); sol = m.find(None, [0]*R)
hm = [n > 0 for n in sol]; hs = [n < s for n, s in zip(sol, sizes)]; guide = sol; infeasible = []
t0 = time.perf_counter()
for r in range(R):
    for ms, seen in ((True, hm), (False, hs)):
        if not seen[r]:
            s2 = m.find((r, ms), guide)
            if s2 is None: infeasible.append((r, ms))
            else:
                for q, n in enumerate(s2): hm[q] |= n > 0; hs[q] |= n < sizes[q]
                guide = s2
print("infeasible sides", len(infeasible), f"{time.perf_counter()-t0:.1f}s", flush=True)
random.seed(1)
for r, ms in random.sample(infeasible, 12):
    f = Cdcl(sizes, reg.members, vals); t = time.perf_counter()
    s3 = f.find((r, ms), sol)
    print("side", r, ms, "fresh:", "INFEASIBLE" if s3 is None else "FEASIBLE (bug)", f"{time.perf_counter()-t:.1f}s", flush=True)
