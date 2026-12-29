# Incident E402 Connection Timeout
Error E402 occurs when the upstream gateway times out or drops an authenticated session.
First check Redis availability, confirm token expiry, and apply exponential backoff (max 3 retries).
---
# Ticket INC-471 Escalation Playbook
If E402 affects more than 5% of customer requests for 10 consecutive minutes, page Security Lead
(Taylor Chen) and Operations Owner (Mina Patel). Publish a status update within 30 minutes.
---
# Vendor Spend Escalation
Any unexpected cloud spike over 20% above monthly budget (e.g. Pinecone Cloud or VectorGrid)
must be reviewed with Finance Director (Sam Rivera) before next billing cycle.
