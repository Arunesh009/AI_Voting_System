import os
import secrets

from flask import (
    Blueprint,
    render_template,
    jsonify,
    abort,
    request,
    session,
    send_file,
    flash,
    redirect,
    url_for
)
from flask_login import login_required, current_user

from database import get_connection


admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


@admin_bp.route("/dashboard")
@login_required
def dashboard():
    connection = get_connection()

    try:
        pending_count = connection.execute(
            """
            SELECT COUNT(*)
            FROM voter_registration_requests
            WHERE status = 'pending'
            """
        ).fetchone()[0]
    finally:
        connection.close()

    return render_template(
        "admin/dashboard.html",
        username=current_user.username,
        pending_count=pending_count
    )




# =====================================
# VOTER REGISTRATION REVIEW
# =====================================

@admin_bp.route("/registrations")
@login_required
def pending_registrations():
    token = session.get("admin_registration_csrf")

    if not token:
        token = secrets.token_urlsafe(32)
        session["admin_registration_csrf"] = token

    connection = get_connection()

    try:
        registrations = connection.execute(
            """
            SELECT id, full_name, face_image_path, status, submitted_at
            FROM voter_registration_requests
            WHERE status = 'pending'
            ORDER BY submitted_at ASC, id ASC
            """
        ).fetchall()
    finally:
        connection.close()

    return render_template(
        "admin/pending_registrations.html",
        registrations=registrations,
        csrf_token=token,
        username=current_user.username
    )


@admin_bp.route("/registrations/<int:request_id>/photo")
@login_required
def registration_request_photo(request_id):
    connection = get_connection()

    try:
        registration = connection.execute(
            """
            SELECT face_image_path
            FROM voter_registration_requests
            WHERE id = ? AND status = 'pending'
            """,
            (request_id,)
        ).fetchone()
    finally:
        connection.close()

    if not registration or not registration["face_image_path"]:
        abort(404)

    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    upload_dir = os.path.realpath(
        os.path.join(base_dir, "uploads", "voter_photos")
    )
    photo_path = os.path.realpath(registration["face_image_path"])

    try:
        if os.path.commonpath([upload_dir, photo_path]) != upload_dir:
            abort(403)
    except ValueError:
        abort(403)

    if not os.path.isfile(photo_path):
        abort(404)

    return send_file(photo_path, mimetype="image/jpeg")




# =====================================
# VOTER PROFILE UPDATE REQUEST REVIEW
# =====================================

PROFILE_UPDATE_FACE_THRESHOLD = 0.45


def _profile_update_photo_path(photo_path):
    if not photo_path:
        return None

    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    upload_dir = os.path.realpath(
        os.path.join(base_dir, "uploads", "voter_photos")
    )
    real_path = os.path.realpath(photo_path)

    try:
        if os.path.commonpath([upload_dir, real_path]) != upload_dir:
            return None
    except ValueError:
        return None

    if not os.path.isfile(real_path):
        return None

    return real_path


