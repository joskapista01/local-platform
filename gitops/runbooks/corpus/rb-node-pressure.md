---
title: Pods are evicted or stay Pending
kind: runbook
scope: shared
updated: 2026-11-30
---
## Evicted
The node ran out of memory or disk, and the kubelet removed pods. The status is Failed with reason Evicted, not OOMKilled:
OOMKilled is about the limit of one container, an eviction is about the node.

## Pending
`Insufficient memory` or `Insufficient cpu` in the events means that no node has room for the requests. Compare the
requests with the size of the node.
