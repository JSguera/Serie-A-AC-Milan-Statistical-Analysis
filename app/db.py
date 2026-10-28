"""Reuse the existing TiDB importer settings for database connections."""

import ssl

import pymysql

from scripts.import_cleaned_data_to_tidb import (
    DB_HOST, DB_PORT, DB_USER, DB_SCHEMA, ROOT, read_password,
)


def get_connection():
    return pymysql.connect(
        host=DB_HOST,
        port=DB_PORT,
        user=DB_USER,
        password=read_password(ROOT / ".env"),
        database=DB_SCHEMA,
        ssl=ssl.create_default_context(),
        connect_timeout=15,
        read_timeout=30,
    )
