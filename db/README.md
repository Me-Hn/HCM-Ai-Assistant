# Database Schema

PostgreSQL with pgvector for the HCM AI assistant.

Docker applies `init.sql` and all mounted migrations when it creates a new
database volume. To apply migrations to an existing volume, run these from the
project root:

```bash
docker compose exec -T db psql -U hcm -d hcm_ai < db/migrations/001_create_audit_records.sql
docker compose exec -T db psql -U hcm -d hcm_ai < db/migrations/002_create_policy_tables.sql
docker compose exec -T db psql -U hcm -d hcm_ai < db/migrations/003_set_policy_embedding_dimensions.sql
docker compose exec -T db psql -U hcm -d hcm_ai < db/migrations/004_create_export_settings.sql
```

Current tables:

- `audit_records` - automatic, append-only request audit records
- `policy_files` - original PDF and Word file bytes and metadata
- `policies` - company policy versions and activation status
- `policy_chunks` - extracted text pieces and pgvector embeddings
- `export_settings` - server-owned export row limits and prices
