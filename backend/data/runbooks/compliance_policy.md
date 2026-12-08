# Platform Compliance & Audit Policy

## Control Matrix
- **SOC2-CC6 Access & Token Rotation**: Applies to API Edge Gateway, Auth Token Gateway, and Billing & Invoicing Service. Requires 30-day JWT signing key rotation and quarterly access reviews.
- **PCI-DSS Req 3 Ledger Encryption**: Applies to Billing & Invoicing Service and Nightly Settlement Worker. Requires AES-256-GCM column encryption on Ledger PostgreSQL Primary.
- **ISO27001-A12 Failover & Backup**: Applies to Nightly Settlement Worker and Compliance Audit Reporter. Requires verified multi-AZ replica failover drills and daily snapshot checksums.

## Ownership Escalation
Platform Infrastructure Team (`#oncall-infra`) owns API Edge Gateway, Distributed Rate Limiter, and Compliance Audit Reporter. Identity Platform Team (`#oncall-identity`) owns Auth Token Gateway. Payments Core Team (`#oncall-payments`) owns Billing & Invoicing Service and Nightly Settlement Worker.
