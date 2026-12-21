
from database import get_connection


def add_voter_photo_column():
    connection = get_connection()

    try:
        columns = connection.execute(
            "PRAGMA table_info(voters)"
        ).fetchall()

        column_names = [column["name"] for column in columns]

        if "face_image_path" not in column_names:
            connection.execute("""
                ALTER TABLE voters
                ADD COLUMN face_image_path TEXT
            """)
            connection.commit()
            print("Voter photo column added successfully!")

        else:
            print("Voter photo column already exists.")

    except Exception as error:
        connection.rollback()
        print("Database update failed:", error)

    finally:
        connection.close()


if __name__ == "__main__":
    add_voter_photo_column()
