# Billing & Invoicing Service SLA & Ledger Controls

## Architecture
Billing & Invoicing Service processes synchronous payment authorizations and writes idempotent journal entries to Ledger PostgreSQL Primary. It authenticates caller scopes through Auth Token Gateway before committing any ledger mutation.

## Downstream Consumers
Nightly Settlement Worker consumes finalized invoice batches from Billing & Invoicing Service and replicates audit records to Audit Event Warehouse. Compliance Audit Reporter aggregates monthly reconciliation snapshots from both Billing & Invoicing Service and Audit Event Warehouse.

## Compliance & Encryption
All cardholder and invoice payloads in Ledger PostgreSQL Primary must obey PCI-DSS Req 3 Ledger Encryption with envelope-encrypted columns and quarterly key audits.
