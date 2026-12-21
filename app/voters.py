
import os
import re
import math
import uuid
import secrets
import sqlite3
import threading

import cv2
import numpy as np

from flask import (
    Blueprint,
    render_template,
    request,
    redirect,
    url_for,
    flash,
    abort,
    send_file,
    jsonify,
    session
)

from flask_login import login_required, current_user

from database import get_connection


voter_bp = Blueprint("voters", __name__, url_prefix="/admin/voters")

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

UPLOAD_FOLDER = os.path.join(BASE_DIR, "uploads", "voter_photos")

MODEL_PATH = os.path.join(
    BASE_DIR,
    "models",
    "face_detection_yunet_2023mar.onnx"
)

MAX_PHOTO_SIZE = 5 * 1024 * 1024

ALLOWED_ENTRIES = [2, 3, 5, 10, 20, 50]

# Face detector is loaded only once.
face_detector = None
face_detector_lock = threading.Lock()


# ==========================================
# LOAD FACE DETECTOR
# ==========================================

def get_face_detector():

    global face_detector

    with face_detector_lock:

        if face_detector is None:

            if not os.path.isfile(MODEL_PATH):
                raise RuntimeError("YuNet face detection model is missing.")

            face_detector = cv2.FaceDetectorYN_create(
                MODEL_PATH,
                "",
                (320, 320),
                0.6,
                0.3,
                5000
            )

    return face_detector


# ==========================================
# DETECT AND CHECK FACE QUALITY
# ==========================================

def check_face_quality(image):

    height, width = image.shape[:2]

    detector = get_face_detector()

    with face_detector_lock:

        detector.setInputSize((width, height))
        _, faces = detector.detect(image)

    if faces is None or len(faces) == 0:
        return False, "No face detected. Keep your face clearly visible.", None

    if len(faces) > 1:
        return False, "Only one person's face should be visible.", None

    face = faces[0]

    x, y, face_width, face_height = [
        int(round(value)) for value in face[:4]
    ]

    # Face should not be cut off by image boundaries.
    margin_x = int(width * 0.02)
    margin_y = int(height * 0.02)

    if (
        x < margin_x
        or y < margin_y
        or x + face_width > width - margin_x
        or y + face_height > height - margin_y
    ):
        return False, "Move your face slightly away from the image edges.", None

    width_ratio = face_width / width
    height_ratio = face_height / height

    # Reject faces that are too small or excessively zoomed.
    if width_ratio < 0.08 or height_ratio < 0.10:
        return False, "Move a little closer to the camera.", None

    if width_ratio > 0.72 or height_ratio > 0.82:
        return False, "Move a little away from the camera.", None

    center_x = (x + face_width / 2) / width
    center_y = (y + face_height / 2) / height

    if not (0.15 <= center_x <= 0.85):
        return False, "Keep your face near the center.", None

    if not (0.15 <= center_y <= 0.85):
        return False, "Keep your face near the center.", None

    return True, "Face detected. You can capture the photo.", [
        x, y, face_width, face_height
    ]


# ==========================================
# ADMIN LIVE FACE DETECTION API
# ==========================================

@voter_bp.route("/admin-detect-face", methods=["POST"])
@login_required
def admin_detect_face():

    submitted_token = request.headers.get("X-CSRF-Token", "")
    saved_token = session.get("admin_voter_csrf", "")

    if not saved_token or not secrets.compare_digest(
        submitted_token, saved_token
    ):
        return jsonify({
            "success": False,
            "message": "Security token expired. Refresh the page."
        }), 400

    frame_file = request.files.get("frame")

    if not frame_file:
        return jsonify({
            "success": False,
            "message": "Camera frame not received."
        }), 400

    frame_data = frame_file.read(2 * 1024 * 1024 + 1)

    if not frame_data or len(frame_data) > 2 * 1024 * 1024:
        return jsonify({
            "success": False,
            "message": "Invalid camera frame."
        }), 400

    image_array = np.frombuffer(frame_data, dtype=np.uint8)
    image = cv2.imdecode(image_array, cv2.IMREAD_COLOR)

    if image is None:
        return jsonify({
            "success": False,
            "message": "Could not read camera frame."
        }), 400

    try:
        valid, message, face_box = check_face_quality(image)

        return jsonify({
            "success": valid,
            "message": message,
            "face_box": face_box,
            "frame_width": image.shape[1],
            "frame_height": image.shape[0]
        })

    except Exception:
        return jsonify({
            "success": False,
            "message": "Face detection is temporarily unavailable."
        }), 500


