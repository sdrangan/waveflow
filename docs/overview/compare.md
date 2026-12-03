---
title: Waveflow and other tools
parent: Overview
grand_parent: Waveflow
nav_order: 5
summary: "Where Waveflow sits among tools for wireless and DSP hardware design, and when to use which: Sionna (link-level and ray-traced simulation; Waveflow uses Sionna RT for channels), MATLAB and Simulink with HDL Coder and Wireless HDL Toolbox (the mature commercial path: a cycle-accurate HDL-ready model of the whole design, designed cycle by cycle, with HDL generated from it), Vitis HLS and other HLS compilers (Waveflow uses Vitis HLS underneath), SystemC and TLM (the closest relative: discrete-event models with timing), Chisel, PyMTL, Amaranth and cocotb (hardware languages and RTL testbenches in Scala or Python), gem5 (processor simulation; Waveflow's processor model is calibrated on it), GNU Radio and RFNoC (running radios). What Waveflow adds is a whole-design simulation calibrated against RTL and checked against it; what it lacks is maturity, a board flow and vendors other than AMD."
---

# Waveflow and other tools

Waveflow does one thing most tools do not: it simulates a whole hardware design fast, bit-exact, with timing
**calibrated against each block's RTL and checked against the whole design's**, so that designs whose timing
depends on the data can be compared on long traces ([How it works](./how_it_works.md)). For most other steps
it relies on, or sits beside, tools you may already use. This page is our honest view of where it fits. The
other tools are described briefly and only as they relate to Waveflow; see each one's own documentation for
what it does fully.

## At a glance

