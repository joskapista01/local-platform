---
title: Roll back shop-api
kind: runbook
scope: shop
updated: 2026-12-10
---
## Steps
Revert the merge on `main` of the app repository. Argo CD deploys the revert within about a minute. Do not use
`kubectl rollout undo`: Argo CD puts the state from Git back at once.

## While the new version fails
The rolling update keeps the old pod until the new one is ready, so a failed rollout is not an outage as long as the old
pod is Running. Check that before you hurry.
