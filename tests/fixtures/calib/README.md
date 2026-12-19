# Calibration fixtures

Records kept as data for tests, from examples that are archived.

- `zynq7020_vecmult/`: the 16 committed records of the vector multiply (`archive/examples/vecmult/`),
  xc7z020 at 100 MHz. The one single-task design whose integration term is negative (`lut: -2` at
  every point); `tests/calib/test_cross_axis.py::TestIntegrationRecords` reads it. Its `module.json`
  files still name the old `examples.vecmult` module paths; nothing imports them.
