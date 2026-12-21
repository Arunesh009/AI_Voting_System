
import sqlite3
import secrets

from flask import (
    Blueprint,
    render_template,
    request,
    redirect,
    url_for,
    flash,
    session,
    abort
)

from flask_login import login_required, current_user

from database import get_connection


election_bp = Blueprint(
    "elections",
    __name__,
    url_prefix="/admin/elections"
)


# =====================================
# ELECTION LIST AND CREATE
# =====================================

@election_bp.route("/create", methods=["GET"])
@login_required
def create_election_page():
    csrf_token = session.get("admin_election_csrf")
    if not csrf_token:
        csrf_token = secrets.token_urlsafe(32)
        session["admin_election_csrf"] = csrf_token

    connection = get_connection()
    try:
        registered_candidates = connection.execute(
            """
            SELECT id, candidate_name, party_name, details
            FROM registered_candidates
            WHERE is_active = 1
            ORDER BY candidate_name ASC
            """
        ).fetchall()
    finally:
        connection.close()

    return render_template(
        "admin/create_election.html",
        registered_candidates=registered_candidates,
        csrf_token=csrf_token,
        username=current_user.username
    )


@election_bp.route("/", methods=["GET", "POST"])
@login_required
def election_list():

    csrf_token = session.get("admin_election_csrf")
    if not csrf_token:
        csrf_token = secrets.token_urlsafe(32)
        session["admin_election_csrf"] = csrf_token

    if request.method == "POST":

        submitted_token = request.form.get("csrf_token", "")
        saved_token = session.get("admin_election_csrf", "")
        if not saved_token or not secrets.compare_digest(submitted_token, saved_token):
            abort(400, description="Invalid or expired security token. Refresh the page.")

        election_name = request.form.get(
            "election_name", ""
        ).strip()

        description = request.form.get(
            "description", ""
        ).strip()

        # Selected candidate IDs
        raw_candidate_ids = request.form.getlist("candidate_ids")

        if not election_name:
            flash("Please enter election name.", "error")
            return redirect(url_for("elections.election_list"))

        if len(election_name) > 150:
            flash(
                "Election name cannot exceed 150 characters.",
                "error"
            )
            return redirect(url_for("elections.election_list"))

        if not raw_candidate_ids:
            flash(
                "Please select at least one candidate.",
                "error"
            )
            return redirect(url_for("elections.election_list"))

        # Convert IDs into integers and remove duplicates
        try:
            candidate_ids = list(dict.fromkeys(
                int(candidate_id)
                for candidate_id in raw_candidate_ids
            ))

            if any(candidate_id <= 0 for candidate_id in candidate_ids):
                raise ValueError

        except (ValueError, TypeError):
            flash("Invalid candidate selection.", "error")
            return redirect(url_for("elections.election_list"))

        connection = get_connection()

        try:
            # Start a safe database transaction
            connection.execute("BEGIN IMMEDIATE")

            # Check that every selected candidate exists and is active
            placeholders = ",".join(
                "?" for _ in candidate_ids
            )

            selected_candidates = connection.execute(
                f"""
                SELECT
                    id,
                    candidate_name,
                    party_name,
                    details
                FROM registered_candidates
                WHERE is_active = 1
                AND id IN ({placeholders})
                """,
                candidate_ids
            ).fetchall()

            if len(selected_candidates) != len(candidate_ids):
                connection.rollback()

                flash(
                    "One or more selected candidates are unavailable. "
                    "Please refresh and select again.",
                    "error"
                )

                return redirect(url_for("elections.election_list"))

            # Create election
            election_cursor = connection.execute(
                """
                INSERT INTO elections
                (election_name, description, status)
                VALUES (?, ?, 'draft')
                """,
                (election_name, description)
            )

            election_id = election_cursor.lastrowid

            # Create separate candidate records for this election
            for candidate in selected_candidates:

                candidate_cursor = connection.execute(
                    """
                    INSERT INTO candidates
                    (
                        election_id,
                        candidate_name,
                        party_name,
                        details
                    )
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        election_id,
                        candidate["candidate_name"],
                        candidate["party_name"],
                        candidate["details"]
                    )
                )

                election_specific_candidate_id = (
                    candidate_cursor.lastrowid
                )

                # Link election candidate to master candidate
                connection.execute(
                    """
                    INSERT INTO election_candidates
                    (
                        election_id,
                        registered_candidate_id,
                        candidate_id
                    )
                    VALUES (?, ?, ?)
                    """,
                    (
                        election_id,
                        candidate["id"],
                        election_specific_candidate_id
                    )
                )

            connection.commit()

            flash(
                "Election created successfully with selected candidates!",
                "success"
            )

        except sqlite3.Error:
            connection.rollback()

            flash(
                "Election could not be created. Please try again.",
                "error"
            )

        finally:
            connection.close()

        return redirect(url_for("elections.election_list"))

    # =====================================
    # GET: LOAD ELECTIONS AND CANDIDATES
    # =====================================

    connection = get_connection()

    try:

        elections = connection.execute(
            """
            SELECT
                e.id,
                e.election_name,
                e.description,
                e.status,
                e.public_results_published,
                e.created_at,
                COUNT(c.id) AS total_candidates
            FROM elections e
            LEFT JOIN candidates c
                ON c.election_id = e.id
            GROUP BY e.id
            ORDER BY e.id DESC
            """
        ).fetchall()

        # Load all active registered candidates
        registered_candidates = connection.execute(
            """
            SELECT
                id,
                candidate_name,
                party_name,
                details
            FROM registered_candidates
            WHERE is_active = 1
            ORDER BY candidate_name ASC
            """
        ).fetchall()

    finally:
        connection.close()

    return render_template(
        "admin/elections.html",
        elections=elections,
        registered_candidates=registered_candidates,
        csrf_token=csrf_token,
        username=current_user.username
    )


# =====================================
# START / STOP / RESTART ELECTION
# =====================================

@election_bp.route(
    "/<int:election_id>/action",
    methods=["POST"]
)
@login_required
def election_action(election_id):

    submitted_token = request.form.get("csrf_token", "")
    saved_token = session.get("admin_election_csrf", "")
    if not saved_token or not secrets.compare_digest(submitted_token, saved_token):
        abort(400, description="Invalid or expired security token. Refresh the page.")

    action = request.form.get(
        "action", ""
    ).strip().lower()

    allowed_actions = {
        "start": ("draft", "running"),
        "stop": ("running", "stopped"),
        "restart": ("stopped", "running")
    }

    if action not in allowed_actions:
        flash("Invalid election action.", "error")
        return redirect(url_for("elections.election_list"))

    old_status, new_status = allowed_actions[action]

    connection = get_connection()

    try:

        connection.execute("BEGIN IMMEDIATE")

        election = connection.execute(
            """
            SELECT
                id,
                election_name,
                status
            FROM elections
            WHERE id = ?
            """,
            (election_id,)
        ).fetchone()

        if not election:

            connection.rollback()
            flash("Election not found.", "error")

        elif election["status"] != old_status:

            connection.rollback()

            flash(
                "Election status has changed. "
                "Please refresh the page.",
                "error"
            )

        else:

            # Do not start an election without candidates
            if action in ("start", "restart"):

                candidate_count = connection.execute(
                    """
                    SELECT COUNT(*)
                    FROM candidates
                    WHERE election_id = ?
                    """,
                    (election_id,)
                ).fetchone()[0]

                if candidate_count < 1:

                    connection.rollback()

                    flash(
                        "This election has no candidates. "
                        "Please add candidates before starting.",
                        "error"
                    )

                    return redirect(
                        url_for("elections.election_list")
                    )

            # Start or restart
            if action in ("start", "restart"):

                cursor = connection.execute(
                    """
                    UPDATE elections
                    SET
                        status = ?,
                        public_results_published = 0
                    WHERE id = ?
                    AND status = ?
                    """,
                    (
                        new_status,
                        election_id,
                        old_status
                    )
                )

            # Stop election
            else:

                cursor = connection.execute(
                    """
                    UPDATE elections
                    SET status = ?
                    WHERE id = ?
                    AND status = ?
                    """,
                    (
                        new_status,
                        election_id,
                        old_status
                    )
                )

            if cursor.rowcount != 1:

                connection.rollback()

                flash(
                    "Election status could not be changed.",
                    "error"
                )

            else:

                connection.commit()

                if action == "start":

                    flash(
                        "Election started successfully!",
                        "success"
                    )

                elif action == "stop":

                    flash(
                        "Election stopped successfully!",
                        "success"
                    )

                elif action == "restart":

                    flash(
                        "Election restarted successfully! "
                        "Public results are unpublished.",
                        "success"
                    )

    except sqlite3.Error:

        connection.rollback()

        flash(
            "An error occurred while updating election status.",
            "error"
        )

    finally:

        connection.close()

    return redirect(url_for("elections.election_list"))
