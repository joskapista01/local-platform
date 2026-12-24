---
title: shop-api OOMKilled after the cache was enlarged
kind: incident
scope: shop
updated: 2025-10-07
source: example, written for the lab
---
## Symptoms
OOMKilled during the cache warm-up after `CACHE_MB` went from 96 to 200.

## Fix
Memory limit raised to 512Mi. This was before the memory budget of the service was agreed.
