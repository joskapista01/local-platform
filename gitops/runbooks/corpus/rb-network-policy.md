---
title: A pod cannot reach another service
kind: runbook
scope: shared
updated: 2026-12-08
---
## Symptoms
Connections time out instead of being refused. DNS works.

## Cause
Namespaces are closed by default. The namespace shop allows traffic inside of it and DNS, nothing else. A timeout is
typical for a NetworkPolicy, `connection refused` is a service without a listener.

## Fix
A new connection needs a rule in the platform repository on both sides. Escalate with source, target and port.
