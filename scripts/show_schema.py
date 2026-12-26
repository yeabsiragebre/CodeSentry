"""Display schema of a scan_history database."""

import sqlite3
import sys


def main():
    if len(sys.argv) < 2:
        print("Usage: python show_schema.py <database_path>")
        sys.exit(1)

    db_path = sys.argv[1]
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    cursor = conn.cursor()

    # Get user_version
    cursor.execute("PRAGMA user_version")
    version = cursor.fetchone()[0]
    print(f"PRAGMA user_version = {version}")
    print()

    # Get CREATE statements for main tables
    for table in ["investigations", "exposures", "findings"]:
        cursor.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,))
        result = cursor.fetchone()
        if result:
            print(result[0])
            print()

    conn.close()


if __name__ == "__main__":
    main()
