---
title: shop-api answers slowly
kind: runbook
scope: shop
updated: 2026-11-28
---
## Symptoms
Requests take longer than a second, but the pod is Running and has no restarts.

## Checks
Compare CPU usage with the request of 20m. There is no CPU limit, so throttling is not possible, but a busy node leaves
little beyond the request. Raise the CPU request if the node is full.
