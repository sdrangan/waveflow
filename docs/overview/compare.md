---
title: Waveflow and other tools
parent: Overview
grand_parent: Waveflow
nav_order: 5
summary: "Where Waveflow sits among tools for wireless and DSP hardware design, by level: algorithm models (Sionna, MATLAB behavioral models), generators to RTL (Vitis HLS, HDL Coder, Chisel, SpinalHDL, Amaranth, PyMTL), timed models above RTL (SystemC and TLM, SimEvents, gem5, PyMTL at cycle level, and Waveflow's pysim), cycle-accurate simulation (RTL simulators with cocotb or Waveflow's XSI testbench, Simulink's HDL-ready model) and runtimes (GNU Radio, RFNoC). Waveflow uses Sionna RT channels, relies on Vitis HLS and RTL simulation as ground truth, and contributes at the timed-model level, where it differs in where the timing comes from: calibrated per block against its own RTL and checked against whole designs, with the hardware generated from the same source. Speed is measured only against RTL simulation."
---

# Waveflow and other tools

Tools for hardware design work at different levels, from the algorithm down to the running radio. Most of
them are not alternatives to Waveflow but neighbours: Waveflow uses some, relies on others as ground truth,
and contributes at one level. This page places the common tools by level, and says what Waveflow does
differently at its own. The other tools are described only as they relate to Waveflow; see each one's
documentation for what it does fully.