# ==========================================
# LIVE FACE DETECTION API
# ==========================================

@voter_bp.route("/detect-face", methods=["POST"])
def detect_face():

    # Authenticate using the existing custom voter session.
    if (
        not session.get("voter_verified")
        or not session.get("pending_voter_id")
    ):
        return jsonify({
            "success": False,
            "message": "Voter authentication required."
        }), 401

    # Validate the Update Profile page's CSRF token.
    submitted_token = request.headers.get("X-CSRF-Token", "")
    saved_token = session.get("voter_profile_update_csrf", "")

    if not saved_token or not secrets.compare_digest(
        submitted_token, saved_token
    ):
        return jsonify({
            "success": False,
            "message": "Security token expired. Refresh the page."
        }), 400

    frame_file = request.files.get("frame")

    if not frame_file:
        return jsonify({
            "success": False,
            "message": "Camera frame not received."
        }), 400

    frame_data = frame_file.read(2 * 1024 * 1024 + 1)

    if not frame_data or len(frame_data) > 2 * 1024 * 1024:
        return jsonify({
            "success": False,
            "message": "Invalid camera frame."
        }), 400

    image_array = np.frombuffer(frame_data, dtype=np.uint8)
    image = cv2.imdecode(image_array, cv2.IMREAD_COLOR)

    if image is None:
        return jsonify({
            "success": False,
            "message": "Could not read camera frame."
        }), 400

    try:

        valid, message, face_box = check_face_quality(image)

        return jsonify({
            "success": valid,
            "message": message,
            "face_box": face_box,
            "frame_width": image.shape[1],
            "frame_height": image.shape[0]
        })

    except Exception:
        return jsonify({
            "success": False,
            "message": "Face detection is temporarily unavailable."
        }), 500


# ==========================================
# SAVE VOTER PHOTO
# ==========================================

def save_voter_photo(photo):

    if not photo or not photo.filename:
        raise ValueError("Please select a photo.")

    photo_data = photo.read(MAX_PHOTO_SIZE + 1)

    if not photo_data:
        raise ValueError("The selected photo is empty.")

    if len(photo_data) > MAX_PHOTO_SIZE:
        raise ValueError("Photo size must be less than 5 MB.")

    image_array = np.frombuffer(photo_data, dtype=np.uint8)
    image = cv2.imdecode(image_array, cv2.IMREAD_COLOR)

    if image is None:
        raise ValueError("Selected file is not a valid image.")

    try:
        valid, message, _ = check_face_quality(image)
    except Exception:
        raise ValueError(
            "Face detection is unavailable. Please contact the administrator."
        )

    if not valid:
        raise ValueError(message)

    os.makedirs(UPLOAD_FOLDER, exist_ok=True)

    filename = str(uuid.uuid4()) + ".jpg"
    image_path = os.path.join(UPLOAD_FOLDER, filename)

    saved = cv2.imwrite(image_path, image)

    if not saved:
        raise ValueError("Photo could not be saved.")

    return image_path


# ==========================================
# REMOVE PHOTO FILE
# ==========================================

def remove_photo_file(image_path):

    if not image_path:
        return

    try:
        safe_path = os.path.realpath(image_path)
        upload_path = os.path.realpath(UPLOAD_FOLDER)

        if os.path.commonpath([upload_path, safe_path]) != upload_path:
            return

        if os.path.isfile(safe_path):
            os.remove(safe_path)

    except (OSError, ValueError):
        pass


def photo_path_is_referenced(connection, image_path):
    """Return True if any remaining database record references this photo."""
    if not image_path:
        return True

    try:
        target = os.path.realpath(image_path)
        columns = (
            ("voters", "face_image_path"),
            ("voter_profile_update_requests", "requested_face_image_path"),
            ("voter_profile_update_history", "old_face_image_path"),
            ("voter_profile_update_history", "new_face_image_path"),
            ("voter_registration_requests", "face_image_path"),
        )

        for table, column in columns:
            rows = connection.execute(
                f"SELECT {column} FROM {table} WHERE {column} IS NOT NULL"
            ).fetchall()

            for row in rows:
                if os.path.realpath(row[0]) == target:
                    return True

        return False
    except (sqlite3.Error, OSError, TypeError, ValueError):
        # If reference checking fails, preserve the photo.
        return True


