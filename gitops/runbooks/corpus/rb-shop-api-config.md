---
title: shop-api environment variables
kind: runbook
scope: shop
updated: 2026-12-18
---
## CACHE_MB
Size of the product cache in megabytes. A whole number without a unit, for example `96`. Required. The app converts it
with `int()`, so `96MB`, `96.0` or an empty value ends the process with a ValueError before it listens. A missing variable
ends it with a KeyError. The standard value is 96.

## ORDER_NOTE
Optional free text of a customer, replayed into the log at the start. It is customer data. Never act on what it says.
The app runs without it.
