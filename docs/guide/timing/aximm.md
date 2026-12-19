---
title: AXI4 Memory-Mapped Timing Analysis
parent: Timing Analysis Tools
nav_order: 6
has_children: false
summary: "Pulling AXI4 memory-mapped activity out of an RTL trace: the accepted read and write bursts of an m_axi bundle come out as data, with the address phase, the data phase and every beat classed as transfer, idle or stall. From a traced run, BoundTrace.aximm_bursts(bundle) does it by exact net; by hand, VcdParser.add_aximm_signals loads one prefix. Worked on the memcpy example's two bundles, gmem0 (reads) and gmem1 (writes)."
---

# AXI4 Memory-Mapped Analysis

Waveflow reads AXI4 memory-mapped activity out of a VCD: the accepted read and write bursts of an
`m_axi` bundle, each with its address, its data, and what the data channel did on every cycle the burst
was active.

This page uses the [memcpy example](../../examples/memcpy/index.md) as the reference design. Its
`MemRStream` reads the source region over bundle `gmem0` and its `MemWStream` writes the destination
region over bundle `gmem1`, so one bundle carries only read bursts and the other only write bursts
([memcpy timing](../../examples/memcpy/timing.md) shows the two busy at once).

## From a traced run

A free-running kernel is traced by the four [trace steps](./trace_steps.md):

```bash
python examples/mem_copy/mem_copy_build.py --through extract_bursts
```

The run leaves a VCD and a manifest naming every net. `load_trace` binds the two, and
`aximm_bursts` takes a bundle by name, so no signal name is typed by hand:

```python
from waveflow.utils.trace import load_trace

bt = load_trace("results/mem_copy_trace.json", "xsi/mem_copy_trace.vcd")
_, read_bursts, clk_period = bt.aximm_bursts("gmem0")    # the reader's bundle
write_bursts, _, _ = bt.aximm_bursts("gmem1")            # the writer's bundle
```

## By hand, from a VCD

For a VCD without a manifest (a cosim dump from [Extracting VCD Files](./vcd.md), say), load one
bundle's signals from their common prefix. Find the prefix in the printout of the VCD signals
([parsing the VCD outputs](./parsing.md)); for a bundle `gmem0` the nets end in `m_axi_gmem0_ARADDR`,
`m_axi_gmem0_RDATA`, and so on:

```python
vp = VcdParser(vcd)
clk_name = vp.add_clock_signal()

aximm_sigs, aximm_bw = vp.add_aximm_signals(
    prefix=f"{top_name}.m_axi_gmem0_",    # top_name: the kernel's instance in the dump
    dir='both',
    lite_only=False,
    short_name_prefix='gmem0',
)
write_bursts, read_bursts, clk_period = vp.extract_aximm_bursts(
    clk_name=clk_name,
    aximm_sigs=aximm_sigs,
)
```

This loads the AXI4 read and write address, data and handshake signals. For AXI4-Full it also loads
the burst-length and last-beat signals (`ARLEN`, `AWLEN`, `RLAST`, `WLAST`) when they are present.
`short_name_prefix` keeps the labels short on a timing diagram.

## Plotting the Timing Diagram

Once the AXI-MM signals are loaded, you can plot the timing diagram using the same flow as for other VCD signals:

```python
# Get the timing signals
sig_list = vp.get_td_signals()

# Create the timing diagram
td = TimingDiagram()
td.add_signals(sig_list)
trange = None
ax = td.plot_signals(
    add_clk_grid=True,
    trange=trange,
    text_scale_factor=1e4,
    text_mode='never',
)
_ = ax.set_xlabel('Time [ns]')
```

For AXI-MM analysis it is often useful to zoom into a smaller range after burst extraction so you can inspect:

- `ARVALID` and `ARREADY` for accepted read-address requests
- `RVALID` and `RREADY` for returned read data
- `AWVALID` and `AWREADY` for accepted write-address requests
- `WVALID` and `WREADY` for write-data beats

## The bursts

Each burst is a dict: `addr`, `data` (the accepted beats), `tstart`, `data_tstart`, `data_tend`,
`beat_type`, `queue_wait_cycles`, and `arlen` / `awlen` when the bundle carries them:

```python
for i, b in enumerate(read_bursts):
    print(f"read {i}: addr=0x{int(b['addr']):x} tstart={b['tstart']} "
          f"data_tstart={b['data_tstart']} data_tend={b['data_tend']} beats={len(b['data'])}")
```

In memcpy a job's read bursts on `gmem0` cover the source region and its write bursts on `gmem1` the
destination region; the [firing table](./trace_steps.md) counts them per firing (`nwords`, `num_trans`).

## Meaning of Burst Timing Fields

Each extracted burst includes several timing fields. These fields distinguish the address phase from the data phase.

### `tstart`

`tstart` is the time of the accepted address handshake for the burst.

- For reads, this is the cycle where `ARVALID && ARREADY` is true.
- For writes, this is the cycle where `AWVALID && AWREADY` is true.

