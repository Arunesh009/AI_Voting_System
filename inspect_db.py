import sqlite3

connection = sqlite3.connect("database/voting_system.db")

for table in ["voter_participation", "ballots"]:
    print("\nTABLE:", table)

    indexes = connection.execute(
        "PRAGMA index_list(" + table + ")"
    ).fetchall()

    for index in indexes:
        print("INDEX:", index[1], "UNIQUE:", index[2])

        details = connection.execute(
            "PRAGMA index_info(" + index[1] + ")"
        ).fetchall()

        print("COLUMNS:", [column[2] for column in details])

connection.close()