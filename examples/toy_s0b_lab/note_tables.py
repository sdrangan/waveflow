"""note_tables.py -- the markdown tables of NOTE.md, from L1-L5's JSON (no transcription by hand).

    python -m examples.toy_s0b_lab.note_tables > /tmp/tables.md
"""
from __future__ import annotations

import json

from examples.toy_s0b_lab.common import LAB


def load(t):
    p = LAB / f"{t}.json"
    return json.loads(p.read_text()) if p.exists() else {"rows": {}}


def md(header, rows) -> str:
    out = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    out += ["| " + " | ".join("" if c is None else str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def l1() -> str:
    d = load("L1")
    rows = []
    for k, f in (d.get("fit") or {}).items():
        ph = f["build_phases"] or {}
        at = f["cycles_per_s_at"]
        rows.append([f["design"], f["condition"], f"{f['build_s']:.1f}",
                     f"{ph.get('compile_rtl', 0):.1f} / {ph.get('elaborate', 0):.1f} / {ph.get('compile_tb', 0):.1f}",
                     f"{f['startup_s']:.2f}", f"{f['cycles_per_s_fit']:,.0f}",
                     " / ".join(f"{v:,.0f}" for v in at.values())])
    t = md(["design", "condition", "build s", "rtl / elab / tb s", "run start-up s", "cycles/s (fit)",
            "cycles/s at 1e6 / 3e6 / 1e7"], rows)
    py = [(k, r) for k, r in d["rows"].items() if "/pysim/" in k]
    if py:
        t += "\n\n" + md(["design", "pysim cycles", "pysim s", "pysim cycles/s", "golden ok"],
                         [[r["design"], f"{r['sim_cycles']:,}", r["run_s"], f"{r['cycles_per_s']:,.0f}",
                           r["ok"]] for _, r in py])
    return t


def l2() -> str:
    d = load("L2")
    rows = []
    for r in d.get("summary", []):
        dec = r.get("decisions", {})
        dtxt = "; ".join(f"{k}: {v['rr_explains']}/{v['contested']} RR, {v['oldest_first_explains']}/"
                         f"{v['contested']} oldest" for k, v in dec.items())
        rows.append([r["mode"], r["kind"], r["probe"], r["grant_W"] or "-", r["grant_R"] or "-",
                     ",".join(map(str, r["idle_at_switch"])) or "-",
                     ",".join(map(str, r["idle_same_master"])) or "-",
                     ",".join(map(str, r["data_period"])) or "-", r["span_rtl"], r["span_pysim"],
                     r["span_err_pct"], dtxt or "-"])
    return md(["mode", "master", "probe", "grant W", "grant R", "idle at switch", "idle same master",
               "data period", "span RTL", "span pysim", "pysim err %", "contested grants"], rows)


def l2_matrix() -> str:
    """Probes x (mode, master): the grant order at the memory (W / R) and the span, RTL vs pysim."""
    d = load("L2")
    cols = [("SAMD", "blk"), ("SAMD", "pipe"), ("SASD", "blk"), ("SASD", "pipe")]
    by = {(r["mode"], r["kind"], r["probe"]): r for r in d.get("summary", [])}
    probes = list(d["header"].get("probes", {}))
    rows = []
    for pr in probes:
        cells = []
        for m, k in cols:
            r = by.get((m, k, pr))
            if r is None:
                cells.append("")
                continue
            g = " ".join(x for x in (f"W {r['grant_W']}" if r["grant_W"] else "",
                                     f"R {r['grant_R']}" if r["grant_R"] else "") if x)
            cells.append(f"{g}; {r['span_rtl']} / {r['span_pysim']:g} ({r['span_err_pct']:+g} %)")
        rows.append([pr, *cells])
    t = md(["probe", *[f"{m} {k}: grant; span RTL / pysim" for m, k in cols]], rows)
    # Gaps and the per-decision test, per column.
    rows = []
    for m, k in cols:
        rs = [r for (mm, kk, _), r in by.items() if (mm, kk) == (m, k)]
        sw = sorted({x for r in rs for x in r["idle_at_switch"]})
        same = sorted({x for r in rs for x in r["idle_same_master"]})
        con = sum(v["contested"] for r in rs for v in r["decisions"].values())
        rr = sum(v["rr_explains"] for r in rs for v in r["decisions"].values())
        old = sum(v["oldest_first_explains"] for r in rs for v in r["decisions"].values())
        app = sum(v["rr_applicable"] for r in rs for v in r["decisions"].values())
        only_rr = sum(v["sequence"].count("*") for r in rs for v in r["decisions"].values())
        rows.append([m, k, ",".join(map(str, sw)) or "-", ",".join(map(str, same)) or "-", con,
                     f"{rr} of {app}", old, only_rr])
    t += "\n\n" + md(["mode", "master", "idle cycles at a switch of master", "idle between one master's bursts",
                        "contested grants", "round robin explains (of those with a previous grant in the probe)",
                        "oldest-first explains", "explained by round robin only"], rows)
    return t


def l3() -> str:
    """Compact: per rate, burst and mapping (the bank count, 1 / 2 / 4, changes nothing: checked)."""
    d = load("L3")
    pts = {k: r for k, r in d["rows"].items() if k.startswith("point/")}
    groups: dict = {}
    for r in pts.values():
        s = dict(r["summary"])
        s.pop("turnaround", None)
        sig = json.dumps(s, sort_keys=True)
        groups.setdefault((r["rate"], r["burst"], r["mapping"]), {}).setdefault(sig, []).append(r["banks"])
    same = all(len(v) == 1 for v in groups.values())
    rows = []
    for (rate, b, mp), sigs in sorted(groups.items(), key=lambda kv: (-kv[0][0], kv[0][1], kv[0][2])):
        r = next(x for x in pts.values() if (x["rate"], x["burst"], x["mapping"]) == (rate, b, mp))
        s = r["summary"]

        def med(x):
            return None if not s.get(x) else (f"{s[x]['median']:g}" + (f" ({s[x]['min']:g}-{s[x]['max']:g})"
                                                                      if s[x]["min"] != s[x]["max"] else ""))
        turn = (s.get("turnaround") or {}).get("read")
        rows.append([rate, b, mp, ",".join(map(str, sorted(b_ for v in sigs.values() for b_ in v))),
                     s["read_lone"], med("read_b2b_period"), s["write_lone"], med("write_burst"),
                     med("write_period"), med("write_aw_after_b"), s["writer_waits_for_b"],
                     (f"{turn['cycles']:g}" if turn and mp == "split" else "(contended)" if turn else None)])
    t = (f"Bank count makes no difference at any point: {same}.\n\n"
         + md(["rate", "burst n", "map", "banks", "read AR-RLAST lone", "read period b2b", "write AW-B lone",
               "write AW-B", "write period", "B to next AW", "writer waits for B", "read turnaround"], rows))
    mc = [(k, r) for k, r in d["rows"].items() if k.startswith("memcal/")]
    if mc:
        t += "\n\n" + md(["rate", "read init", "read per word", "write init", "write per word", "serialize", "s"],
                         [[r["rate"], *(f"{(r['stored'] or {}).get(x, {}).get(y, 0):.2f}" for x in ("read", "write")
                                         for y in ("init", "per_word")), (r["stored"] or {}).get("serialize"),
                           r["wall_s"]] for _, r in mc])
    return t


def l4() -> str:
    d = load("L4")
    out = []
    rf = [r for k, r in d["rows"].items() if k.startswith("rf/")]
    if rf:
        rows = []
        for r in sorted(rf, key=lambda r: r["depth"]):
            t = r["total"]
            k = next(iter((r.get("instances") or {}).values()), {})
            rows.append([r["depth"], t.get("lut"), t.get("ff"), t.get("bram", 0), t.get("dsp", 0),
                         f"{k.get('lut')} / {k.get('ff')} / {k.get('bram', 0)}",
                         t.get("bram", 0) - k.get("bram", 0), r.get("wns_synth_ns"),
                         r["tool_s"].get("vitis-run"), f"{r['synth_s']:.0f}"])
        out.append(md(["depth (words)", "LUT", "FF", "BRAM18", "DSP", "kernel LUT / FF / BRAM18",
                       "bram_t2p BRAM18", "WNS synth ns", "csynth s", "synth s"], rows))
    xb = [r for k, r in d["rows"].items() if k.startswith("xbar/")]
    if xb:
        rows = []
        for r in sorted(xb, key=lambda r: (r["shape"], r["dw"], r["mode"])):
            s, i = r["synth"] or {}, r["impl"] or {}
            rows.append([r["shape"], r["mode"], r["dw"], s.get("lut"), s.get("ff"), i.get("lut"), i.get("ff"),
                         i.get("bram", 0), r.get("wns_ns"), f"{r['synth_s']:.0f} + {r['impl_s']:.0f}"])
        out.append(md(["shape", "mode", "bits", "LUT synth", "FF synth", "LUT impl", "FF impl", "BRAM18",
                       "WNS ns (impl)", "synth + impl s"], rows))
    mc = [r for k, r in d["rows"].items() if k.startswith("mc/")]
    if mc:
        rows = []
        for r in sorted(mc, key=lambda r: r["burst"]):
            t = r["total"]
            kids = {h["instance"]: h["counters"] for h in r["hier"] if h["depth"] == 1}

            def part(*names):
                c = [kids[n] for n in names if n in kids]
                return "/".join(str(sum(x.get(k, 0) for x in c)) for k in ("lut", "ff", "bram"))
            rd = part("gmem0_m_axi_U", "mem_r_stream_framed_task_64_U0")
            wr = part("gmem1_m_axi_U", "mem_w_stream_framed_done_task_64_8_U0")
            cs = (r.get("csynth") or {}).get("mem_copy", {})
            rows.append([r["burst"], t.get("lut"), t.get("ff"), t.get("bram", 0), t.get("dsp", 0), rd, wr,
                         f"{cs.get('LUT')}/{cs.get('FF')}/{cs.get('BRAM_18K')}", r.get("wns_synth_ns"),
                         f"{r['synth_s']:.0f}"])
        out.append(md(["max burst", "LUT", "FF", "BRAM18", "DSP", "MemRStream (task + gmem0 adapter) LUT/FF/BRAM18",
                       "MemWStream (task + gmem1 adapter) LUT/FF/BRAM18", "csynth estimate LUT/FF/BRAM18",
                       "WNS synth ns", "synth s"], rows))
    return "\n\n".join(out)


def l5() -> str:
    d = load("L5")
    if not d.get("charged"):
        return ""
    rows = [[r["unit"], r["what"], r["seconds"], r["source"]] for r in d["charged"]]
    rows.append(["**total**", "", f"**{d['calibration_s']}** ({d['calibration_s'] / 3600:.2f} h)", ""])
    t = md(["unit", "run", "tool-seconds", "source"], rows)
    ex = d.get("charged_conservative_extra") or []
    if ex:
        rows = [[r["unit"], r["what"], r["seconds"], r["source"]] for r in ex]
        rows.append(["**conservative total**", "", f"**{d['calibration_s_conservative']}** "
                     f"({d['calibration_s_conservative'] / 3600:.2f} h)", ""])
        t += "\n\nThe rest of L4 (charged only in the conservative variant):\n\n" + md(
            ["unit", "run", "tool-seconds", "source"], rows)
    t += "\n\nNot charged:\n\n" + md(["unit", "what", "seconds", "source"],
                                     [[r["unit"], r["what"], r["seconds"], r["source"]] for r in d["not_charged"]])
    return t


if __name__ == "__main__":
    for name, f in (("L1", l1), ("L2", l2_matrix), ("L2 full", l2), ("L3", l3), ("L4", l4), ("L5", l5)):
        print(f"### {name}\n\n{f()}\n")
