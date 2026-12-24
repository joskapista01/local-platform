---
title: Argo CD kept retrying a refused commit
kind: incident
scope: shared
updated: 2026-12-24
source: https://github.com/joskapista01/local-platform
---
## Symptoms
A fix was merged but not deployed. The application still reported the error of the commit before it.

## Cause
The earlier commit had a RoleBinding, which the project does not permit. Argo CD kept retrying that revision.

## Fix
`retry.refresh: true` in the sync policy.
