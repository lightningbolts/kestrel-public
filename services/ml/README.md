# services/ml

The model work in spec section 9 is deferred until after the pilot. Do not start it without a task.

What runs here now:

- `kestrel_ml.dashboards` (K-11): refreshes the public dashboard tables and district maps in `ml`
  every hour, as `kestrel_ml`, the only writer of `ml`. See
  `docs/decisions/0016-k11-public-dashboards.md`.