| tool | what it is for | relation to Waveflow |
|---|---|---|
| **[Sionna](https://nvlabs.github.io/sionna/)** (NVIDIA) | link-level simulation of wireless systems in Python, differentiable and GPU-accelerated; ray-traced channels with Sionna RT | **complement**: algorithm and channel side. Waveflow uses Sionna RT for its channels |
| **MATLAB and Simulink**, with HDL Coder and Wireless HDL Toolbox | a behavioral golden, a cycle-accurate HDL-ready model of the whole design, HDL generated from it; HDL-ready wireless blocks | **alternative**, commercial and mature: timing exact by construction, from a design made cycle by cycle; Waveflow designs kernels in HLS and calibrates the timing, and expects to simulate long traces faster (not yet measured) |
| **Vitis HLS** (and other HLS compilers) | C++ to RTL for one kernel | **used underneath**: Waveflow generates the HLS top around each kernel and drives Vitis HLS and Vivado |
| **SystemC and TLM** | discrete-event C++ models of hardware with timing, for architecture and virtual platforms | **closest relative**: the same idea, with timing calibrated and checked against RTL, in Python |
| **Chisel, PyMTL, Amaranth, SpinalHDL** | describing RTL in a host language (Scala or Python) | **different level**: they write RTL; Waveflow works above RTL, through HLS |
| **cocotb** | Python testbenches for RTL simulators | **different job**: testing RTL; Waveflow's RTL tests are generated with the design |
| **gem5** | cycle-level simulation of processors | **used for calibration**: Waveflow's processor model is calibrated on gem5 |
| **GNU Radio, RFNoC** | running a software radio; RFNoC runs FPGA blocks on Ettus USRPs | **downstream**: they run radios; Waveflow designs and evaluates the hardware |

## Sionna

Sionna is where a wireless algorithm is designed and its performance measured: link-level simulation in
Python, differentiable, on GPUs, with ray-traced channels from Sionna RT. It answers *does the algorithm
work?* in floating point. It does not model what the algorithm costs in hardware.

Waveflow starts where Sionna stops: the same algorithm as fixed-point hardware, its resources and its timing.
The two meet in the channel: Waveflow's [RF environment](../guide/rf/rfenv/index.md) traces scenes with Sionna
RT and plays them through the hardware simulation, as in the [emitter detector](../examples/aoa_detect/index.md).

## MATLAB and Simulink with HDL Coder

The established commercial path for wireless hardware. A team usually keeps two models:

- a **behavioral model**, often frame-based, in floating point and then fixed point: the golden. It computes
  the right numbers but not when they arrive;
- an **HDL-ready model**, built from streaming, sample-by-sample blocks (Wireless HDL Toolbox provides them
  for standard waveforms) with valid and ready signals. Its time step is a clock cycle, so it is a
  cycle-accurate simulation of the whole design, and the HDL that HDL Coder generates from it matches it bit
  for bit and cycle for cycle, apart from the pipelining HDL Coder adds and reports.

So a Simulink HDL team does simulate the whole design with its timing, and that timing is exact, not
estimated. The usual shortcut of [Why Waveflow](./motivation.md) is not where they are stuck. If your team
already works there, it is a mature, supported flow with a large library.

The differences from Waveflow:

- **The level of design.** The HDL-ready model is the microarchitecture, designed by hand cycle by cycle:
  every register and every valid signal. In Waveflow a kernel is an HLS body, and the whole design's timing
  comes from phases calibrated per block against its RTL: approximate, but checked against the RTL of whole
  designs (on the detector, 5 of 7 designs identical, the delay p99 within 10 cycles). Simulink's timing is
  exact by construction; Waveflow's is cheaper to change, a parameter of the blocks rather than a cycle-level
  model to rework.
- **Speed on long traces, which we expect but have not measured.** A cycle-accurate model does work on every
  clock cycle. pysim does work only on events: a search of 2,000 cycles is a few events, not 2,000 steps. We
  expect pysim to be much faster on long traces, and Simulink's cycle-accurate model to be faster than RTL
  simulation, but we have not compared them.
- **Open and in Python**, next to Sionna and the rest of the Python ecosystem, where Simulink is commercial.

For queues and shared resources Simulink also has SimEvents, a discrete-event simulator. Like SystemC (below),
its timing is what the modeller writes into it, not tied to the generated hardware.

Waveflow is far younger, and its library far smaller.

## Vitis HLS and other HLS compilers

An HLS compiler turns C++ into RTL for one kernel. Its C simulation is fast but untimed; its C/RTL
co-simulation is timed but runs at RTL speed. It says little about a design of many kernels sharing units
and memory.

Waveflow uses Vitis HLS: an agent or a person writes each kernel's HLS body, and Waveflow generates the rest
(the top, the message structs, the testbench), synthesizes it, simulates the RTL, and calibrates pysim from
it. Today only AMD's Vitis HLS and Vivado 2025.1 are supported.

## SystemC and TLM

SystemC (IEEE 1666) with transaction-level modelling is the standard way to model hardware above RTL in a
discrete-event simulation, for architecture exploration and virtual platforms. It is Waveflow's closest
relative: pysim is a discrete-event simulation with timed transactions too.

What Waveflow adds is the link to the hardware. In a transaction-level model, timing is usually written by
hand or estimated. In Waveflow each block's timing is fitted against its own RTL automatically, the design's
timing is composed from the blocks', and the whole design is checked against its RTL word for word. The same
Python description also generates the HLS around each kernel. Waveflow is in Python rather than C++, and far
less mature than the SystemC ecosystem.

## Chisel, PyMTL, Amaranth and cocotb

Chisel (Scala), PyMTL and Amaranth (Python) and similar languages describe RTL in a general-purpose language,
with its abstractions; PyMTL also models hardware at the functional and cycle levels. cocotb writes RTL
testbenches in Python. These are the tools for designing and testing at the register level.

Waveflow works a level higher: kernels in HLS, composed by streams, memories and buses, with a calibrated
simulation of the whole. A team that designs RTL directly would use one of these instead.

## gem5

gem5 simulates processors cycle by cycle. Waveflow does not compete with it: it uses gem5 to calibrate its
[processor model](../guide/cpu/index.md), a loosely-timed Cortex-A53 that runs software beside the hardware
in pysim.

## GNU Radio and RFNoC

GNU Radio runs software radios from blocks; RFNoC puts FPGA blocks into that graph on Ettus USRPs. They are
for running a radio. Waveflow is for designing and evaluating the hardware of one before it exists; its board
flow (a bitstream for an RFSoC) is not finished.

## Where Waveflow is weaker

- **Early research software.** One team, a small block library, results so far on one design and marked
  preliminary ([Results and status](./status.md)).
- **One vendor, one version.** AMD FPGAs and RFSoCs, Vitis HLS and Vivado 2025.1.
- **No board flow yet.** IP packaging and a validated block design are built; the bitstream is not.
- **Built around HLS.** A kernel is an HLS body; Waveflow's flow is not built for kernels written by hand in
  RTL.

## When to use which

- **Designing the algorithm** and measuring its rate, BLER or error: Sionna, or MATLAB.
- **Getting a standard waveform onto an FPGA** with supported IP: MATLAB and Simulink with HDL Coder, or the
  vendor's IP.
- **Choosing an architecture** whose timing depends on the data (shared units, queues, bursts), and exploring
  it over many designs on realistic traces, by hand or with an agent: **Waveflow**.
- **Modelling a whole system-on-chip** with processors and software in C++: SystemC and TLM, gem5.
- **Writing RTL by hand**: Chisel, PyMTL, Amaranth or an HDL, with cocotb to test it.
