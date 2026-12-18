---
title: The interfaces
parent: A channel estimator for 5G NR uplink
nav_order: 5
summary: "The estimator's six boundary ports and the link between its stages, each with its message: SlotCmd(tx_id, user) then 14 symbols on s_in, the pilot signs on s_sign, TableHdr(user) then 1,690 words of taps on s_table; Resp then 3,276 words of the estimate on m_out, a Status a slot on m_status, the data symbols on m_d. Command-response with the command travelling with the data, and BAD_TABLE (another user's table) fatal."
---

# The interfaces

## Messages

Every message is a `DataSchema` in
[`chest.py`](https://github.com/sdrangan/waveflow/blob/main/examples/chest_kr/chest.py); the samples
travel as words of packed complex fixed point, written and read by the generated array utilities. A word
carries one subcarrier for the 4 antennas.

| port | of | carries | word |
|---|---|---|---|
| `s_in` | `rx` | per slot: `SlotCmd(tx_id: u16, user: u8)`, then the 14 symbols, a burst of 3,276 words each, as the FFTs deliver them | 128 bits: 4 x complex `<16,3>` |
| `s_sign` | `rx` | per slot: the 1,638 pilots' signs (`+-1 +-j`), 117 words | 56 bits: 14 x complex `<2,2>` |
| `s_table` | `fir` | per slot: `TableHdr(user: u8)`, then the 130 rows of 65 taps, 1,690 words | 180 bits: 5 x complex `<18,1>` |
| `m_d` | `rx` | the 13 data symbols, a burst of 3,276 words each, to the equalizer | 128 bits |
| `m_out` | `fir` | per slot: `Resp(tx_id, user)`, then the estimate, 3,276 words | 128 bits: 4 x complex `<16,3>` |
| `m_status` | `fir` | per slot: `Status(tx_id, status)` | 32 bits |

Inside, between the stages:

| link | carries | word | depth |
|---|---|---|---|
| `tag` (`rx` -> `fir`) | `Tag(tx_id, user)`, one a slot, before its pilots | 64 bits | 4 |
| `p` (`rx` -> `fir`) | LS on the 1,638 pilots, a pilot a word | 144 bits: 4 x complex `<18,5>` | 4 |

The words carry exactly the golden's formats ([Golden](golden.md)); `pack` and `unpack` in `chest.py`
call the array utilities, never pack by hand.

## The protocol

Command-response, one firing a slot in each stage, the command travelling with the data
([command-response](../../guide/systems/command_response.md)):

1. The host (or the receiver's control) sends `SlotCmd` on `s_in`, then the FFTs' 14 symbols; the slot's
   signs on `s_sign`; the slot's user's table on `s_table`.
2. `rx` reads the command and the signs, sends `Tag` to `fir`, then cuts each symbol through as it comes:
   the DMRS symbol's pilots, LS'd, on `p`; the other 13 on `m_d`.
3. `fir`, the last stage, answers: `Resp` echoing the command's `tx_id` and `user`, the estimate, then
   `Status(tx_id, OK)`.

A table arrives with every slot in this workload; a receiver would load one only when the user's profile
or SNR changes, and `TableHdr(user)` lets `fir` check it is the right one.

## Errors

| error | detected by | reported | then |
|---|---|---|---|
| `BAD_TABLE`: the slot's table is another user's (`TableHdr.user != Tag.user`) | `fir` | `Resp`, no estimate, `Status(tx_id, BAD_TABLE)` | fatal: `fir` stops taking input until a reset |

`BAD_TABLE` is fatal because the estimate would be wrong without any sign in the data: the host must
know before the equalizer uses it. The `bad_table` scenario checks it in pysim and at RTL.
