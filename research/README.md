# Interface research

`ti_interface/` holds the notes on the analyzer's USB interface that this project started from, with test vectors that the
test suite uses. They describe TI's Windows software. Several items they list as unknown have since been measured, and
their advice to poll the FIFO in a busy loop is not needed: see [docs/analyzer.md](../docs/analyzer.md).
