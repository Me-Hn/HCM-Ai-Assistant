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
docker compose exec -T db psql -U hcm -d hcm_ai < db/migrations/005_create_model_usage.sql
docker compose exec -T db psql -U hcm -d hcm_ai < db/migrations/006_seed_qwen_light_model.sql
docker compose exec -T db psql -U hcm -d hcm_ai < db/migrations/007_seed_groq_light_model.sql
docker compose exec -T db psql -U hcm -d hcm_ai < db/migrations/008_company_light_model.sql
docker compose exec -T db psql -U hcm -d hcm_ai < db/migrations/009_company_dynamic_routing.sql
```

Current tables:

- `audit_records` - automatic, append-only request audit records
- `policy_files` - original PDF and Word file bytes and metadata
- `policies` - company policy versions and activation status
- `policy_chunks` - extracted text pieces and pgvector embeddings
- `export_settings` - server-owned export row limits and prices
- `model_settings` - active Light and Strong chat model configuration and prices
- `company_settings` - company Light model override and permissions for Strong and fallback
- `usage_records` - append-only routed chat and Gemini reranking metadata and provider cost estimates
- `provider_connections` - encrypted, company-scoped provider credentials and connection status
- `company_model_assignments` - company-scoped Simple, Medium, Complex, and Fallback assignments
