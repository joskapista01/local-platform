---
title: shop-api crashes on CACHE_MB with a unit
kind: incident
scope: shop
updated: 2026-12-24
source: https://github.com/joskapista01/ops-agent-test-app/pull/7
---
## Symptoms
Crash loop with exit code 1. Log: `ValueError: invalid literal for int() with base 10: '96MB'`.

## Cause
A commit changed `CACHE_MB` from `96` to `96MB`.

## Fix
`CACHE_MB` back to `96`. Memory was fine, with a peak of 109 MiB under a limit of 192Mi.
