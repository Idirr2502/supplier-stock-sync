# Golden files

Raw output of the original legacy scripts, run locally on the synthetic catalogues in
`../fixtures/parity/`. The legacy code is not part of this repository; only its output
on invented data is kept here, as the reference for `tests/test_engine_parity.py`.

- `supplier_*/`: the combine step run with only that supplier's file present
  (`eanStock.csv` = EAN and stock as the legacy wrote them, `skippedWhenMerging.txt` = its skip log).
- `e2e/`: all suppliers plus `product_index.csv`: combine, EAN → product ID mapping, and the
  outcome of the stock-update step, which crashes on the first non-integer stock value.

After changing fixtures (`uv run python tools/build_parity_fixtures.py`) the
golden files must be regenerated with the local legacy oracle.
