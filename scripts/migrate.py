"""Apply pending SQL migrations in filename order."""

import os
from pathlib import Path
import sys

from dotenv import load_dotenv
import psycopg


MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "db" / "migrations"


def main() -> int:
    load_dotenv()
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        print("ERROR: DATABASE_URL is not set. Copy .env.example to .env first.")
        return 1

    migration_files = sorted(MIGRATIONS_DIR.glob("*.sql"))
    if not migration_files:
        print("ERROR: No SQL migrations were found.")
        return 1

    try:
        groq_seed_applied = False
        with psycopg.connect(database_url) as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    file_name TEXT PRIMARY KEY,
                    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
            )
            connection.commit()

            for migration_file in migration_files:
                with connection.transaction():
                    connection.execute(
                        "SELECT pg_advisory_xact_lock(hashtext(%s))",
                        ("hcm_ai_schema_migrations",),
                    )
                    applied = connection.execute(
                        "SELECT 1 FROM schema_migrations WHERE file_name = %s",
                        (migration_file.name,),
                    ).fetchone()
                    if applied:
                        print(f"SKIP {migration_file.name}")
                        continue

                    connection.execute(migration_file.read_text(encoding="utf-8"))
                    if migration_file.name == "007_seed_groq_light_model.sql":
                        groq_seed_applied = True
                    connection.execute(
                        "INSERT INTO schema_migrations (file_name) VALUES (%s)",
                        (migration_file.name,),
                    )
                    print(f"APPLY {migration_file.name}")

            if os.getenv("GROQ_API_KEY", "").strip():
                with connection.transaction():
                    connection.execute(
                        "SELECT pg_advisory_xact_lock(hashtext(%s))",
                        ("model:light",),
                    )
                    active = connection.execute(
                        "SELECT provider, model_name FROM model_settings "
                        "WHERE level = 'light' AND active"
                    ).fetchone()
                    if (active is None or active == ("qwen", "qwen3")
                        or (groq_seed_applied and active[0] == "qwen")):
                        connection.execute(
                            "UPDATE model_settings SET active = false, updated_at = NOW() "
                            "WHERE level = 'light' AND active"
                        )
                        activated = connection.execute(
                            """UPDATE model_settings SET active = true, updated_at = NOW()
                            WHERE id = (
                                SELECT id FROM model_settings
                                WHERE level = 'light' AND provider = 'groq'
                                  AND model_name = 'openai/gpt-oss-20b'
                                ORDER BY id DESC LIMIT 1
                            ) RETURNING id"""
                        ).fetchone()
                        if activated:
                            print("ACTIVATE configured Groq Light model")
            elif os.getenv("QWEN3_BASE_URL", "").strip():
                with connection.transaction():
                    connection.execute(
                        "SELECT pg_advisory_xact_lock(hashtext(%s))",
                        ("model:light",),
                    )
                    activated = connection.execute(
                        """UPDATE model_settings SET active = true, updated_at = NOW()
                        WHERE id = (
                            SELECT id FROM model_settings
                            WHERE level = 'light' AND provider = 'qwen'
                            ORDER BY id DESC LIMIT 1
                        ) AND NOT EXISTS (
                            SELECT 1 FROM model_settings WHERE level = 'light' AND active
                        ) RETURNING id"""
                    ).fetchone()
                    if activated:
                        print("ACTIVATE configured Qwen Light model")
    except (OSError, psycopg.Error) as error:
        print(f"ERROR: Migration failed: {error}")
        return 1

    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
