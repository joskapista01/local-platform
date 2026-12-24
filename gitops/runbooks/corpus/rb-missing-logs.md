---
title: Log lines of a crashed container are missing
kind: runbook
scope: shared
updated: 2026-12-24
---
## Why
`kubectl logs --previous` shows only the last terminated container, and nothing if the runtime has already removed it.
The kubelet deletes the files of dead containers within seconds.

## Where they are
Loki keeps every line for 7 days. Search by namespace and time instead of by pod name, because each rollout has new names.
