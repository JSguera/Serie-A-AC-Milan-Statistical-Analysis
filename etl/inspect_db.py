"""List database tables and inspect three rows of matches."""

from app.db import get_connection


def main():
    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute("SHOW TABLES")
            tables = sorted(row[0] for row in cursor.fetchall())
            print("Tables:", tables)
            if "matches" not in tables:
                print("\nTable 'matches' was not found in this database.")
                return

            cursor.execute("SELECT * FROM `matches` LIMIT 3")
            print("\nTable: matches")
            print("Columns:", [column[0] for column in cursor.description])
            print("First three rows (no particular order):")
            for row in cursor.fetchall():
                print(row)
    finally:
        connection.close()


if __name__ == "__main__":
    main()