# ==========================================
# VOTER LIST AND REGISTRATION
# ==========================================

@voter_bp.route("/", methods=["GET", "POST"])
@login_required
def voter_list():

    if not session.get("admin_voter_csrf"):
        session["admin_voter_csrf"] = secrets.token_urlsafe(32)

    if request.method == "POST":
        submitted_token = request.form.get("csrf_token", "")
        saved_token = session.get("admin_voter_csrf", "")

        if not saved_token or not secrets.compare_digest(submitted_token, saved_token):
            abort(400)

        full_name = request.form.get("full_name", "").strip()
        consent = request.form.get("photo_consent")
        photo = request.files.get("face_photo")

        if not full_name:
            flash("Please enter the voter's name.", "error")
            return redirect(url_for("voters.voter_list"))

        if len(full_name) > 100:
            flash("Name cannot be longer than 100 characters.", "error")
            return redirect(url_for("voters.voter_list"))

        if not re.fullmatch(r"[A-Za-z ]+", full_name):
            flash("Voter name can contain only English letters and spaces.", "error")
            return redirect(url_for("voters.voter_list"))

        if not consent:
            flash("Photo consent is required.", "error")
            return redirect(url_for("voters.voter_list"))

        try:
            image_path = save_voter_photo(photo)

        except ValueError as error:
            flash(str(error), "error")
            return redirect(url_for("voters.voter_list"))

        # Check the captured photo against existing voter photos.
        try:
            from app.public_registration import check_duplicate_approved_voter

            duplicate, duplicate_message = check_duplicate_approved_voter(
                image_path
            )

            if duplicate is True:
                remove_photo_file(image_path)
                flash(
                    "This face is already registered. Duplicate registration blocked.",
                    "error"
                )
                return redirect(url_for("voters.voter_list"))

            if duplicate is None:
                remove_photo_file(image_path)
                flash(
                    duplicate_message or
                    "Face comparison could not be completed. Registration blocked.",
                    "error"
                )
                return redirect(url_for("voters.voter_list"))

        except Exception:
            remove_photo_file(image_path)
            flash(
                "Face comparison is temporarily unavailable. Registration blocked.",
                "error"
            )
            return redirect(url_for("voters.voter_list"))

        connection = get_connection()

        try:
            voter_id = "VTR-" + secrets.token_hex(4).upper()

            connection.execute(
                """
                INSERT INTO voters
                (voter_id, full_name, face_image_path)
                VALUES (?, ?, ?)
                """,
                (voter_id, full_name, image_path)
            )

            connection.commit()

            flash(
                f"Voter registered successfully! Voter ID: {voter_id}",
                "success"
            )

        except sqlite3.Error:

            connection.rollback()
            remove_photo_file(image_path)

            flash(
                "Voter registration failed. Please try again.",
                "error"
            )

        finally:
            connection.close()

        return redirect(url_for("voters.voter_list"))

    # ======================================
    # PAGINATION
    # ======================================

    per_page = request.args.get("per_page", 2, type=int)

    if per_page not in ALLOWED_ENTRIES:
        per_page = 10

    page = max(request.args.get("page", 1, type=int), 1)

    connection = get_connection()

    search_query = request.args.get("q", "").strip()[:100]

    where_clause = "WHERE is_active = 1"
    search_params = []

    if search_query:
        where_clause += """
            AND (
                full_name LIKE ? COLLATE NOCASE
                OR voter_id LIKE ? COLLATE NOCASE
            )
        """
        search_pattern = f"%{search_query}%"
        search_params = [search_pattern, search_pattern]

    total_voters = connection.execute(
        f"SELECT COUNT(*) AS total FROM voters {where_clause}",
        search_params
    ).fetchone()["total"]

    total_pages = max(1, math.ceil(total_voters / per_page))

    page = min(page, total_pages)

    offset = (page - 1) * per_page

    # ======================================
    # RECENT 3 VOTERS
    # ======================================

    recent_voters = connection.execute(
        """
        SELECT
            id,
            voter_id,
            full_name,
            face_image_path,
            created_at
        FROM voters
        WHERE is_active = 1
        ORDER BY id DESC
        LIMIT 3
        """
    ).fetchall()

    # ======================================
    # ALL VOTERS
    # ======================================

    voters = connection.execute(
        f"""
        SELECT
            id,
            voter_id,
            full_name,
            face_image_path,
            created_at
        FROM voters
        {where_clause}
        ORDER BY id DESC
        LIMIT ? OFFSET ?
        """,
        (*search_params, per_page, offset)
    ).fetchall()

    archived_search_query = request.args.get(
        "archived_q", ""
    ).strip()[:100]

    archived_where = "WHERE is_active = 0"
    archived_params = []

    if archived_search_query:
        archived_where += """
            AND (
                full_name LIKE ? COLLATE NOCASE
                OR voter_id LIKE ? COLLATE NOCASE
            )
        """
        archived_pattern = f"%{archived_search_query}%"
        archived_params = [
            archived_pattern,
            archived_pattern
        ]

    archived_voters = connection.execute(
        f"""
        SELECT id, voter_id, full_name, face_image_path,
               created_at, archived_at
        FROM voters
        {archived_where}
        ORDER BY archived_at DESC, id DESC
        """,
        archived_params
    ).fetchall()

    connection.close()

    return render_template(
        "admin/voters.html",
        recent_voters=recent_voters,
        voters=voters,
        archived_voters=archived_voters,
        archived_search_query=archived_search_query,
        total_voters=total_voters,
        page=page,
        total_pages=total_pages,
        per_page=per_page,
        search_query=search_query,
        allowed_entries=ALLOWED_ENTRIES,
        csrf_token=session["admin_voter_csrf"]
    )


