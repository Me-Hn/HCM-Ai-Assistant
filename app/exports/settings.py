"""Read export limits and prices from PostgreSQL."""

from dataclasses import dataclass

import psycopg

from app.config import get_settings


@dataclass(frozen=True)
class ExportSettings:
    table_row_limit: int
    file_row_limit: int
    table_price: int
    csv_price: int
    excel_price: int
    pdf_price: int

    def price_for(self, format_name: str) -> int:
        if format_name == "docx":
            return self.pdf_price
        return getattr(self, f"{format_name}_price")


async def read_export_settings() -> ExportSettings:
    try:
        async with await psycopg.AsyncConnection.connect(
            get_settings().database_url, connect_timeout=5
        ) as connection:
            rows = await (await connection.execute(
                "SELECT key, value FROM export_settings"
            )).fetchall()
    except psycopg.Error as error:
        raise ValueError("Export settings are unavailable") from error
    values = dict(rows)
    required = ExportSettings.__dataclass_fields__
    if any(type(values.get(key)) is not int or values[key] <= 0 for key in required):
        raise ValueError("Export settings are missing or invalid")
    return ExportSettings(**{key: values[key] for key in required})
