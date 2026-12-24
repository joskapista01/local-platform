---
title: shop-api memory limits and cache size
kind: runbook
scope: shop
updated: 2026-12-20
---
## Symptoms
The container is OOMKilled with exit code 137, often a few seconds after the start. The log stops at a line such as
`cache 40/96 MB` and never reaches `listening on :8080`.

## How much memory it needs
shop-api loads its whole product cache before it answers. It needs `CACHE_MB` plus about 15 MiB. With the standard
`CACHE_MB` of 96 that is about 110 MiB. The standard values are a request of 128Mi and a limit of 192Mi.

## Rules for a fix
- Limit lowered below what the cache needs: restore the standard request and limit.
- `CACHE_MB` raised without more memory: put `CACHE_MB` back to 96. Do not raise the limit to fit a bigger cache.
- The memory limit of shop-api may not go above 256Mi. That is the budget agreed for this service. A cache above 160 MB
  does not fit in it and needs a decision by the service owner, so escalate if somebody really needs one.
