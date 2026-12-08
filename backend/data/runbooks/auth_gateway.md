# Auth Token Gateway Architecture & Failover

## Overview
The Auth Token Gateway issues short-lived RS256 JWT access tokens and validates refresh sessions against the Session Redis Cluster in `ap-south-1`. Every Tier-0 edge and payment flow depends directly or transitively on Auth Token Gateway availability.

## Dependency & Blast Radius
If Session Redis Cluster experiences elevated p99 latency (>40ms) or a primary shard failover, Auth Token Gateway falls back to read-only token introspection for 120 seconds, while new logins queue behind circuit breakers. Both API Edge Gateway and Billing & Invoicing Service degrade if token verification stalls.

## Compliance Requirements
Under SOC2-CC6 Access & Token Rotation, signing keys rotate every 30 days via automated KMS envelopes, and JWKS endpoints must maintain a 5-minute max-age cache header.