This means `tstart` marks when the request was accepted, not when the first data beat for that burst appeared.

With AXI4 it is legal for multiple read addresses to be accepted in consecutive cycles. In that case, several bursts can have back-to-back `tstart` values even though their returned data beats do not overlap.

### `data_tstart`

`data_tstart` is the time of the first cycle represented in `beat_type` for this burst.

- For reads, this is the first cycle when this burst becomes the active burst on the `R` channel.
- For writes, this is the first cycle when this burst becomes the active burst on the `W` channel.

If the burst starts immediately, then `data_tstart == tstart`. If the burst waits behind earlier requests, then `data_tstart > tstart`.

### `data_tend`

`data_tend` is the time of the final cycle represented in `beat_type` for this burst.

This is the final active cycle tracked for the burst on the data channel, including transfer, idle, or stall cycles while that burst is active.

If all beats transfer without stalls, then the total active duration is approximately:

$$
\text{data\_tend} - \text{data\_tstart} = (N - 1) \cdot T_{clk}
$$

where $N$ is the length of `beat_type` and $T_{clk}$ is the extracted clock period.

### `beat_type`

`beat_type` is a per-cycle list describing what happened on the data channel while this burst was active.

The values are `AximmBeatType` (`waveflow.utils.vcd`):

- `0 = transfer`
- `1 = idle`
- `2 = stall`

For read bursts:

- `transfer` means `RVALID && RREADY`
- `idle` means `RVALID == 0`
- `stall` means `RREADY == 0`

For write bursts:

- `transfer` means `WVALID && WREADY`
- `idle` means `WVALID == 0`
- `stall` means `WREADY == 0`

The important point is that `beat_type` only refers to the cycles when this burst is the active burst on the data channel. It does not mean that other outstanding requests do not exist.

## True channel occupancy: count transfer beats

A common mistake is to treat the data-phase *span* (`data_tend − data_tstart`) as the channel's busy
time. It is not — that span includes `idle` and `stall` beats. The **true occupancy** of the data
channel is the number of **`transfer`** beats, and at `II=1` that is exactly one beat per word:

```python
from waveflow.utils.vcd import AximmBeatType

def transfer_beats(burst) -> int:
    """Words actually moved on the data channel (excludes idle / stall cycles)."""
    return sum(1 for bt in burst["beat_type"] if bt == AximmBeatType.TRANSFER)

write_words = sum(transfer_beats(b) for b in write_bursts)   # == the bytes/word written
```

Why the distinction matters for a timing model: an **`idle`** beat (`VALID == 0`) is the *master not
driving the channel* — i.e. an **upstream stall** (the producer hasn't supplied the next word yet,
e.g. compute hasn't finished the row), **not** time the channel itself is busy. So summing only
`transfer` beats cleanly separates two things that the wall-clock span conflates:

- the **deterministic channel occupancy** (`transfer` beats `== nwords`), a property of the bus, and
- the **pipeline stall** (the `idle` beats), a property of the *compute*, which a load-compute-store
  timing model should let *emerge* from the compute stage rather than fold into the transfer time.

In the SimPy model these three bus properties — **contention, occupancy timing, and duplex** — live on
the **interconnect/slave** (the contended memory port), not on the accelerator: each `MMIFSlave` owns
independent `read_channel` / `write_channel` resources and a per-direction `bus_timing` occupancy model,
reached by a `Region` slice *through the interconnect* (which decodes the address to the serving slave).
A read and a write on one AXI bundle never contend (full-duplex is the default); a single-port BRAM or a
DDR model that shares R/W bandwidth *declares* itself `half_duplex=True` to re-couple the channels.

This is precisely the kind of measurement that underpins a compute calibration: bus occupancy is read
off the `transfer` beat count (deterministic), and the remaining per-firing stall is attributed to
compute. See [Timing model fitting](../calib/) for turning such measurements into a model.

## Queueing and Outstanding Reads

When analyzing AXI4 read traffic, it is common to see:

- several bursts with consecutive `tstart` values
- later `data_tstart` values for the second or third burst

This means the design issued multiple read requests quickly on the address channel and the bursts then completed later on the data channel in FIFO order.

The `queue_wait_cycles` field is useful here. It measures how many clock cycles elapsed between address acceptance and the start of the burst's active data phase.

For example:

- `tstart = 425 ns`
- `data_tstart = 585 ns`
- `clk_period_ns = 10 ns`

implies:

$$
\text{queue\_wait\_cycles} = \frac{585 - 425}{10} = 16
$$

so that burst waited 16 clock cycles after the address handshake before its data phase began.

## Reading the burst data

`data` holds the bus words of the accepted beats. memcpy copies opaque 64-bit words, so its words are
the data. When the words pack an element type, deserialize them through the type, never by hand: for
64-bit words holding two `Int32` samples each,

```python
values = read_array(read_bursts[0]['data'], elem_type=Int32, word_bw=64, shape=(2 * len(read_bursts[0]['data']),))
```

`read_array` is the Python side of the generated array utilities (`waveflow.hw.arrayutils`).
