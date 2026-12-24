---
title: Triage of ContainerCrashLooping
kind: runbook
scope: shared
updated: 2026-12-19
---
## What the alert says
A container restarted at least twice and is not ready. The alert does not say why. The same alert covers memory, bad
configuration, failing probes and bugs.

## Find the reason first
| Last state | Meaning | Next |
|---|---|---|
| OOMKilled, 137 | Over the memory limit | Compare the limit with real usage |
| Error, 1 | The process failed | Read the log of the previous container |
| Error, 137 or 143, log looks healthy | Killed from outside | Events: liveness probe |
| Completed, 0 | The process ended by itself | Command or arguments |

## Do not guess from the last incident
The last crash loop is a hint, not a proof. Check that the last state and the log match before you reuse its fix.
