"""Where the pool with catch-up misses blocks the golden answers present, against the ring with catch-up."""
import sys, numpy as np
from examples.aoa_detect.dse.oracle import WORKLOADS, golden_kw, system_kw, workload
from examples.aoa_detect.dse.space import Design
from examples.aoa_detect.golden import AoaGolden, GoldenConfig
from examples.aoa_detect.score import block_answers
from examples.aoa_detect.study import system_decisions
from examples.aoa_detect.system import AoaSystem
from examples.aoa_detect.workload import timing_workload
wl, nb, seed = "siteg", int(sys.argv[1]) if len(sys.argv) > 1 else 600, 1
blocks, truth, _ = workload(seed, nb, wl)
wcfg = timing_workload(seed=seed, **WORKLOADS[wl])
g = AoaGolden(GoldenConfig(C=12, **golden_kw(wl))); g.run(blocks)
gdec = g.decisions
ga = block_answers(gdec, nb, wcfg)
P = dict(n_banks=2, A=16, n_search=2, n_check=1, n_cred=16, catch_up=True, wpc=2)
out = {}
for name, d in (("pool R2", Design(**P, R=2, store="pool")), ("ring R4", Design(**P, R=4, store="ring"))):
    s = AoaSystem(golden=AoaGolden(GoldenConfig(C=12, **golden_kw(wl))), **system_kw(d, "pysim")).run(blocks, tail_blocks=30)
    dec = system_decisions(s)
    a = block_answers(dec, nb, wcfg)
    miss = ga.present & ~a.present; fa = a.present & ~ga.present
    out[name] = (s, dec, a)
    print(f"== {name}: occupied {ga.present.sum()} missed {miss.sum()} fa {fa.sum()}  ctl {dict(s.ctl.counts)}  cap {dict(s.cap.counts)}"
          + (f" pool {s.cap.decide.pool_counts}" if hasattr(s.cap.decide, 'pool_counts') else ""))
    # stream-level comparison
    sm = ga.stream_active & ~a.stream_active
    print("   stream-blocks golden-active but design-inactive:", int(sm.sum()), " design-active golden-inactive:", int((a.stream_active & ~ga.stream_active).sum()))
    runs = []
    for j in range(sm.shape[0]):
        b = 0
        while b < nb:
            if sm[j, b]:
                e = b
                while e < nb and sm[j, e]: e += 1
                runs.append((j, b, e)); b = e
            else: b += 1
    print("   runs (stream, start, end):", len(runs), "lengths", np.bincount([e - b for _, b, e in runs])[:20].tolist())
    for j, b, e in runs[:12]:
        gd = [(d.block, d.kind[0]) for d in gdec if d.channel == j and b - 30 <= d.block <= e + 5]
        dd = [(d.block, d.kind[0]) for d in dec if d.channel == j and b - 30 <= d.block <= e + 5]
        print(f"   s{j} [{b},{e}) golden {gd}  design {dd}")
