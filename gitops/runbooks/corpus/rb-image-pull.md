---
title: ImagePullBackOff and ErrImagePull
kind: runbook
scope: shared
updated: 2026-12-02
---
## Causes
The tag does not exist yet, the name is wrong, or the registry needs a login. CI publishes a new tag only after the merge,
so a pod can wait a few minutes for its image. That ends by itself.

## Checks
The events of the pod show the exact answer of the registry: `not found` is a missing tag, `unauthorized` or `denied` is
a private package.