@voter_bp.route("/suggestions", methods=["GET"])
@login_required
def voter_suggestions():
    query = request.args.get("q", "").strip()[:100]
    scope = request.args.get("scope", "active").strip().lower()
    active_flag = 0 if scope == "archived" else 1

    if len(query) < 2:
        return jsonify([])

    connection = get_connection()

    try:
        pattern = query + "%"

        rows = connection.execute(
            """
            SELECT voter_id, full_name
            FROM voters
            WHERE is_active = ?
              AND (
                  full_name LIKE ? COLLATE NOCASE
                  OR voter_id LIKE ? COLLATE NOCASE
              )
            ORDER BY full_name COLLATE NOCASE
            LIMIT 8
            """,
            (active_flag, pattern, pattern)
        ).fetchall()

        return jsonify([
            {
                "voter_id": row["voter_id"],
                "full_name": row["full_name"]
            }
            for row in rows
        ])

    finally:
        connection.close()


# ==========================================
# VOTER PROFILE
# ==========================================

@voter_bp.route("/profile/<int:voter_id>")
@login_required
def voter_profile(voter_id):

    if not session.get("admin_voter_csrf"):
        session["admin_voter_csrf"] = secrets.token_urlsafe(32)

    connection = get_connection()

    try:
        voter = connection.execute(
            """
            SELECT
                id,
                voter_id,
                full_name,
                face_image_path,
                created_at
            FROM voters
            WHERE id = ? AND is_active = 1
            """,
            (voter_id,)
        ).fetchone()

    finally:
        connection.close()

    if not voter:
        abort(404)

    return render_template(
        "admin/voter_profile.html",
        voter=voter,
        csrf_token=session["admin_voter_csrf"]
    )


# ==========================================
# EDIT VOTER
# ==========================================

