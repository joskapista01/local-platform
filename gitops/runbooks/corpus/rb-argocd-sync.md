---
title: Argo CD does not deploy a commit
kind: runbook
scope: shared
updated: 2026-12-22
---
## Symptoms
The application is OutOfSync or shows an old revision after a merge.

## Checks
Read the message of the last operation. `not permitted in project` means that the commit has a kind which the project does
not allow, for example a RoleBinding. Argo CD retries a refused commit. `retry.refresh: true` makes it look for newer
commits meanwhile, otherwise a fix that was merged later waits.
