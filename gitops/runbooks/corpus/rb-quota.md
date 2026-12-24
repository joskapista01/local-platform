---
title: Pods are not created because of the quota
kind: runbook
scope: shared
updated: 2026-12-05
---
## Symptoms
The deployment has fewer pods than replicas and no pod is Pending. The ReplicaSet has events with `exceeded quota`.

## Limits of the namespace shop
10 pods, 1 CPU and 1Gi memory in requests, 2Gi memory in limits. A rolling update needs room for one extra pod.

## Fix
Lower the requests, or change the quota in the platform repository. The ops agent cannot change a quota, so it escalates.
