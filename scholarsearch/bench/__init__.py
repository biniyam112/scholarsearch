"""Benchmark harness (T16) shared by the scalability (T22) and availability (T23) experiments.

- ``queries``   : the fixed, seeded query mix (keyword / filtered / aggregation)
- ``loadgen``   : N concurrent clients + optional indexing trickle, per-request log
- ``health``    : 1 s ``_cluster/health`` poller (timeline CSV)
- ``stats``     : percentiles and summaries
- ``docker_ctl``: start/stop/kill cluster nodes and shrink the voting configuration
- ``envinfo``   : the environment block recorded with every result

Results layout (DESIGN.md §8): per-request and per-poll logs go to
``results/raw/<run>/`` (gitignored); summaries go to ``results/<experiment>/``.
"""
