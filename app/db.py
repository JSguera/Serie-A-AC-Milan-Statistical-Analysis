"""Website database connections, independent of local data workflows."""

import os
import ssl
from pathlib import Path

import pymysql

ROOT = Path(__file__).resolve().parent.parent

DB_HOST = "gateway01.us-east-1.prod.aws.tidbcloud.com"

DB_PORT = 4000

DB_USER = "4A1s4AsTq3PM5NC.root"

DB_SCHEMA = "serie_a_analytics"

def read_password(env_path: Path) -> str:
    # Hosted deployments supply this through the process environment, without a .env file.
    password = os.environ.get("Databasepassword")
    if password:
        return password
    if not env_path.is_file():
        raise FileNotFoundError(".env was not found; database password was not read")
    for line in env_path.read_text(encoding="utf-8").splitlines():
        key, separator, value = line.partition("=")
        if separator and key.strip().casefold() == "databasepassword":
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
                value = value[1:-1]
            if value:
                return value
    raise ValueError("Databasepassword is missing or empty in the environment and .env")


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
