---
title: The correlator's interfaces
parent: An FFT correlator from library FFTs
nav_order: 5
---

# Interfaces

## Messages

| schema | on | width (bits) | fields |
|---|---|---|---|
| `CorrCmd` | `s_in` | 256 | `tx_id`, `n`: the frame pairs that follow, 1 to 65535 |
| `Tag` | `tag` (internal) | 64 | `tx_id`, `n`, `frame` (0 to `n-1`), `err`: OK, or why this is the command's last frame |
| `Resp` | `m_out` | 216 | `tx_id`, `n`: the frames announced (0 for `BAD_N`) |
| `Status` | `m_status` | 32 | `tx_id`, `status`: `OK`, `BAD_N` or `TLAST_EARLY` |

Each is a `DataList` and moves through its schema (`hdr(m, bw)` serializes one to a word). The samples
move through the generated array routines: `pack` and `unpack` are `write_array` / `read_array` at an
`EdgeType`'s element and width, never a word assembled by hand.

## The protocol

[Command-response](../../guide/systems/command_response.md), with the command and its data in-band:

- **in**, on `s_in`: a `CorrCmd`, then one burst of `n * 256` words, each four samples of `x` and the four
  of `y` at the same index;
- **out**, on `m_out`: a `Resp(tx_id, n)`, then one burst of `n * 256` words of `z`, TLAST on the last;
- **status**, on `m_status`: one `Status` a command, after its last word of `z`.

## The command beside the datapath

The FFTs frame by count and carry nothing through them, so the command cannot ride along with the data.
`rx` sends `tx` **one tag a frame** on its own link: `Tag(tx_id, n, frame, err)`. It writes the tag
**after** the frame's last word, not before the first: a burst that ends early is found only mid-frame,
and the tag has to be able to say so. The tag still reaches `tx` long before that frame's `z`, which
comes out two FFT latencies later. The tag link forms no cycle, so a full one only slows `rx`; it cannot
deadlock. Its depth is sized on [RTL](rtl.md#the-tag-links-depth).

## Errors

Errors are fatal, as in [command-response](../../guide/systems/command_response.md): the stages answer
what they have, report, and stop taking input.

- **`n = 0` (`BAD_N`).** A command with no frames has no data burst to send. `rx` sends a tag with the
  error, and `tx` answers `Resp(tx_id, 0)` alone, then the status. Both stop.
- **A burst that ends early (`TLAST_EARLY`).** The FFTs need whole frames, so `rx` fills the rest of the
  frame with zeros and tags it with the error. `tx` answers the frames received, the padded one last,
  closes `m_out` on it, and writes the status. Both stop, and `rx` takes nothing more from `s_in`.

The `bad_n` and `early` scenarios each put one of these between two good commands
([Workload](workload.md)); the command after the error must never be answered.