| level | tools | the timing it gives |
|---|---|---|
| **1. Algorithm models** | Sionna; MATLAB behavioral models | none: floating point or fixed point, untimed |
| **2. Generators to RTL** | Vitis HLS, HDL Coder, Chisel, SpinalHDL, Amaranth, PyMTL | known only once the RTL is simulated |
| **3. Timed models above RTL** | SystemC and TLM, SimEvents, gem5 (processors), PyMTL at cycle level, **Waveflow's pysim** | modelled: the question is where the timing comes from |
| **4. Cycle-accurate simulation** | RTL simulators (xsim, Verilator, Questa) driven by testbenches (cocotb, Waveflow's XSI testbench); Simulink's HDL-ready model | exact, and slow on long traces |
| **5. Runtimes** | GNU Radio, RFNoC | the real hardware |

Waveflow **uses** level 1 (Sionna RT channels in its testbenches), **relies on** levels 2 and 4 (Vitis HLS
builds every kernel, and RTL simulation is the ground truth its models are calibrated and checked against),
and **contributes** at level 3.

## 1. Algorithm models

**[Sionna](https://nvlabs.github.io/sionna/)** (NVIDIA) is where a wireless algorithm is designed and its
performance measured: link-level simulation in Python, differentiable and GPU-accelerated, with ray-traced
channels from Sionna RT. It works in floating point and models no hardware arithmetic and no timing.
**MATLAB** behavioral models play the same role in MathWorks' flow, often in fixed point, and usually serve as
the golden for the hardware model below them.

Waveflow meets Sionna in the channel: its [RF environment](../guide/rf/rfenv/index.md) traces a scene with
Sionna RT and plays it, block by block, into the testbench beside the design's pysim model, as in the
[emitter detector](../examples/aoa_detect/index.md). Waveflow's own golden is a bit-exact model in plain
Python, the hardware's arithmetic rather than floating point.

## 2. Generators to RTL

These turn a higher-level description into RTL:

- **Vitis HLS** (and other HLS compilers) from C++;
- **HDL Coder** from MATLAB and Simulink;
- **Chisel** (Scala), **SpinalHDL** (Scala), **Amaranth** and **PyMTL** (Python), languages that describe the
  RTL itself, with the host language's abstractions.

None of them says how the design behaves over time until the RTL is simulated (level 4). An HLS compiler's C
simulation is fast but untimed, and its C/RTL co-simulation runs at RTL speed.

Waveflow builds every kernel with **Vitis HLS**: a person or an agent writes the kernel's HLS body, and
Waveflow generates the rest (the top, the message structs, the testbench) and drives Vitis HLS and Vivado.
RTL from the other generators is not a supported path for a kernel today. Waveflow's own adaptors are
hand-written RTL with a pysim model beside them, so the mechanism exists, but bringing your own RTL block
would be an extension.

## 3. Timed models above RTL

The level where a whole design can be simulated with its timing, faster than RTL, by modelling the timing
rather than simulating every gate:

- **SystemC with TLM** (IEEE 1666): transaction-level discrete-event models in C++, loosely or approximately
  timed, the standard for architecture exploration and virtual platforms. In C++ they can be faster than
  pysim.
- **SimEvents**: MathWorks' discrete-event simulator, for queues and shared resources.
- **gem5**: an event-driven simulator of processors, with models from fast and roughly timed to detailed and
  cycle-level.
- **PyMTL** at its functional and cycle levels, in Python.
- **Waveflow's pysim**: a discrete-event simulation of the whole design in Python, bit-exact, with timed
  transactions ([How it works](./how_it_works.md)).

What separates them is **where the timing comes from**:

| tool | timing from | tied to the hardware? |
|---|---|---|
| SystemC and TLM, SimEvents | written by the modeller, or estimated | no: a separate model, kept in step by hand |
| gem5 | the processor model's authors | a model of a processor, not of your design |
| **Waveflow's pysim** | **calibrated per block against the block's own RTL**, composed with nothing fitted to the design | **yes**: checked against the RTL of whole designs (on the detector, 5 of 7 designs identical, the delay p99 within 10 cycles), and the HLS around each kernel and its testbench generated from the same description |

That is Waveflow's claim: not a faster discrete-event simulator, but one whose timing is measured from the
hardware and checked against it, and whose hardware comes from the same source. The same idea applies to
software: Waveflow's [processor model](../guide/cpu/index.md), a loosely-timed Cortex-A53 that runs software
beside the hardware in pysim, is calibrated against gem5, which plays for it the role RTL plays for a hardware
block.

## 4. Cycle-accurate simulation

**RTL simulators** (Vivado's xsim, Verilator, Questa and others) run the hardware itself, every clock cycle:
exact, and slow on long traces. **cocotb** writes their testbenches in Python; Waveflow's RTL step does the
same job with xsim, driven through its XSI interface by C++ testbench parts generated with the design
([Simulating at RTL](../guide/systems/rtl.md)). Verilator, which compiles the RTL, is much faster than an
event-driven simulator, but it still steps every cycle.

**Simulink's HDL-ready model** also belongs here. In the HDL Coder flow a team keeps the behavioral golden
(level 1) and an HDL-ready model built from streaming, sample-by-sample blocks (Wireless HDL Toolbox provides
them for standard waveforms) with valid and ready signals. Its time step is a clock cycle, so it is a
cycle-accurate simulation of the whole design, and the HDL generated from it matches it bit for bit and cycle
for cycle, apart from the pipelining HDL Coder adds and reports. A Simulink HDL team therefore does simulate
the whole design with exact timing; it is a mature, supported, commercial flow with a large library. The
differences from Waveflow:

- **The level of design.** The HDL-ready model is the microarchitecture, designed by hand cycle by cycle. In
  Waveflow a kernel is an HLS body and the design's timing is calibrated: approximate but checked, and changed
  by a parameter of the blocks rather than by reworking a cycle-level model.
- **Speed on long traces, expected but not measured.** A cycle-accurate model does work on every clock cycle;
  pysim only on events (a search of 2,000 cycles is a few events). We expect pysim to be much faster, and
  Simulink's model to be faster than RTL simulation, but we have not compared them.

Against RTL simulation, the speed is measured: on the detector, about 12 s of pysim against about 0.7 hours
of xsim per design for 2,000 blocks (Vitis HLS, Vivado and xsim 2025.1;
[Results and status](./status.md)).

## 5. Runtimes

**GNU Radio** runs software radios, from blocks, on CPUs; **RFNoC** puts FPGA blocks into that graph on Ettus
USRPs, verified in RTL simulation. They are for running a radio, not for evaluating a hardware design before it
is built, and neither has a timed model of the hardware. Waveflow's own path to a board (a bitstream for an
RFSoC) is not finished: IP packaging and a validated block design are built.

## Where Waveflow is weaker

- **Early research software.** One team, a small block library, results so far on one design and marked
  preliminary.
- **One vendor, one version.** AMD FPGAs and RFSoCs, Vitis HLS and Vivado 2025.1.
- **Built around HLS.** A kernel is an HLS body; RTL from other generators or written by hand is not a
  supported path for a kernel.
- **No board flow yet.**
- **Speed is measured only against RTL simulation**, not against SystemC or Simulink.

## When to use which

- **Designing the algorithm** and measuring its rate, BLER or error: Sionna, or MATLAB.
- **Getting a standard waveform onto an FPGA** with supported IP: MATLAB and Simulink with HDL Coder, or the
  vendor's IP.
- **Choosing an architecture** whose timing depends on the data (shared units, queues, bursts), and exploring
  it over many designs on realistic traces with timing you can check against the hardware, by hand or with an
  agent: **Waveflow**.
- **Modelling a whole system-on-chip** with processors and software in C++: SystemC and TLM, gem5.
- **Designing at the register level**: Chisel, SpinalHDL, Amaranth, PyMTL or an HDL, with cocotb to test it.
- **Running a radio**: GNU Radio, RFNoC.
