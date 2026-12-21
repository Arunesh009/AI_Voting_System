
from database import get_connection


def update_candidate_system():
    connection = get_connection()

    try:
        columns = connection.execute(
            "PRAGMA table_info(registered_candidates)"
        ).fetchall()

        column_names = [column["name"] for column in columns]

        if "is_active" not in column_names:
            connection.execute("""
                ALTER TABLE registered_candidates
                ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1
            """)
            print("Candidate active status added successfully!")
        else:
            print("Candidate active status already exists.")

        connection.commit()

    except Exception as error:
        connection.rollback()
        print("Database update failed:", error)

    finally:
        connection.close()


if __name__ == "__main__":
    update_candidate_system()