def _profile_update_csrf():
    token = session.get("admin_profile_update_csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        session["admin_profile_update_csrf"] = token
    return token


def _validate_profile_update_csrf():
    submitted = request.form.get("csrf_token", "")
    saved = session.get("admin_profile_update_csrf", "")

    if not saved or not secrets.compare_digest(submitted, saved):
        abort(400, description="Invalid or expired security token.")


@admin_bp.route("/profile-updates")
@login_required
def profile_update_requests():
    token = _profile_update_csrf()
    connection = get_connection()

    try:
        requests_list = connection.execute(
            """
            SELECT
                r.id,
                r.reference_number,
                r.requested_full_name,
                r.requested_face_image_path,
                r.status,
                r.face_conflict,
                r.face_conflict_acknowledged_by,
                r.face_conflict_acknowledged_at,
                r.submitted_at,
                r.checked_at,
                r.reviewed_at,
                v.voter_id AS voter_code,
                v.full_name AS current_full_name,
                v.is_active
            FROM voter_profile_update_requests AS r
            LEFT JOIN voters AS v ON v.id = r.voter_id
            WHERE r.status IN ('pending_check', 'checking_approved')
            ORDER BY
                CASE r.status
                    WHEN 'pending_check' THEN 1
                    WHEN 'checking_approved' THEN 2
                    WHEN 'accepted' THEN 3
                    ELSE 4
                END,
                r.submitted_at ASC,
                r.id ASC
            """
        ).fetchall()
    finally:
        connection.close()

    return render_template(
        "admin/profile_update_requests.html",
        requests_list=requests_list,
        csrf_token=token,
        username=current_user.username
    )


@admin_bp.route("/profile-updates/<int:request_id>/photo")
@login_required
def profile_update_request_photo(request_id):
    connection = get_connection()

    try:
        row = connection.execute(
            """
            SELECT requested_face_image_path
            FROM voter_profile_update_requests
            WHERE id = ?
            """,
            (request_id,)
        ).fetchone()
    finally:
        connection.close()

    if not row or not row["requested_face_image_path"]:
        abort(404)

    photo_path = _profile_update_photo_path(
        row["requested_face_image_path"]
    )

    if not photo_path:
        abort(404)

    return send_file(photo_path, mimetype="image/jpeg")


@admin_bp.route(
    "/profile-updates/<int:request_id>/check",
    methods=["POST"]
)
@login_required
def check_profile_update_request(request_id):
    _validate_profile_update_csrf()
    connection = get_connection()

    try:
        connection.execute("BEGIN IMMEDIATE")

        row = connection.execute(
            """
            SELECT id, reference_number, status
            FROM voter_profile_update_requests
            WHERE id = ?
            """,
            (request_id,)
        ).fetchone()

        if not row or row["status"] != "pending_check":
            connection.rollback()
            flash("This request is no longer waiting for initial checking.", "warning")
            return redirect(url_for("admin.profile_update_requests"))

        connection.execute(
            """
            UPDATE voter_profile_update_requests
            SET status = 'checking_approved',
                checked_at = CURRENT_TIMESTAMP,
                checked_by = ?
            WHERE id = ? AND status = 'pending_check'
            """,
            (current_user.id, request_id)
        )

        connection.execute(
            """
            INSERT INTO audit_logs (admin_id, action, details)
            VALUES (?, ?, ?)
            """,
            (
                current_user.id,
                "INITIAL_CHECK_PROFILE_UPDATE",
                f"Initial checking completed for request ID {request_id}"
            )
        )

        connection.commit()

    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

    flash("Initial checking completed. Final review is now available.", "success")
    return redirect(url_for("admin.profile_update_requests"))


@admin_bp.route(
    "/profile-updates/<int:request_id>/accept",
    methods=["POST"]
)
@login_required
def accept_profile_update_request(request_id):
    from face_engine import load_image, compare_faces

    _validate_profile_update_csrf()
    connection = get_connection()

    try:
        connection.execute("BEGIN IMMEDIATE")

        row = connection.execute(
            """
            SELECT
                r.id,
                r.reference_number,
                r.voter_id,
                r.requested_full_name,
                r.requested_face_image_path,
                r.status,
                r.face_conflict,
                r.face_conflict_acknowledged_by,
                r.face_conflict_acknowledged_at,
                v.full_name AS old_full_name,
                v.face_image_path AS old_face_image_path,
                v.face_data AS old_face_data,
                v.is_active
            FROM voter_profile_update_requests AS r
            JOIN voters AS v ON v.id = r.voter_id
            WHERE r.id = ?
            """,
            (request_id,)
        ).fetchone()

        if not row or row["status"] != "checking_approved":
            connection.rollback()
            flash("Only requests with checking approved can be accepted.", "warning")
            return redirect(url_for("admin.profile_update_requests"))

        if (
            row["face_conflict"]
            and not row["face_conflict_acknowledged_at"]
        ):
            connection.rollback()
            flash(
                "Please acknowledge the possible duplicate-face warning "
                "before final review.",
                "warning"
            )
            return redirect(url_for("admin.profile_update_requests"))

        if not row["is_active"]:
            connection.rollback()
            flash("This voter is archived. Restore the voter before reviewing this request.", "error")
            return redirect(url_for("admin.profile_update_requests"))

        old_name = row["old_full_name"]
        old_photo = row["old_face_image_path"]
        old_face_data = row["old_face_data"]

        new_name = row["requested_full_name"] or old_name
        new_photo = old_photo
        new_face_data = old_face_data

        requested_photo_path = row["requested_face_image_path"]

        if requested_photo_path:
            approved_path = _profile_update_photo_path(old_photo)
            requested_path = _profile_update_photo_path(requested_photo_path)

            if not approved_path or not requested_path:
                connection.rollback()
                flash("A profile photo is missing or outside the permitted upload folder. Request not accepted.", "error")
                return redirect(url_for("admin.profile_update_requests"))

            approved_image = load_image(approved_path)
            requested_image = load_image(requested_path)

            if approved_image is None or requested_image is None:
                connection.rollback()
                flash("A profile photo could not be loaded. Request not accepted.", "error")
                return redirect(url_for("admin.profile_update_requests"))

            own_score, own_error = compare_faces(
                approved_image,
                requested_image
            )

            if own_score is None:
                connection.rollback()
                flash("Face verification could not be completed. Request not accepted.", "error")
                return redirect(url_for("admin.profile_update_requests"))

            if own_score < PROFILE_UPDATE_FACE_THRESHOLD:
                connection.rollback()
                flash("The requested photo did not match the voter's current approved photo. Request not accepted.", "error")
                return redirect(url_for("admin.profile_update_requests"))

            other_voters = connection.execute(
                """
                SELECT id, face_image_path
                FROM voters
                WHERE id != ?
                  AND is_active = 1
                ORDER BY id ASC
                """,
                (row["voter_id"],)
            ).fetchall()

            for other in other_voters:
                other_path = _profile_update_photo_path(
                    other["face_image_path"]
                )

                if not other_path:
                    connection.rollback()
                    flash("Another active voter's photo could not be verified. Manual review is required; request not accepted.", "error")
                    return redirect(url_for("admin.profile_update_requests"))

                other_image = load_image(other_path)

                if other_image is None:
                    connection.rollback()
                    flash("Another active voter's photo could not be loaded. Manual review is required; request not accepted.", "error")
                    return redirect(url_for("admin.profile_update_requests"))

                other_score, other_error = compare_faces(
                    other_image,
                    requested_image
                )

                if other_score is None:
                    connection.rollback()
                    flash("Duplicate-face verification could not be completed. Request not accepted.", "error")
                    return redirect(url_for("admin.profile_update_requests"))

                if other_score >= PROFILE_UPDATE_FACE_THRESHOLD:
                    connection.rollback()
                    flash("Possible duplicate face detected against another active voter. Do not accept this request until the conflict is resolved.", "error")
                    return redirect(url_for("admin.profile_update_requests"))

            new_photo = requested_photo_path

        connection.execute(
            """
            INSERT INTO voter_profile_update_history (
                request_id,
                voter_id,
                old_full_name,
                old_face_image_path,
                old_face_data,
                new_full_name,
                new_face_image_path,
                new_face_data,
                changed_by
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row["id"],
                row["voter_id"],
                old_name,
                old_photo,
                old_face_data,
                new_name,
                new_photo,
                new_face_data,
                current_user.id
            )
        )

        connection.execute(
            """
            UPDATE voters
            SET full_name = ?,
                face_image_path = ?
            WHERE id = ? AND is_active = 1
            """,
            (new_name, new_photo, row["voter_id"])
        )

        connection.execute(
            """
            UPDATE voter_profile_update_requests
            SET status = 'accepted',
                reviewed_at = CURRENT_TIMESTAMP,
                reviewed_by = ?
            WHERE id = ? AND status = 'checking_approved'
            """,
            (current_user.id, request_id)
        )

        connection.execute(
            """
            INSERT INTO audit_logs (admin_id, action, details)
            VALUES (?, ?, ?)
            """,
            (
                current_user.id,
                "ACCEPT_VOTER_PROFILE_UPDATE",
                f"Accepted profile update request ID {request_id}"
            )
        )

        connection.commit()

    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

    flash("Profile update request accepted. Voter profile has been updated.", "success")
    return redirect(url_for("admin.profile_update_requests"))


@admin_bp.route(
    "/profile-updates/<int:request_id>/acknowledge-conflict",
    methods=["POST"]
)
@login_required
def acknowledge_profile_update_conflict(request_id):
    _validate_profile_update_csrf()
    connection = get_connection()

    try:
        connection.execute("BEGIN IMMEDIATE")

        row = connection.execute(
            """
            SELECT id, status, face_conflict,
                   face_conflict_acknowledged_at
            FROM voter_profile_update_requests
            WHERE id = ?
            """,
            (request_id,)
        ).fetchone()

        if (
            not row
            or row["status"] not in ("pending_check", "checking_approved")
            or not row["face_conflict"]
        ):
            connection.rollback()
            flash("This conflict warning is no longer available.", "warning")
            return redirect(url_for("admin.profile_update_requests"))

        if row["face_conflict_acknowledged_at"]:
            connection.rollback()
            flash("This conflict has already been acknowledged.", "info")
            return redirect(url_for("admin.profile_update_requests"))

        connection.execute(
            """
            UPDATE voter_profile_update_requests
            SET face_conflict_acknowledged_by = ?,
                face_conflict_acknowledged_at = CURRENT_TIMESTAMP
            WHERE id = ?
              AND face_conflict = 1
              AND face_conflict_acknowledged_at IS NULL
            """,
            (current_user.id, request_id)
        )

        connection.execute(
            """
            INSERT INTO audit_logs (admin_id, action, details)
            VALUES (?, ?, ?)
            """,
            (
                current_user.id,
                "ACKNOWLEDGE_PROFILE_UPDATE_FACE_CONFLICT",
                f"Acknowledged possible face conflict for request ID {request_id}"
            )
        )

        connection.commit()

    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

    flash(
        "Conflict warning acknowledged. Verification checks are still required.",
        "success"
    )
    return redirect(url_for("admin.profile_update_requests"))


@admin_bp.route(
    "/profile-updates/<int:request_id>/reject",
    methods=["POST"]
)
@login_required
def reject_profile_update_request(request_id):
    _validate_profile_update_csrf()
    connection = get_connection()

    try:
        connection.execute("BEGIN IMMEDIATE")

        row = connection.execute(
            """
            SELECT id, status
            FROM voter_profile_update_requests
            WHERE id = ?
            """,
            (request_id,)
        ).fetchone()

        if not row or row["status"] not in (
            "pending_check",
            "checking_approved"
        ):
            connection.rollback()
            flash("This request is no longer available for rejection.", "warning")
            return redirect(url_for("admin.profile_update_requests"))

        connection.execute(
            """
            UPDATE voter_profile_update_requests
            SET status = 'rejected',
                reviewed_at = CURRENT_TIMESTAMP,
                reviewed_by = ?
            WHERE id = ?
              AND status IN ('pending_check', 'checking_approved')
            """,
            (current_user.id, request_id)
        )

        connection.execute(
            """
            INSERT INTO audit_logs (admin_id, action, details)
            VALUES (?, ?, ?)
            """,
            (
                current_user.id,
                "REJECT_VOTER_PROFILE_UPDATE",
                f"Rejected profile update request ID {request_id}"
            )
        )

        connection.commit()

    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

    flash("Profile update request rejected. Existing voter profile was not changed.", "success")
    return redirect(url_for("admin.profile_update_requests"))



# =====================================
# ADMIN RESULTS AND LIVE MONITORING
# =====================================

@admin_bp.route("/results")
@login_required
def results():
    connection = get_connection()

    try:
        csrf_token = secrets.token_urlsafe(32)
        session["admin_results_csrf"] = csrf_token

        elections = connection.execute(
            """
            SELECT
                id,
                election_name,
                description,
                status,
                public_results_published,
                created_at,
                (
                    SELECT COUNT(*)
                    FROM candidates
                    WHERE candidates.election_id = elections.id
                ) AS candidate_count
            FROM elections
            ORDER BY id DESC
            """
        ).fetchall()

        return render_template(
            "admin/results.html",
            elections=elections,
            username=current_user.username,
            csrf_token=csrf_token,
            detail_view=False
        )
    finally:
        connection.close()


@admin_bp.route("/results/<int:election_id>")
@login_required
def results_detail(election_id):
    connection = get_connection()

    try:
        csrf_token = secrets.token_urlsafe(32)
        session["admin_results_csrf"] = csrf_token

        election = connection.execute(
            """
            SELECT
                id,
                election_name,
                description,
                status,
                public_results_published,
                created_at,
                (
                    SELECT COUNT(*)
                    FROM candidates
                    WHERE candidates.election_id = elections.id
                ) AS candidate_count
            FROM elections
            WHERE id = ?
            """,
            (election_id,)
        ).fetchone()

        if not election:
            abort(404)

        return render_template(
            "admin/results.html",
            elections=[election],
            username=current_user.username,
            csrf_token=csrf_token,
            detail_view=True
        )
    finally:
        connection.close()


@admin_bp.route("/results/<int:election_id>/live")
@login_required
def live_results(election_id):
    connection = get_connection()

    try:
        election = connection.execute(
            """
            SELECT id, election_name, status,
                   public_results_published
            FROM elections
            WHERE id = ?
            """,
            (election_id,)
        ).fetchone()

        if not election:
            abort(404)

        candidates = connection.execute(
            """
            SELECT
                c.id,
                c.candidate_name,
                c.party_name,
                COUNT(b.id) AS vote_count
            FROM candidates AS c
            LEFT JOIN ballots AS b
                ON b.candidate_id = c.id
                AND b.election_id = c.election_id
            WHERE c.election_id = ?
            GROUP BY c.id, c.candidate_name, c.party_name
            ORDER BY vote_count DESC, c.candidate_name ASC
            """,
            (election_id,)
        ).fetchall()

        party_totals = connection.execute(
            """
            SELECT
                c.party_name,
                COUNT(b.id) AS vote_count
            FROM candidates AS c
            LEFT JOIN ballots AS b
                ON b.candidate_id = c.id
                AND b.election_id = c.election_id
            WHERE c.election_id = ?
            GROUP BY c.party_name
            ORDER BY vote_count DESC, c.party_name ASC
            """,
            (election_id,)
        ).fetchall()

        total_votes = sum(
            candidate["vote_count"] for candidate in candidates
        )

        winner = None
        is_tie = False

        if election["status"] == "stopped" and total_votes > 0:
            highest_votes = max(
                candidate["vote_count"] for candidate in candidates
            )

            leaders = [
                candidate for candidate in candidates
                if candidate["vote_count"] == highest_votes
            ]

            if len(leaders) == 1:
                winner = leaders[0]["candidate_name"]
            else:
                is_tie = True

        return jsonify({
            "election_id": election["id"],
            "election_name": election["election_name"],
            "status": election["status"],
            "is_final": election["status"] == "stopped",
            "total_votes": total_votes,
            "candidates": [
                {
                    "id": candidate["id"],
                    "name": candidate["candidate_name"],
                    "party": candidate["party_name"],
                    "votes": candidate["vote_count"]
                }
                for candidate in candidates
            ],
            "party_totals": [
                {
                    "party": party["party_name"],
                    "votes": party["vote_count"]
                }
                for party in party_totals
            ],
            "winner": winner,
            "is_tie": is_tie
        })

    finally:
        connection.close()


@admin_bp.route("/results/<int:election_id>/publish", methods=["POST"])
@login_required
def publish_results(election_id):
    submitted_token = request.headers.get("X-CSRF-Token", "")
    saved_token = session.get("admin_results_csrf", "")

    if not saved_token or not secrets.compare_digest(
        submitted_token,
        saved_token
    ):
        return jsonify({
            "success": False,
            "message": "Invalid or expired security token. Refresh the page."
        }), 400

    connection = get_connection()

    try:
        connection.execute("BEGIN IMMEDIATE")

        election = connection.execute(
            """
            SELECT
                id,
                election_name,
                status,
                public_results_published,
                (
                    SELECT COUNT(*)
                    FROM candidates
                    WHERE candidates.election_id = elections.id
                ) AS candidate_count
            FROM elections
            WHERE id = ?
            """,
            (election_id,)
        ).fetchone()

        if not election:
            connection.rollback()
            abort(404)

        if election["candidate_count"] == 0:
            connection.rollback()
            return jsonify({
                "success": False,
                "message": "Cannot publish results: this election has no candidates."
            }), 400

        if election["status"] != "stopped":
            connection.rollback()
            abort(400, description="Only stopped elections can be published.")

        if election["public_results_published"]:
            connection.rollback()
            abort(400, description="Results are already published.")

        connection.execute(
            """
            UPDATE elections
            SET public_results_published = 1
            WHERE id = ?
            """,
            (election_id,)
        )

        connection.execute(
            """
            INSERT INTO audit_logs (admin_id, action, details)
            VALUES (?, ?, ?)
            """,
            (
                current_user.id,
                "PUBLISH_ELECTION_RESULTS",
                f"Published results for election ID {election_id}: "
                f"{election['election_name']}"
            )
        )

        connection.commit()

        return jsonify({
            "success": True,
            "message": "Election results published successfully."
        })

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()

@admin_bp.route("/results/<int:election_id>/hide", methods=["POST"])
@login_required
def hide_public_results(election_id):
    submitted_token = request.headers.get("X-CSRF-Token", "")
    saved_token = session.get("admin_results_csrf", "")

    if not saved_token or not secrets.compare_digest(
        submitted_token,
        saved_token
    ):
        return jsonify({
            "success": False,
            "message": "Invalid or expired security token. Refresh the page."
        }), 400

    connection = get_connection()

    try:
        connection.execute("BEGIN IMMEDIATE")

        election = connection.execute(
            """
            SELECT id, election_name, status, public_results_published
            FROM elections
            WHERE id = ?
            """,
            (election_id,)
        ).fetchone()

        if not election:
            connection.rollback()
            abort(404)

        if election["status"] != "stopped":
            connection.rollback()
            return jsonify({
                "success": False,
                "message": "Only stopped elections can be hidden from the public page."
            }), 400

        if not election["public_results_published"]:
            connection.rollback()
            return jsonify({
                "success": False,
                "message": "These results are not currently published."
            }), 400

        connection.execute(
            """
            UPDATE elections
            SET public_results_published = 0
            WHERE id = ?
            """,
            (election_id,)
        )

        connection.execute(
            """
            INSERT INTO audit_logs (admin_id, action, details)
            VALUES (?, ?, ?)
            """,
            (
                current_user.id,
                "HIDE_PUBLIC_ELECTION_RESULTS",
                f"Hidden public results for election ID {election_id}: "
                f"{election['election_name']}"
            )
        )

        connection.commit()

        return jsonify({
            "success": True,
            "message": "Election results hidden from the public page."
        })

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()



@admin_bp.route("/registrations/<int:request_id>/approve", methods=["POST"])
@login_required
def approve_registration(request_id):
    from flask import flash, redirect, url_for

    submitted_token = request.form.get("csrf_token", "")
    saved_token = session.get("admin_registration_csrf", "")

    if not saved_token or not secrets.compare_digest(
        submitted_token, saved_token
    ):
        abort(400, description="Invalid or expired security token.")

    connection = get_connection()

    try:
        connection.execute("BEGIN IMMEDIATE")

        registration = connection.execute(
            """
            SELECT id, full_name, face_image_path
            FROM voter_registration_requests
            WHERE id = ? AND status = 'pending'
            """,
            (request_id,)
        ).fetchone()

        if not registration:
            connection.rollback()
            abort(404, description="Pending registration not found.")

        voter_id = None

        for _ in range(10):
            candidate_id = "VTR-" + secrets.token_hex(4).upper()
            exists = connection.execute(
                "SELECT 1 FROM voters WHERE voter_id = ?",
                (candidate_id,)
            ).fetchone()

            if not exists:
                voter_id = candidate_id
                break

        if not voter_id:
            raise RuntimeError("Could not generate a unique demo voter ID.")

        connection.execute(
            """
            INSERT INTO voters (voter_id, full_name, face_image_path)
            VALUES (?, ?, ?)
            """,
            (
                voter_id,
                registration["full_name"],
                registration["face_image_path"]
            )
        )

        connection.execute(
            """
            UPDATE voter_registration_requests
            SET status = 'approved',
                reviewed_at = CURRENT_TIMESTAMP,
                reviewed_by = ?
            WHERE id = ? AND status = 'pending'
            """,
            (current_user.id, request_id)
        )

        connection.execute(
            """
            INSERT INTO audit_logs (admin_id, action, details)
            VALUES (?, ?, ?)
            """,
            (
                current_user.id,
                "APPROVE_VOTER_REGISTRATION",
                f"Approved request ID {request_id}; demo voter ID {voter_id}"
            )
        )

        connection.commit()

    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

    flash(f"Registration approved. Demo Voter ID: {voter_id}", "success")
    return redirect(url_for("admin.pending_registrations"))


@admin_bp.route("/registrations/<int:request_id>/reject", methods=["POST"])
@login_required
def reject_registration(request_id):
    from flask import flash, redirect, url_for

    submitted_token = request.form.get("csrf_token", "")
    saved_token = session.get("admin_registration_csrf", "")

    if not saved_token or not secrets.compare_digest(
        submitted_token, saved_token
    ):
        abort(400, description="Invalid or expired security token.")

    connection = get_connection()

    try:
        connection.execute("BEGIN IMMEDIATE")

        registration = connection.execute(
            """
            SELECT id
            FROM voter_registration_requests
            WHERE id = ? AND status = 'pending'
            """,
            (request_id,)
        ).fetchone()

        if not registration:
            connection.rollback()
            abort(404, description="Pending registration not found.")

        connection.execute(
            """
            UPDATE voter_registration_requests
            SET status = 'rejected',
                reviewed_at = CURRENT_TIMESTAMP,
                reviewed_by = ?
            WHERE id = ? AND status = 'pending'
            """,
            (current_user.id, request_id)
        )

        connection.execute(
            """
            INSERT INTO audit_logs (admin_id, action, details)
            VALUES (?, ?, ?)
            """,
            (
                current_user.id,
                "REJECT_VOTER_REGISTRATION",
                f"Rejected request ID {request_id}"
            )
        )

        connection.commit()

    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

    flash("Registration request rejected.", "success")
    return redirect(url_for("admin.pending_registrations"))
