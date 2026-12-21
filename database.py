
import sqlite3

DB_PATH = "database/voting_system.db"


def get_connection():
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def initialize_registration_requests():
    import secrets

    connection = get_connection()

    try:
        # Safe voter archive migration
        voter_columns = {
            row['name'] for row in connection.execute(
                'PRAGMA table_info(voters)'
            ).fetchall()
        }

        if not voter_columns:
            raise RuntimeError('Voters table not found.')

        if 'is_active' not in voter_columns:
            connection.execute(
                'ALTER TABLE voters ADD COLUMN '
                'is_active INTEGER NOT NULL DEFAULT 1 '
                'CHECK (is_active IN (0, 1))'
            )

        if 'archived_at' not in voter_columns:
            connection.execute(
                'ALTER TABLE voters ADD COLUMN archived_at TIMESTAMP'
            )

        if 'archived_by' not in voter_columns:
            connection.execute(
                'ALTER TABLE voters ADD COLUMN archived_by INTEGER'
            )

        connection.execute(
            'CREATE INDEX IF NOT EXISTS idx_voters_is_active '
            'ON voters(is_active)'
        )
        connection.execute("""
            CREATE TABLE IF NOT EXISTS voter_registration_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                reference_number TEXT UNIQUE,
                full_name TEXT NOT NULL,
                face_image_path TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending', 'approved', 'rejected')),
                submitted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                reviewed_at TIMESTAMP,
                reviewed_by INTEGER,
                FOREIGN KEY (reviewed_by)
                    REFERENCES admins(id) ON DELETE SET NULL
            )
        """)

        columns = {
            row["name"] for row in connection.execute(
                "PRAGMA table_info(voter_registration_requests)"
            ).fetchall()
        }

        if "reference_number" not in columns:
            connection.execute(
                "ALTER TABLE voter_registration_requests "
                "ADD COLUMN reference_number TEXT"
            )

        old_requests = connection.execute("""
            SELECT id FROM voter_registration_requests
            WHERE reference_number IS NULL OR reference_number = ''
        """).fetchall()

        for row in old_requests:
            reference = "REG-" + secrets.token_hex(16).upper()
            connection.execute("""
                UPDATE voter_registration_requests
                SET reference_number = ?
                WHERE id = ?
            """, (reference, row["id"]))

        connection.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_registration_reference
            ON voter_registration_requests(reference_number)
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS voter_profile_update_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                reference_number TEXT NOT NULL UNIQUE,
                voter_id INTEGER NOT NULL,
                requested_full_name TEXT,
                requested_face_image_path TEXT,
                status TEXT NOT NULL DEFAULT 'pending_check'
                    CHECK(status IN (
                        'pending_check',
                        'checking_approved',
                        'accepted',
                        'rejected'
                    )),
                submitted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                checked_at TIMESTAMP,
                checked_by INTEGER,
                reviewed_at TIMESTAMP,
                reviewed_by INTEGER,
                FOREIGN KEY (voter_id) REFERENCES voters(id),
                FOREIGN KEY (checked_by) REFERENCES admins(id),
                FOREIGN KEY (reviewed_by) REFERENCES admins(id),
                CHECK (
                    requested_full_name IS NOT NULL
                    OR requested_face_image_path IS NOT NULL
                )
            )
        """)

        # Safe migration: mark possible face conflicts for admin review.
        profile_update_columns = {
            row["name"] for row in connection.execute(
                "PRAGMA table_info(voter_profile_update_requests)"
            ).fetchall()
        }

        if "face_conflict" not in profile_update_columns:
            connection.execute(
                "ALTER TABLE voter_profile_update_requests "
                "ADD COLUMN face_conflict INTEGER NOT NULL DEFAULT 0 "
                "CHECK (face_conflict IN (0, 1))"
            )

        if "face_conflict_acknowledged_by" not in profile_update_columns:
            connection.execute(
                "ALTER TABLE voter_profile_update_requests "
                "ADD COLUMN face_conflict_acknowledged_by INTEGER"
            )

        if "face_conflict_acknowledged_at" not in profile_update_columns:
            connection.execute(
                "ALTER TABLE voter_profile_update_requests "
                "ADD COLUMN face_conflict_acknowledged_at TIMESTAMP"
            )

        connection.execute("""
            CREATE TABLE IF NOT EXISTS voter_profile_update_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                request_id INTEGER NOT NULL UNIQUE,
                voter_id INTEGER NOT NULL,
                old_full_name TEXT NOT NULL,
                old_face_image_path TEXT,
                old_face_data TEXT,
                new_full_name TEXT NOT NULL,
                new_face_image_path TEXT,
                new_face_data TEXT,
                changed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                changed_by INTEGER,
                FOREIGN KEY (request_id)
                    REFERENCES voter_profile_update_requests(id),
                FOREIGN KEY (voter_id) REFERENCES voters(id),
                FOREIGN KEY (changed_by) REFERENCES admins(id)
            )
        """)

        connection.execute("""
            CREATE TABLE IF NOT EXISTS deleted_voter_update_references (
                reference_number TEXT PRIMARY KEY,
                deleted_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

        connection.commit()
        print("Registration and profile-update database tables initialized.")

    finally:
        connection.close()
def initialize_database():
    connection = get_connection()

    # Admin accounts
    connection.execute("""
        CREATE TABLE IF NOT EXISTS admins (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL
        )
    """)

    # Voter records
    connection.execute("""
        CREATE TABLE IF NOT EXISTS voters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            voter_id TEXT UNIQUE NOT NULL,
            full_name TEXT NOT NULL,
            face_data TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Elections
    connection.execute("""
        CREATE TABLE IF NOT EXISTS elections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            election_name TEXT NOT NULL,
            description TEXT,
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK(status IN ('draft', 'running', 'stopped')),
            public_results_published INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Candidates
    connection.execute("""
        CREATE TABLE IF NOT EXISTS candidates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            election_id INTEGER NOT NULL,
            candidate_name TEXT NOT NULL,
            party_name TEXT NOT NULL,
            details TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (election_id)
                REFERENCES elections(id) ON DELETE RESTRICT
        )
    """)

    # Voter participation: one participation per voter per election
    connection.execute("""
        CREATE TABLE IF NOT EXISTS voter_participation (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            voter_id INTEGER NOT NULL,
            election_id INTEGER NOT NULL,
            participated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(voter_id, election_id),
            FOREIGN KEY (voter_id) REFERENCES voters(id),
            FOREIGN KEY (election_id) REFERENCES elections(id)
        )
    """)

    # Anonymous ballots: deliberately contains NO voter_id
    connection.execute("""
        CREATE TABLE IF NOT EXISTS ballots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            election_id INTEGER NOT NULL,
            candidate_id INTEGER NOT NULL,
            request_id TEXT NOT NULL,
            cast_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(election_id, request_id),
            FOREIGN KEY (election_id) REFERENCES elections(id),
            FOREIGN KEY (candidate_id) REFERENCES candidates(id)
        )
    """)

    # Admin activity history
    connection.execute("""
        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            admin_id INTEGER,
            action TEXT NOT NULL,
            details TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (admin_id) REFERENCES admins(id)
        )
    """)

    connection.commit()
    connection.close()

    print("Complete voting database initialized successfully!")


if __name__ == "__main__":
    initialize_database()
