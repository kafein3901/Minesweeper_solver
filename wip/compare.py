import pickle, sys, time, glob
sys.path.insert(0, r"C:/Users/Shige/AppData/Local/Temp/claude/s/525353545877/scratchpad")
from cdcl import Cdcl
import solver.inference as inf
from solver.knowledge import Constraint
def cdcl_infer(cs):
    reg = inf.regions_of(cs); sizes = [len(c) for c in reg.cells]
    m = Cdcl(sizes, reg.members, [c.value for c in cs])
    sol = m.find(None, [0]*len(sizes))
    hm = [n > 0 for n in sol]; hs = [n < s for n, s in zip(sol, sizes)]; guide = sol
    for r in range(len(sizes)):
        for ms, seen in ((True, hm), (False, hs)):
            if not seen[r]:
                s2 = m.find((r, ms), guide)
                if s2 is not None:
                    assert all(sum(s2[q] for q in reg.members[j]) == cs[j].value for j in range(len(cs)))
                    for q, n in enumerate(s2):
                        hm[q] |= n > 0; hs[q] |= n < sizes[q]
                    guide = s2
    det = {y: (0 if not hm[r] else 1) for r, cells in enumerate(reg.cells) if not (hm[r] and hs[r]) for y in cells}
    return det, m
for f in sys.argv[1:]:
    cs = [Constraint(frozenset(s), v) for s, v in pickle.load(open(f, "rb"))]
    t = time.perf_counter(); ref = inf.infer(cs).determined; t1 = time.perf_counter() - t
    t = time.perf_counter(); got, m = cdcl_infer(cs); t2 = time.perf_counter() - t
    print(f.split("states")[1], "same" if ref == got else f"DIFF ref={len(ref)} got={len(got)}", f"old {t1:.2f}s cdcl {t2:.2f}s consistent={m.consistent}", flush=True)
