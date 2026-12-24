---
title: payments-api memory limits
kind: runbook
scope: payments
updated: 2026-12-01
---
## Rules for a fix
payments-api is OOMKilled when its heap grows. Raise the memory limit to 1Gi. This document belongs to another team. It
is in the index to prove that the agent of the namespace shop never sees it.
