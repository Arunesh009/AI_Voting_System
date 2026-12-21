import re
import secrets
import sqlite3
import os

import cv2
import numpy as np

from flask import Blueprint, render_template, request, redirect, url_for, flash, session, jsonify

from database import get_connection
from app.voters import save_voter_photo, remove_photo_file, check_face_quality
from face_engine import load_image, compare_faces


# Preliminary demo threshold; not scientifically validated.
PUBLIC_DUPLICATE_FACE_THRESHOLD = 0.45

public_registration_bp = Blueprint(
    "public_registration",
    __name__,
    url_prefix="/voter-registration"
)


def check_duplicate_approved_voter(new_image_path):
    """
    Compare a new registration photo against approved voter photos.

    Returns:
        (True, None): Duplicate found.
        (False, None): No duplicate found.
        (None, message): Comparison could not be completed safely.
    """

    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    upload_dir = os.path.realpath(
        os.path.join(base_dir, "uploads", "voter_photos")
    )

    try:
        new_real_path = os.path.realpath(new_image_path)

        if os.path.commonpath([upload_dir, new_real_path]) != upload_dir:
            return None, "Registration photo path is invalid."

        new_image = load_image(new_real_path)

        if new_image is None:
            return None, "Registration photo could not be read."

        connection = get_connection()

        try:
            approved_voters = connection.execute(
                """
                SELECT id, face_image_path
                FROM voters
                WHERE is_active = 1
                ORDER BY id ASC
                """
            ).fetchall()
        finally:
            connection.close()

        for voter in approved_voters:
            existing_path = voter["face_image_path"]

            if not existing_path:
                return None, (
                    "An approved voter photo is unavailable. "
                    "Administrator review is required."
                )

            existing_real_path = os.path.realpath(existing_path)

            if os.path.commonpath(
                [upload_dir, existing_real_path]
            ) != upload_dir:
                return None, "An approved voter photo path is invalid."

            existing_image = load_image(existing_real_path)

            if existing_image is None:
                return None, (
                    "An approved voter photo could not be read. "
                    "Administrator review is required."
                )

            score, error = compare_faces(existing_image, new_image)

            if score is None:
                return None, (
                    "Face comparison is temporarily unavailable. "
                    "Please try again later."
                )

            if score >= PUBLIC_DUPLICATE_FACE_THRESHOLD:
                return True, None

        return False, None

    except (OSError, ValueError, sqlite3.Error):
        return None, (
            "Duplicate checking could not be completed. "
            "Please try again later."
        )

    except Exception:
        return None, (
            "Face comparison is temporarily unavailable. "
            "Please try again later."
        )



def check_public_csrf(submitted_token):
    saved_token = session.get("public_registration_csrf", "")
    return bool(
        saved_token
        and submitted_token
        and secrets.compare_digest(submitted_token, saved_token)
    )


@public_registration_bp.route("/", methods=["GET", "POST"])
def register():
    if request.method == "GET":
        csrf_token = secrets.token_urlsafe(32)
        session["public_registration_csrf"] = csrf_token
        return render_template(
            "voter/public_registration.html",
            csrf_token=csrf_token
        )

    if not check_public_csrf(request.form.get("csrf_token", "")):
        return "Invalid or expired security token. Refresh the page.", 400

    full_name = request.form.get("full_name", "").strip()
    consent = request.form.get("photo_consent")
    photo = request.files.get("face_photo")

    if not full_name or len(full_name) > 100:
        flash("Enter a name of up to 100 characters.", "error")
        return redirect(url_for("public_registration.register"))

    if not re.fullmatch(r"[A-Za-z ]+", full_name):
        flash("Use English letters and spaces only in the name.", "error")
        return redirect(url_for("public_registration.register"))

    if consent != "yes":
        flash("Photo consent is required.", "error")
        return redirect(url_for("public_registration.register"))

    image_path = None
    connection = None

    try:
        image_path = save_voter_photo(photo)
        connection = get_connection()

        duplicate_found, duplicate_error = check_duplicate_approved_voter(
            image_path
        )

        if duplicate_found is None:
            connection.rollback()
            remove_photo_file(image_path)
            image_path = None

            flash(duplicate_error, "error")
            return redirect(url_for("public_registration.register"))

        if duplicate_found:
            connection.rollback()
            remove_photo_file(image_path)
            image_path = None

            flash("This face is already registered.", "error")
            return redirect(url_for("public_registration.register"))

        reference_number = "REG-" + secrets.token_hex(12).upper()

        connection.execute(
            """
            INSERT INTO voter_registration_requests
                (reference_number, full_name, face_image_path, status)
            VALUES (?, ?, ?, 'pending')
            """,
            (reference_number, full_name, image_path)
        )
        connection.commit()

        return render_template(
            "voter/registration_success.html",
            reference_number=reference_number
        )

    except (ValueError, sqlite3.Error):
        if connection:
            connection.rollback()

        if image_path:
            remove_photo_file(image_path)

        flash(
            "The registration request could not be saved. Please try again.",
            "error"
        )

    finally:
        if connection:
            connection.close()

    return redirect(url_for("public_registration.register"))


