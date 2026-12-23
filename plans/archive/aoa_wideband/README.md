# Archived: the wideband AoA detection study (2026-12-19 to 2026-12-21)

The working plan and the pages of a study set aside on 2026-12-21: wideband detection of emitters and their
directions, first as interference nulling from blank frames, then as continuous spectrum monitoring. It needed
more algorithm research before a hardware study could rest on it. Kept for reference; the pages' image links
are broken (the figures were removed with the site section).

What carried over: the time-frequency scene generator with time-domain waveforms (`studies/aoa_wideband/tfscene.py`,
TRACER's model), the floating-point checks (`studies/aoa_wideband/checks/`), and the idea that became
`examples/cov_nomp`: a few directions and powers from a spatial covariance by a non-coherent Newtonized OMP.
