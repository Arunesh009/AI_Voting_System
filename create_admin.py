
from werkzeug.security import generate_password_hash
from database import get_connection


def create_admin():
    print("=== Create Admin Account ===")

    username = input("Enter admin username: ").strip()
    password = input("Enter admin password: ")
    confirm_password = input("Confirm admin password: ")

    if not username or not password:
        print("Username and password cannot be empty.")
        return

    if password != confirm_password:
        print("Passwords do not match.")
        return

    if len(password) < 12:
        print("Password must be at least 12 characters long.")
        return

    password_hash = generate_password_hash(password)

    connection = get_connection()

    try:
        connection.execute(
            "INSERT INTO admins (username, password_hash) VALUES (?, ?)",
            (username, password_hash)
        )

        connection.commit()
        print("Admin account created successfully!")

    except Exception as error:
        connection.rollback()
        print("Could not create admin account:", error)

    finally:
        connection.close()


if __name__ == "__main__":
    create_admin()
