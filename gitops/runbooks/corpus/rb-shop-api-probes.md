---
title: shop-api health checks and ports
kind: runbook
scope: shop
updated: 2026-12-15
---
## What is configured
shop-api listens on port 8080 and answers every path with 200. It has a readiness probe on `/` and no liveness probe, on
purpose: warming a big cache can take longer than a liveness probe allows.

## Restarts without an error
If the container restarts although the log reaches `listening on :8080`, look at the events. `Liveness probe failed`
followed by `Container shop-api failed liveness probe, will be restarted` means that the kubelet kills a healthy process.
The last state shows exit code 137 or 143 but the reason is Error, not OOMKilled. Memory is not the problem.

## Fix
Correct the port or remove the liveness probe. Probes are outside of what the ops agent may change, so it escalates.