@voter_bp.route("/edit/<int:voter_id>", methods=["GET", "POST"])
@login_required
def edit_voter(voter_id):

    if not session.get("admin_voter_csrf"):
        session["admin_voter_csrf"] = secrets.token_urlsafe(32)

    if request.method == "POST":
        submitted_token = request.form.get("csrf_token", "")
        saved_token = session.get("admin_voter_csrf", "")

        if not saved_token or not secrets.compare_digest(submitted_token, saved_token):
            abort(400)

    connection = get_connection()

    voter = connection.execute(
        """
        SELECT
            id,
            voter_id,
            full_name,
            face_image_path,
            created_at
        FROM voters
        WHERE id = ?
        """,
        (voter_id,)
    ).fetchone()

    if not voter:
        connection.close()
        abort(404)

    if request.method == "POST":

        full_name = request.form.get("full_name", "").strip()
        consent = request.form.get("photo_consent")
        photo = request.files.get("face_photo")

        if not full_name:
            connection.close()
            flash("Please enter the voter's name.", "error")
            return redirect(
                url_for("voters.edit_voter", voter_id=voter_id)
            )

        if len(full_name) > 100:
            connection.close()
            flash("Name cannot be longer than 100 characters.", "error")
            return redirect(
                url_for("voters.edit_voter", voter_id=voter_id)
            )

        if not re.fullmatch(r"[A-Za-z ]+", full_name):
            connection.close()
            flash("Voter name can contain only English letters and spaces.", "error")
            return redirect(
                url_for("voters.edit_voter", voter_id=voter_id)
            )

        new_image_path = None

        if photo and photo.filename:

            if not consent:
                connection.close()
                flash(
                    "Photo consent is required to replace the photo.",
                    "error"
                )
                return redirect(
                    url_for("voters.edit_voter", voter_id=voter_id)
                )

            try:
                new_image_path = save_voter_photo(photo)

            except ValueError as error:
                connection.close()
                flash(str(error), "error")
                return redirect(
                    url_for("voters.edit_voter", voter_id=voter_id)
                )

        try:

            if new_image_path:

                connection.execute(
                    """
                    UPDATE voters
                    SET full_name = ?, face_image_path = ?
                    WHERE id = ?
                    """,
                    (full_name, new_image_path, voter_id)
                )

            else:

                connection.execute(
                    """
                    UPDATE voters
                    SET full_name = ?
                    WHERE id = ?
                    """,
                    (full_name, voter_id)
                )

            connection.commit()
            connection.close()

            if new_image_path:
                remove_photo_file(voter["face_image_path"])

            flash(
                "Voter details updated successfully.",
                "success"
            )

            return redirect(url_for("voters.voter_list"))

        except sqlite3.Error:

            connection.rollback()
            connection.close()

            if new_image_path:
                remove_photo_file(new_image_path)

            flash(
                "Voter details could not be updated.",
                "error"
            )

            return redirect(
                url_for("voters.edit_voter", voter_id=voter_id)
            )

    connection.close()

    return render_template(
        "admin/edit_voter.html",
        voter=voter,
        csrf_token=session["admin_voter_csrf"]
    )


# ==========================================
# DELETE VOTER
# ==========================================

@voter_bp.route("/archive/<int:voter_id>", methods=["POST"])
@login_required
def archive_voter(voter_id):
    submitted_token = request.form.get("csrf_token", "")
    saved_token = session.get("admin_voter_csrf", "")

    if not saved_token or not secrets.compare_digest(submitted_token, saved_token):
        abort(400)

    connection = get_connection()
    try:
        result = connection.execute(
            """
            UPDATE voters
            SET is_active = 0,
                archived_at = CURRENT_TIMESTAMP,
                archived_by = ?
            WHERE id = ? AND is_active = 1
            """,
            (current_user.id, voter_id)
        )

        if result.rowcount == 1:
            connection.commit()
            flash("Voter archived. Photo and voting history are preserved.", "success")
        else:
            connection.rollback()
            flash("Active voter not found.", "error")

    except sqlite3.Error:
        connection.rollback()
        flash("Voter could not be archived. No records were deleted.", "error")
    finally:
        connection.close()

    return redirect(url_for("voters.voter_list"))


@voter_bp.route("/restore/<int:voter_id>", methods=["POST"])
@login_required
def restore_voter(voter_id):
    submitted_token = request.form.get("csrf_token", "")
    saved_token = session.get("admin_voter_csrf", "")

    if not saved_token or not secrets.compare_digest(submitted_token, saved_token):
        abort(400)

    connection = get_connection()
    try:
        result = connection.execute(
            """
            UPDATE voters
            SET is_active = 1,
                archived_at = NULL,
                archived_by = NULL
            WHERE id = ? AND is_active = 0
            """,
            (voter_id,)
        )

        if result.rowcount == 1:
            connection.commit()
            flash("Voter restored successfully.", "success")
        else:
            connection.rollback()
            flash("Archived voter not found.", "error")

    except sqlite3.Error:
        connection.rollback()
        flash("Voter could not be restored.", "error")
    finally:
        connection.close()

    return redirect(url_for("voters.voter_list"))




# ==========================================
# PERMANENTLY DELETE VOTER
# ==========================================

