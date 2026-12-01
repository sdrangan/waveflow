"""adaptor.py -- the emitter detector on the three-sector site, as the DSE harness sees it.

``AoaSiteAdaptor`` is ``examples/dse_cg``'s :class:`DseAdaptor` for the agentic study of
``plans/aoa_site_replay.md`` (decided 2026-12-01): the site's space, ring and pool
(``space.designs("v4") + designs("v4_pool")``), the per-block metric, and the C = 12 costs the replay
charges (``dse/replay_site.py``), so the agents and the replay price every step alike.

Every evaluation is answered by replay (``examples/dse_cg/service.ReplayBackend``) from the tables
``table.py`` writes from cache v7; the live tools are not wired (``build_system`` and the tool methods
raise). pysim stands in for RTL's numbers, as in the replay (``site_study.md``, *How far pysim can be
trusted here*).

The parts (the nodes the service synthesizes and caches) are the replay's block configurations
(``replay_site.block_configs``): the capture variant, the search engine, the check unit, the controller
with its pools, the two dispatchers, and the crossbar. A point's resources are the study's resource
model for the whole design (``space.resources``), given as :meth:`unbuilt_resources` with each part's
own numbers zero: the model is per design, not per part.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, ClassVar

from examples.aoa_detect.dse import replay_site as rs
from examples.aoa_detect.dse.space import Design, resources
from examples.dse_cg.adaptor import DseAdaptor

BLOCKS = (200, 500, 2000)


def _h(x: Any) -> str:
    return hashlib.sha1(json.dumps(x, sort_keys=True, default=str).encode()).hexdigest()[:16]


class AoaSiteAdaptor(DseAdaptor):
    name: ClassVar[str] = "aoa_site"
    platform: ClassVar[str] = "xczu48dr_250mhz_vitis2025_1"
    BUILT: ClassVar[dict[str, str]] = {
        "capture": "the capture and power detector with its memory (the ring of R slots, or the pool of "
                   "buffers in the same memories), its banks, and catch-up when on",
        "search": "the search unit: covariance and angular scan on a systolic engine of A x A lanes "
                  "(one build, instantiated n_search times)",
        "check": "the check unit: the power in the tracked direction (one build, n_check times)",
        "controller": "the controller with its tables and the units' pools",
        "dispatch_search": "the dispatcher feeding the search units",
        "dispatch_check": "the dispatcher feeding the check units",
        "xbar": "the AXI crossbar between the units' readers and the memory banks",
    }
    MODELLED: ClassVar[dict[str, str]] = {}

    # -- the space -------------------------------------------------------------------------------

    def space(self) -> dict:
        P = [
            ("store", ("ring", "pool"), "ring",
             "the capture's memory: a ring of R slots (a slot overwritten R blocks after it was written; a "
             "job whose block was overwritten comes back late) or a pool of one-stream buffers in the same "
             "memories (a notified block's buffer held until its answer; with none free the block is not "
             "kept)"),
            ("n_banks", (2, 4), 2, "memory banks: two of 512 bits or four of 256"),
            ("A", (8, 16), 16, "the search engine's lanes: an A x A systolic array"),
            ("n_search", (1, 2, 4), 1, "search units"),
            ("n_check", (1, 2, 4), 1, "check units"),
            ("R", (1, 2, 4, 8), 4,
             "memory depth in blocks: the ring's slots (2, 4 or 8), or the pool's memory as R slots' worth "
             "(1, 2 or 4)"),
            ("n_cred", (4, 16), 16, "the ring's notifications outstanding at most (the pool's are its free "
                                    "buffers: 16 only)"),
            ("catch_up", (False, True), True,
             "when a stream's job is answered, notify the first block that crossed the threshold since "
             "(the ring looks back over its slots; the pool holds that block's buffer while the job is out)"),
        ]
        params = [{"name": n, "kind": "design", "values": list(v), "default": d, "description": t}
                  for n, v, d, t in P]
        params.append({"name": "blocks", "kind": "workload", "values": list(BLOCKS), "default": 2000,
                       "description": "the trace's length in blocks (2,083 cycles each at 250 MHz); the "
                                      "objective is scored on 2,000"})
        return {
            "parameters": params,
            "constraints": [
                {"rule": "store != 'ring' or R in (2, 4, 8)", "why": "the ring's depths"},
                {"rule": "store != 'pool' or R in (1, 2, 4)", "why": "the pool's memory sizes"},
                {"rule": "store != 'pool' or n_cred == 16", "why": "the pool has no separate credits"},
            ],
            "workloads": [
                {"name": "site", "fixes": {}, "valid_for": ["block_error", "miss_rate", "fa_rate",
                                                            "t_delay_p50", "t_delay_p90", "t_delay_p99"],
                 "description": "the three-sector ray-traced site at full load, seed 1"},
                {"name": "accuracy", "fixes": {}, "valid_for": ["golden_miss_rate", "golden_fa_rate"],
                 "description": "the same trace, the golden alone against the truth"},
            ],
        }

    def workload(self, workload: str | dict | None = None) -> tuple[str, dict]:
        if workload is None:
            workload = "site"
        if isinstance(workload, str):
            name, given = workload, {}
        else:
            name, given = workload["name"], {k: v for k, v in workload.items() if k != "name"}
        if name not in {w["name"] for w in self.space()["workloads"]}:
            raise KeyError(f"not a workload of {self.name}: {name!r}")
        return name, self.fill(given, kind="workload")

    def context(self) -> dict:
        return {
            "title": "Emitter detection on a three-sector site: ring or pool",
            "description": (
                "A 16-antenna receiver in each of three sectors watches four frequency channels (C = 12 "
                "streams) for emitters that come and go. A capture writes each stream's blocks of 256 "
                "samples into memory and flags blocks whose energy crosses a threshold; a controller sends "
                "an arrival job to a search unit (covariance and a scan over directions) or a departure job "
                "to a check unit; the units read the block from memory over the crossbar. Each frequency "
                "is reported present or absent in every block, with the direction when present."),
            "data_flow": (
                "samples -> capture (energy, the memory) -> notification -> controller -> dispatcher -> "
                "unit (reads its block over the crossbar) -> result -> controller (decision; answers the "
                "capture)"),
            "metrics": [
                {"name": "block_error", "unit": "fraction",
                 "description": "miss rate (occupied blocks reported empty) plus false-alarm rate (empty "
                                "blocks reported occupied), against the golden's per-block answers"},
                {"name": "miss_rate", "unit": "fraction", "description": "the first term"},
                {"name": "fa_rate", "unit": "fraction", "description": "the second term"},
                {"name": "t_delay_p99", "unit": "cycles at 250 MHz",
                 "description": "per correctly present block, from its last sample to the moment its "
                                "answer can no longer change; the 99th percentile (p50 and p90 too)"},
                {"name": "util", "unit": "fraction",
                 "description": "the resource level: the largest fraction of any resource type of the "
                                "xczu48dr (LUT, FF, DSP, BRAM)"},
            ],
            "modelled": [],
            "workloads": {"site": "the three-sector ray-traced site at full load (seed 1); its first 200, 500 "
                                  "or 2,000 blocks (`blocks`)",
                          "accuracy": "the golden on the same trace, against the truth: what the detector "
                                      "loses with no hardware"},
            "docs": [("the problem", "docs/examples/aoa_detect/problem.md"),
                     ("the algorithm", "docs/examples/aoa_detect/algo.md"),
                     ("the architecture", "docs/examples/aoa_detect/arch.md"),
                     ("the workload", "docs/examples/aoa_detect/workload.md")],
        }

    def costs(self) -> dict:
        """The cost table of ``DSE.md``, in words: the parts' synthesis and the RTL run vary widely."""
        return {
            "golden": "under a second (2,000 blocks)",
            "pysim": "about 12 s at 2,000 blocks (about 3 s at 500), plus each part's calibration once "
                     "(9 s to 6 min a part)",
            "hls_estimate": "not available for this design",
            "synth": "a search engine 2.3 h at 16 x 16 (40 min at 8 x 8), a capture 9 to 15 min, the other "
                     "parts 0.3 to 6 min",
            "rtlsim_build": "about 2 min",
            "rtlsim_run": "about 1 h at 2,000 blocks with one 16 x 16 search unit, 1.9 h with two, 3.75 h "
                          "with four (an 8 x 8 unit about a quarter of a 16 x 16's share; 500 blocks a "
                          "quarter of 2,000)",
        }

    def modules_table(self, link_root) -> str:
        rows = [("`capture.py`", "the capture and power detector, the ring and the pool's decide stage"),
                ("`ring.py`", "the ring's and the pool's memory layouts"),
                ("`controller.py`", "the controller"),
                ("`units.py`, `search_unit.py`", "the search and check units"),
                ("`system.py`", "the whole design in pysim")]
        return "| source (in `examples/aoa_detect/`) | what |\n|---|---|\n" + "\n".join(
            f"| {a} | {b} |" for a, b in rows)

    def build_system(self, params: dict, workload: Any = None, rtl: bool = False) -> Any:
        raise NotImplementedError("the site's agentic study is answered by replay (table.py)")

    def golden(self, params: dict, workload: dict) -> dict:
        raise NotImplementedError("the site's agentic study is answered by replay (table.py)")

    # -- the architecture, by hand (the parts are the replay's block configurations) -----------

    def architecture_at(self, params: dict) -> dict:
        nodes = [{"name": n, "kind": "kernel" if n != "xbar" else "crossbar", "built": True,
                  "description": t} for n, t in sorted(self.BUILT.items())]
        return {"nodes": nodes,
                "interconnects": {"crossbar_masters": [("check", "reader"), ("search", "reader")],
                                  "crossbar_slaves": [("capture", "memory banks")],
                                  "streams": [("notify", (("capture", "m_notif"), ("controller", "s_notif"))),
                                              ("jobs_c", (("controller", "m_check"), ("dispatch_check", "s"))),
                                              ("jobs_s", (("controller", "m_search"), ("dispatch_search", "s"))),
                                              ("state", (("controller", "m_state"), ("capture", "s_state")))],
                                  "interrupts": [], "boundary": ["the samples in", "the results out"]},
                "sizes": {"memories": int(self.fill(params)["n_banks"]), "xbar_si": 0, "xbar_mi": 0}}

    def architecture(self) -> dict:
        return {k: v for k, v in self.architecture_at({}).items() if k != "sizes"}

    # -- identities ------------------------------------------------------------------------------

    @staticmethod
    def design_of(params: dict) -> Design:
        d = {k: params[k] for k in ("store", "n_banks", "A", "n_search", "n_check", "R", "n_cred", "catch_up")}
        return Design(**d, wpc=2)

    def parts(self, params: dict) -> dict[str, tuple]:
        """``{node: the replay's block-configuration kind}`` at a filled legal point."""
        bc = rs.block_configs(self.design_of(self.fill(params)))
        by = {"capture": "capture", "engine": "search", "check": "check", "controller": "controller",
              "dispatch_c": "dispatch_check", "dispatch": "dispatch_search", "xbar": "xbar"}
        out = {}
        for key, kind in bc.items():
            for prefix, node in by.items():
                if key.startswith(prefix):
                    out[node] = (key, kind)
                    break
        return out

    def identities(self, params: dict) -> dict[str, str]:
        return {node: _h(["part", key]) for node, (key, _kind) in self.parts(params).items()}

    def hls_identities(self, params: dict) -> dict[str, str]:
        return {}

    def node_kernels(self, node: str) -> tuple[str, ...]:
        return ()

    def sim_identity(self, params: dict, workload: str | dict | None = None) -> dict[str, str]:
        build = _h(sorted(self.identities(params).values()))
        name, w = self.workload(workload)
        return {"build": build, "run": _h([build, self.fill(params), name, w])}

    def golden_identity(self, params: dict, workload: dict) -> str:
        return _h(["golden", workload])                # the golden does not depend on the hardware

    def unbuilt_resources(self, params: dict) -> dict:
        r = resources(rs.canon(self.design_of(self.fill(params))))
        return {k: int(round(r[k])) for k in ("lut", "ff", "dsp", "bram", "uram")}

    def calibration(self, params: dict) -> dict[str, float]:
        """``{identity: seconds}``: each part's calibration in the pysim arm, charged once a run (the
        replay's ``calib_cost``)."""
        return {_h(["calib", key]): float(rs.calib_cost(kind)) for _node, (key, kind) in self.parts(params).items()}


__all__ = ["AoaSiteAdaptor", "BLOCKS"]
