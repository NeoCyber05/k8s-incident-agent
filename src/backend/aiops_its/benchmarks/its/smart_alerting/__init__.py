"""Task 12: reproducible detector-comparison benchmark for ITS smart alerting.

Lives alongside (not inside) the existing FC-ADL/GALA benchmark package
(``aiops_its.benchmarks.its``) as its own subpackage; the existing
``catalog``/``generator``/``offline``/``live``/``metrics``/``report`` modules
there are untouched.

Evidence levels (do not conflate, per the design doc's own framing):

- ``replay`` (this package's default mode): synthetic data, Task 3/4/5's real
  pure algorithm functions driven tick-by-tick in-process. This is
  *algorithm replay evidence* -- it proves the statistics behave as
  documented on a controlled synthetic stream. It is not a production-gain
  claim and must never be reported as one.
- ``live`` (this package's ``--mode live``): a running local stack (worker,
  Prometheus, Alertmanager, Postgres, simulator) exercised through
  fault-injection -- *pipeline evidence* that the wiring (decision metrics,
  Alertmanager firing/resolving, AlertService incidents, recovery
  verification) works end to end. Still simulated telemetry underneath.
- Real device history / weekly shadow soak with comparable peer hardware is
  *operational evidence* and is explicitly out of scope for this package;
  nothing here promotes or claims that level.
"""

from __future__ import annotations