@voter_bp.route("/permanently-delete/<int:voter_id>", methods=["POST"])
@login_required
def permanently_delete_voter(voter_id):
    submitted_token = request.form.get("csrf_token", "")
    saved_token = session.get("admin_voter_csrf", "")

    if not saved_token or not secrets.compare_digest(submitted_token, saved_token):
        abort(400)

    connection = get_connection()
    photo_paths = set()

    try:
        connection.execute("BEGIN IMMEDIATE")
        baseline_fk_errors = {
            tuple(row) for row in connection.execute(
                "PRAGMA foreign_key_check"
            ).fetchall()
        }

        voter = connection.execute(
            """
            SELECT id, face_image_path
            FROM voters
            WHERE id = ?
            """,
            (voter_id,)
        ).fetchone()

        if not voter:
            connection.rollback()
            flash("Voter not found. No records were deleted.", "error")
            return redirect(url_for("voters.voter_list"))

        if voter["face_image_path"]:
            photo_paths.add(voter["face_image_path"])

        update_requests = connection.execute(
            """
            SELECT reference_number, requested_face_image_path
            FROM voter_profile_update_requests
            WHERE voter_id = ?
            """,
            (voter_id,)
        ).fetchall()

        for row in update_requests:
            if row["requested_face_image_path"]:
                photo_paths.add(row["requested_face_image_path"])

            connection.execute(
                """
                INSERT OR IGNORE INTO deleted_voter_update_references
                    (reference_number)
                VALUES (?)
                """,
                (row["reference_number"],)
            )

        history = connection.execute(
            """
            SELECT old_face_image_path, new_face_image_path
            FROM voter_profile_update_history
            WHERE voter_id = ?
            """,
            (voter_id,)
        ).fetchall()

        for row in history:
            if row["old_face_image_path"]:
                photo_paths.add(row["old_face_image_path"])
            if row["new_face_image_path"]:
                photo_paths.add(row["new_face_image_path"])

        connection.execute(
            "DELETE FROM voter_profile_update_history WHERE voter_id = ?",
            (voter_id,)
        )

        connection.execute(
            "DELETE FROM voter_profile_update_requests WHERE voter_id = ?",
            (voter_id,)
        )

        connection.execute(
            "DELETE FROM voter_participation WHERE voter_id = ?",
            (voter_id,)
        )

        result = connection.execute(
            "DELETE FROM voters WHERE id = ?",
            (voter_id,)
        )

        if result.rowcount != 1:
            raise sqlite3.IntegrityError("Voter deletion did not complete.")

        final_fk_errors = {
            tuple(row) for row in connection.execute(
                "PRAGMA foreign_key_check"
            ).fetchall()
        }
        new_fk_errors = final_fk_errors - baseline_fk_errors
        if new_fk_errors:
            raise sqlite3.IntegrityError(
                "Permanent deletion introduced a foreign-key violation."
            )

        connection.execute(
            """
            INSERT INTO audit_logs (admin_id, action, details)
            VALUES (?, ?, ?)
            """,
            (
                current_user.id,
                "PERMANENTLY_DELETE_VOTER",
                "Voter profile and linked identity metadata permanently deleted; "
                "anonymous ballots retained."
            )
        )

        connection.commit()

        # Remove only files inside the upload folder that have no remaining
        # references in any known photo-path column.
        for image_path in photo_paths:
            if not photo_path_is_referenced(connection, image_path):
                remove_photo_file(image_path)

        flash(
            "Voter profile permanently deleted. Anonymous ballot records were preserved.",
            "success"
        )

    except (sqlite3.Error, OSError):
        connection.rollback()
        flash("Permanent deletion failed. Please check the database and try again.", "error")

    finally:
        connection.close()

    return redirect(url_for("voters.voter_list"))


# ==========================================
# DISPLAY VOTER PHOTO
# ==========================================

@voter_bp.route("/photo/<int:voter_id>")
@login_required
def voter_photo(voter_id):

    connection = get_connection()

    voter = connection.execute(
        """
        SELECT face_image_path
        FROM voters
        WHERE id = ?
        """,
        (voter_id,)
    ).fetchone()

    connection.close()

    if not voter or not voter["face_image_path"]:
        abort(404)

    photo_path = os.path.realpath(voter["face_image_path"])
    upload_path = os.path.realpath(UPLOAD_FOLDER)

    try:

        if os.path.commonpath([upload_path, photo_path]) != upload_path:
            abort(403)

    except ValueError:
        abort(403)

    if not os.path.isfile(photo_path):
        abort(404)

    return send_file(
        photo_path,
        mimetype="image/jpeg"
    )
