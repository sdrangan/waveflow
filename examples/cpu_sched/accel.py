"""accel.py -- the accelerator cpu_sched dispatches to: relu(a*x + b) behind an AXI-Lite register map.

A host-activated module (``HostActivated``): the host writes ``x``, ``a`` and ``b``, sets ``ap_start``,
sleeps on the interrupt and reads ``y``.  A host-launched kernel behind registers is still a kind of
device in a system (``docs/guide/legacy/index.md``: what is legacy is the sequential testbench, not the
module).  Only its pysim model is used here: the scheduler is the subject, the accelerator a load on the
bus with a fixed compute latency.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from waveflow.hw.clock import Clock
from waveflow.hw.dataschema import IntField
from waveflow.hw.hw_hostactivated import HostActivated
from waveflow.hw.regmap import RegAccess, RegField, VitisRegMap, VitisRegMapMMIFSlave
from waveflow.simulation.simobj import ProcessGen

Int32 = IntField.specialize(bitwidth=32, signed=True)


def relu_affine(x: int, a: int, b: int) -> int:
    """The golden: relu(a*x + b), in plain Python integers."""
    return max(0, a * x + b)


@dataclass
class SimpFun(HostActivated):
    """relu(a*x + b) behind a Vitis register map, ``latency_cycles`` of compute after each launch."""

    clk: Clock = field(default_factory=lambda: Clock(freq=100e6))
    latency_cycles: int = 4

    def __post_init__(self) -> None:
        super().__post_init__()
        # VitisRegMap adds the control block (ap_start / ap_done at 0x00, GIER / IER / ISR at
        # 0x04-0x0c); the application registers land at 0x10, 0x18, 0x20, 0x28.
        self.regmap = VitisRegMap({
            "x": RegField(Int32, RegAccess.RW, description="Input operand"),
            "a": RegField(Int32, RegAccess.RW, description="Multiply coefficient"),
            "b": RegField(Int32, RegAccess.RW, description="Bias term"),
            "y": RegField(Int32, RegAccess.R, description="relu(a*x + b)"),
        })
        self.regmap.set("y", 0)
        self.s_lite = VitisRegMapMMIFSlave(
            name=f"{self.name}_s_lite",
            sim=self.sim,
            bitwidth=32,
            regmap=self.regmap,
            on_start=self.on_start,
        )
        self.add_endpoint(self.s_lite)

    def on_start(self) -> ProcessGen[None]:
        # ap_done is managed by the slave: cleared on ap_start, set when this returns.
        yield self.timeout(self.latency_cycles * self.clk.period)
        x, a, b = (int(self.regmap.get(k).val) for k in ("x", "a", "b"))
        self.regmap.set("y", Int32(relu_affine(x, a, b)))
