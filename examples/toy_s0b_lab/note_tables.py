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
            inst = "; ".join(f"{n}: {c.get('lut')} LUT {c.get('ff')} FF {c.get('bram', 0)} BRAM18"
                             for n, c in (r.get("instances") or {}).items())
            rows.append([r["depth"], t.get("lut"), t.get("ff"), t.get("bram", 0), t.get("dsp", 0), t.get("lutram"),
                         r.get("wns_ns"), inst])
        out.append(md(["depth", "LUT", "FF", "BRAM18", "DSP", "LUTRAM", "WNS ns", "instances"], rows))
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
            rd = {k: v for k, v in kids.items() if "_r" in k or "read" in k or "a2s" in k.lower()}
            rows.append([r["burst"], t.get("lut"), t.get("ff"), t.get("bram", 0), t.get("dsp", 0),
                         "; ".join(f"{k}: {v.get('lut')}/{v.get('ff')}/{v.get('bram', 0)}" for k, v in kids.items()),
                         f"{r['synth_s']:.0f}"])
        out.append(md(["burst", "LUT", "FF", "BRAM18", "DSP", "children LUT/FF/BRAM18", "synth s"], rows))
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
    for name, f in (("L1", l1), ("L2", l2), ("L3", l3), ("L4", l4), ("L5", l5)):
        print(f"### {name}\n\n{f()}\n")
