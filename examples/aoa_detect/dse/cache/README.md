# The benchmark's cached evaluations

One directory per **model version**: what the blocks' cycle models and the golden's formats were when the
sweeps ran. A sweep writes to `oracle.MODEL_VERSION`'s directory; the pages say which version each table
comes from.

- **v1** (2026-11-28): the capture's end of block analytic (16 cycles), the vector unit's tail analytic
  (20), the golden's Q at 18 bits with W exact.
- **v2** (2026-11-29): the end of block measured at RTL (`plans/aoa_capture_rtl.md`: 41 cycles with
  catch-up, plus the answers and the send slot), the vector unit's tail measured (39,
  `plans/aoa_devices_rtl.md` Part B), the controller's 4 cycles a message confirmed and 2 more for a result
  (Part C), the golden's formats SystolicEngine's (Q at 16 bits, W at 24 with 14
  of headroom: `plans/aoa_search_engine.md`).

Each file is `<model>[.<workload>][.b<blocks>].jsonl` (`wide_` for the 32-antenna space); a line is one
design's evaluation.