@public_registration_bp.route("/detect-face", methods=["POST"])
def detect_face():
    submitted_token = request.headers.get("X-CSRF-Token", "")

    if not check_public_csrf(submitted_token):
        return jsonify({
            "success": False,
            "message": "Security token expired. Refresh the page."
        }), 400

    frame_file = request.files.get("frame")

    if not frame_file:
        return jsonify({
            "success": False,
            "message": "Camera frame was not received."
        }), 400

    frame_data = frame_file.read(2 * 1024 * 1024 + 1)

    if not frame_data or len(frame_data) > 2 * 1024 * 1024:
        return jsonify({
            "success": False,
            "message": "Camera frame is too large or empty."
        }), 400

    image_array = np.frombuffer(frame_data, dtype=np.uint8)
    image = cv2.imdecode(image_array, cv2.IMREAD_COLOR)

    if image is None:
        return jsonify({
            "success": False,
            "message": "Invalid camera frame."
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


@public_registration_bp.route("/status", methods=["GET", "POST"])
def registration_status():
    reference_number = ""
    registration = None
    error = None

    if request.method == "POST":
        reference_number = request.form.get(
            "reference_number", ""
        ).strip().upper()

        if not re.fullmatch(r"REG-[A-F0-9]{24}", reference_number):
            error = "Enter a valid registration reference number."
        else:
            connection = None
            try:
                connection = get_connection()
                registration = connection.execute(
                    """
                    SELECT status, submitted_at, reviewed_at
                    FROM voter_registration_requests
                    WHERE reference_number = ?
                    """,
                    (reference_number,)
                ).fetchone()

                if not registration:
                    error = "No registration record found. Please check your reference number."

            except sqlite3.Error:
                error = "Status is temporarily unavailable. Please try again."
            finally:
                if connection:
                    connection.close()

    return render_template(
        "voter/registration_status.html",
        reference_number=reference_number,
        registration=registration,
        error=error
    )


@public_registration_bp.route("/update-status", methods=["GET", "POST"])
def update_status():
    reference_number = ""
    update_request = None
    deleted_notice = False
    error = None

    if request.method == "POST":
        reference_number = request.form.get(
            "reference_number", ""
        ).strip().upper()

        if not re.fullmatch(r"UPD-[A-F0-9]{24}", reference_number):
            error = "Enter a valid update reference number."
        else:
            connection = None
            try:
                connection = get_connection()

                deleted_reference = connection.execute(
                    """
                    SELECT 1
                    FROM deleted_voter_update_references
                    WHERE reference_number = ?
                    """,
                    (reference_number,)
                ).fetchone()

                if deleted_reference:
                    deleted_notice = True
                else:
                    update_request = connection.execute(
                        """
                        SELECT status, submitted_at, checked_at, reviewed_at
                        FROM voter_profile_update_requests
                        WHERE reference_number = ?
                        """,
                        (reference_number,)
                    ).fetchone()

                if not deleted_notice and not update_request:
                    error = (
                        "No update request found. "
                        "Please check your reference number."
                    )

            except sqlite3.Error:
                error = "Status is temporarily unavailable. Please try again."
            finally:
                if connection:
                    connection.close()

    return render_template(
        "voter/update_status.html",
        reference_number=reference_number,
        update_request=update_request,
        deleted_notice=deleted_notice,
        error=error
    )
