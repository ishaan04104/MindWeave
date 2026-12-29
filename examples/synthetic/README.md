# MindWeave synthetic demo

These files contain fictional data only. They are designed to exercise the
complete local pipeline:

- `customers.csv`, `orders.csv`, and `support_tickets.csv` test CSV ingestion,
  relationship discovery, joins, and retrieval.
- `vendors.csv` and `vendor_spend_and_employees.xlsx` test vendor spend and
  employee analytics across multiple workbook sheets.
- `company_policies.pdf` tests PDF extraction, policy retrieval, citations, and
  agent context.

Regenerate them with:

```bash
make demo-data
```

Suggested demo questions:

- “Which departments had the highest vendor spend?”
- “Which orders belong to customers in the healthcare industry?”
- “What is the approval policy for purchases above $10,000?”
- “Which authentication ticket was high priority?”
