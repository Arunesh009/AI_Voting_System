
from database import get_connection


def add_candidate_system():
    connection = get_connection()

    try:
        connection.execute("BEGIN IMMEDIATE")

        # Master registered candidates
        connection.execute("""
            CREATE TABLE IF NOT EXISTS registered_candidates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                candidate_name TEXT NOT NULL,
                party_name TEXT NOT NULL,
                details TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Link registered candidates with elections
        connection.execute("""
            CREATE TABLE IF NOT EXISTS election_candidates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                election_id INTEGER NOT NULL,
                registered_candidate_id INTEGER NOT NULL,
                candidate_id INTEGER NOT NULL UNIQUE,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

                UNIQUE(election_id, registered_candidate_id),

                FOREIGN KEY (election_id)
                    REFERENCES elections(id),

                FOREIGN KEY (registered_candidate_id)
                    REFERENCES registered_candidates(id),

                FOREIGN KEY (candidate_id)
                    REFERENCES candidates(id)
            )
        """)

        connection.commit()

        print("Candidate registration system added successfully!")

    except Exception as error:
        connection.rollback()
        print("Database update failed:", error)

    finally:
        connection.close()


if __name__ == "__main__":
    add_candidate_system()
