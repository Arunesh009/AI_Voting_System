import re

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


candidate_bp = Blueprint(
    "candidates",
    __name__,
    url_prefix="/admin/candidates"
)


# =====================================
# CANDIDATE MANAGEMENT PAGE
# =====================================

@candidate_bp.route("/")
@login_required
def candidate_list():

    csrf_token = session.get("admin_candidate_csrf")
    if not csrf_token:
        csrf_token = secrets.token_urlsafe(32)
        session["admin_candidate_csrf"] = csrf_token

    connection = get_connection()

    candidates = connection.execute("""
        SELECT
            rc.id,
            rc.candidate_name,
            rc.party_name,
            rc.details,
            rc.created_at,
            COUNT(ec.id) AS total_elections
        FROM registered_candidates rc
        LEFT JOIN election_candidates ec
            ON ec.registered_candidate_id = rc.id
        WHERE rc.is_active = 1
        GROUP BY rc.id
        ORDER BY rc.id DESC
    """).fetchall()

    connection.close()

    return render_template(
        "admin/candidates.html",
        candidates=candidates,
        csrf_token=csrf_token,
        username=current_user.username
    )


# =====================================
# REGISTER NEW CANDIDATE
# =====================================

@candidate_bp.route("/add", methods=["POST"])
@login_required
def add_candidate():

    submitted_token = request.form.get("csrf_token", "")
    saved_token = session.get("admin_candidate_csrf", "")
    if not saved_token or not secrets.compare_digest(submitted_token, saved_token):
        abort(400, description="Invalid or expired security token. Refresh the page.")

    candidate_name = request.form.get(
        "candidate_name", ""
    ).strip()

    party_name = request.form.get(
        "party_name", ""
    ).strip()

    details = request.form.get(
        "details", ""
    ).strip()

    if not candidate_name or not party_name:
        flash("Candidate name and party name are required.", "error")
        return redirect(url_for("candidates.candidate_list"))

    if len(candidate_name) > 150 or len(party_name) > 150:
        flash("Name or party name is too long.", "error")
        return redirect(url_for("candidates.candidate_list"))

    if not re.fullmatch(r"[A-Za-z ]+", candidate_name):
        flash("Candidate name can contain only English letters and spaces.", "error")
        return redirect(url_for("candidates.candidate_list"))

    connection = get_connection()

    try:
        connection.execute("""
            INSERT INTO registered_candidates
            (candidate_name, party_name, details)
            VALUES (?, ?, ?)
        """, (candidate_name, party_name, details))

        connection.commit()

        flash("Candidate registered successfully!", "success")

    except sqlite3.Error:
        connection.rollback()
        flash("Candidate registration failed.", "error")

    finally:
        connection.close()

    return redirect(url_for("candidates.candidate_list"))


# =====================================
# EDIT CANDIDATE
# =====================================

@candidate_bp.route("/edit/<int:candidate_id>", methods=["POST"])
@login_required
def edit_candidate(candidate_id):

    submitted_token = request.form.get("csrf_token", "")
    saved_token = session.get("admin_candidate_csrf", "")
    if not saved_token or not secrets.compare_digest(submitted_token, saved_token):
        abort(400, description="Invalid or expired security token. Refresh the page.")

    candidate_name = request.form.get(
        "candidate_name", ""
    ).strip()

    party_name = request.form.get(
        "party_name", ""
    ).strip()

    details = request.form.get(
        "details", ""
    ).strip()

    if not candidate_name or not party_name:
        flash("Candidate name and party name are required.", "error")
        return redirect(url_for("candidates.candidate_list"))

    if len(candidate_name) > 150 or len(party_name) > 150:
        flash("Name or party name is too long.", "error")
        return redirect(url_for("candidates.candidate_list"))

    if not re.fullmatch(r"[A-Za-z ]+", candidate_name):
        flash("Candidate name can contain only English letters and spaces.", "error")
        return redirect(url_for("candidates.candidate_list"))

    connection = get_connection()

    try:
        connection.execute("BEGIN IMMEDIATE")

        candidate = connection.execute("""
            SELECT id
            FROM registered_candidates
            WHERE id = ? AND is_active = 1
        """, (candidate_id,)).fetchone()

        if not candidate:
            connection.rollback()
            flash("Candidate not found.", "error")

        else:
            running_election = connection.execute("""
                SELECT e.election_name
                FROM election_candidates ec
                JOIN elections e ON e.id = ec.election_id
                WHERE ec.registered_candidate_id = ?
                AND e.status = 'running'
                LIMIT 1
            """, (candidate_id,)).fetchone()

            if running_election:
                connection.rollback()
                flash(
                    "This candidate is selected in a running election. "
                    "Stop that election before editing.",
                    "error"
                )

            else:
                connection.execute("""
                    UPDATE registered_candidates
                    SET candidate_name = ?,
                        party_name = ?,
                        details = ?
                    WHERE id = ?
                """, (
                    candidate_name,
                    party_name,
                    details,
                    candidate_id
                ))

                # Update candidate details in linked elections.
                connection.execute("""
                    UPDATE candidates
                    SET candidate_name = ?,
                        party_name = ?,
                        details = ?
                    WHERE id IN (
                        SELECT candidate_id
                        FROM election_candidates
                        WHERE registered_candidate_id = ?
                    )
                """, (
                    candidate_name,
                    party_name,
                    details,
                    candidate_id
                ))

                connection.commit()
                flash("Candidate updated successfully!", "success")

    except sqlite3.Error:
        connection.rollback()
        flash("Candidate update failed.", "error")

    finally:
        connection.close()

    return redirect(url_for("candidates.candidate_list"))


# =====================================
# DELETE CANDIDATE
# =====================================

@candidate_bp.route("/delete/<int:candidate_id>", methods=["POST"])
@login_required
def delete_candidate(candidate_id):

    submitted_token = request.form.get("csrf_token", "")
    saved_token = session.get("admin_candidate_csrf", "")
    if not saved_token or not secrets.compare_digest(submitted_token, saved_token):
        abort(400, description="Invalid or expired security token. Refresh the page.")

    connection = get_connection()

    try:
        connection.execute("BEGIN IMMEDIATE")

        candidate = connection.execute("""
            SELECT id
            FROM registered_candidates
            WHERE id = ? AND is_active = 1
        """, (candidate_id,)).fetchone()

        if not candidate:
            connection.rollback()
            flash("Candidate not found.", "error")

        else:
            running_election = connection.execute("""
                SELECT e.election_name
                FROM election_candidates ec
                JOIN elections e ON e.id = ec.election_id
                WHERE ec.registered_candidate_id = ?
                AND e.status = 'running'
                LIMIT 1
            """, (candidate_id,)).fetchone()

            if running_election:
                connection.rollback()
                flash(
                    "This candidate is selected in a running election. "
                    "Stop that election before deleting.",
                    "error"
                )

            else:
                # Soft delete: preserve old election records.
                connection.execute("""
                    UPDATE registered_candidates
                    SET is_active = 0
                    WHERE id = ?
                """, (candidate_id,))

                connection.commit()
                flash("Candidate deleted successfully!", "success")

    except sqlite3.Error:
        connection.rollback()
        flash("Candidate deletion failed.", "error")

    finally:
        connection.close()

    return redirect(url_for("candidates.candidate_list"))
