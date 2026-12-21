
import os
import secrets
import sqlite3

from flask import (
    Flask,
    abort,
    jsonify,
    render_template,
    request,
    redirect,
    url_for,
    session,
    send_file,
    flash
)

from app.auth import auth_bp, login_manager
from app.admin import admin_bp
from app.voters import voter_bp, save_voter_photo, remove_photo_file
from app.public_registration import public_registration_bp
from app.elections import election_bp
from app.candidates import candidate_bp

from database import get_connection, initialize_registration_requests

from face_engine import (
    load_image,
    decode_image_bytes,
    compare_faces
)


BASE_DIR = os.path.dirname(os.path.abspath(__file__))

UPLOAD_FOLDER = os.path.join(
    BASE_DIR,
    "uploads",
    "voter_photos"
)

MAX_FRAME_SIZE = 2 * 1024 * 1024

# Preliminary demo threshold.
# This is NOT a scientifically validated security threshold.
FACE_MATCH_THRESHOLD = 0.45

MAX_FACE_ATTEMPTS = 5


app = Flask(
    __name__,
    template_folder=os.path.join(BASE_DIR, "app", "templates")
)

app.config["SECRET_KEY"] = os.environ.get("AI_VOTING_SECRET_KEY")
if not app.config["SECRET_KEY"]:
    raise RuntimeError("AI_VOTING_SECRET_KEY environment variable is not configured.")
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024
app.config["SESSION_COOKIE_SECURE"] = False  # Local HTTP development only

login_manager.init_app(app)

app.register_blueprint(auth_bp)
app.register_blueprint(admin_bp)
app.register_blueprint(voter_bp)
app.register_blueprint(public_registration_bp)
app.register_blueprint(election_bp)
app.register_blueprint(candidate_bp)


@app.before_request
def enforce_active_voter_session():

    protected_endpoints = {
        "print_voter_id",
        "voter_my_photo",
        "voter_home",
        "voter_running_elections",
        "voter_participated_elections",
        "voter_update_profile",
        "voter_election_details",
        "voter_verification",
        "verify_face",
        "voter_logout",
        "submit_vote"
    }

    if request.endpoint not in protected_endpoints:
        return None

    voter_id = session.get("pending_voter_id")

    if not voter_id:
        session.pop("voter_verified", None)
        return redirect(url_for("voter_login"))

    connection = get_connection()

    try:
        voter = connection.execute(
            """
            SELECT id
            FROM voters
            WHERE id = ? AND is_active = 1
            """,
            (voter_id,)
        ).fetchone()
    finally:
        connection.close()

    if voter:
        return None

    for key in (
        "voter_verified",
        "pending_voter_id",
        "voter_logout_csrf",
        "voter_vote_csrf",
        "voter_verification_csrf",
        "voter_profile_update_csrf",
        "vote_message",
        "vote_message_type",
        "face_attempts"
    ):
        session.pop(key, None)

    if request.endpoint == "verify_face":
        return jsonify({
            "success": False,
            "message": "This voter account is inactive. Please contact the administrator."
        }), 403

    flash("This voter account is inactive. Please contact the administrator.", "error")
    return redirect(url_for("voter_login"))




@app.context_processor
def inject_voter_logout_token():
    voter_header_name = ""

    if session.get("voter_verified"):
        token = session.get("voter_logout_csrf")

        if not token:
            token = secrets.token_urlsafe(32)
            session["voter_logout_csrf"] = token

        voter_id = session.get("pending_voter_id")

        if voter_id:
            connection = get_connection()
            try:
                voter = connection.execute(
                    "SELECT full_name FROM voters WHERE id = ?",
                    (voter_id,)
                ).fetchone()

                if voter:
                    voter_header_name = voter["full_name"]
            finally:
                connection.close()

        return {
            "voter_logout_csrf": token,
            "voter_header_name": voter_header_name
        }

    return {
        "voter_logout_csrf": "",
        "voter_header_name": ""
    }


@app.route("/")
def home():
    connection = get_connection()

    try:
        running_elections = connection.execute(
            """
            SELECT election_name
            FROM elections
            WHERE status = 'running'
            ORDER BY id DESC
            """
        ).fetchall()

        published_elections = connection.execute(
            """
            SELECT election_name
            FROM elections
            WHERE status = 'stopped'
              AND public_results_published = 1
            ORDER BY id DESC
            """
        ).fetchall()

    finally:
        connection.close()

    announcements = []

    for election in running_elections:
        announcements.append({
            "type": "election",
            "message": f"New Election Started: {election['election_name']}"
        })

    for election in published_elections:
        announcements.append({
            "type": "results",
            "message": f"Results Published: {election['election_name']} - View Results"
        })

    if not announcements:
        announcements = [
            {"type": "general", "message": "Welcome to AI Voting System!"},
            {"type": "general", "message": "Please use the correct portal to continue."},
            {"type": "general", "message": "Face authentication is required for voter verification."},
            {"type": "general", "message": "Access your registered voter information securely."}
        ]

    return render_template("index.html", announcements=announcements)


@app.route("/public-results")
def public_results():
    connection = get_connection()

    try:
        elections = connection.execute(
            """
            SELECT id, election_name, description
            FROM elections
            WHERE status = 'stopped'
              AND public_results_published = 1
            ORDER BY id DESC
            """
        ).fetchall()

        published_results = []

        for election in elections:
            election_id = election["id"]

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

            if total_votes > 0 and candidates:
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

            published_results.append({
                "election": election,
                "candidates": candidates,
                "party_totals": party_totals,
                "total_votes": total_votes,
                "winner": winner,
                "is_tie": is_tie
            })

        return render_template(
            "public_results.html",
            published_results=published_results
        )

    finally:
        connection.close()


# =====================================
# VOTER HOME / RUNNING ELECTIONS
# =====================================


# =====================================
# VERIFIED VOTER - PRINT DEMO ID
# =====================================

@app.route("/voter/print-id")
def print_voter_id():

    if not session.get("voter_verified"):
        return redirect(url_for("voter_login"))

    voter_id = session.get("pending_voter_id")

    if not voter_id:
        session.pop("voter_verified", None)
        return redirect(url_for("voter_login"))

    connection = get_connection()

    try:
        voter = connection.execute(
            """
            SELECT voter_id, full_name
            FROM voters
            WHERE id = ?
            """,
            (voter_id,)
        ).fetchone()

    finally:
        connection.close()

    if not voter:
        session.pop("voter_verified", None)
        session.pop("pending_voter_id", None)
        return redirect(url_for("voter_login"))

    return render_template(
        "voter/print_id.html",
        voter=voter,
        active_page="voter_id"
    )



@app.route("/voter/my-photo")
def voter_my_photo():
    if not session.get("voter_verified"):
        abort(403)

    voter_id = session.get("pending_voter_id")
    if not voter_id:
        abort(403)

    connection = get_connection()
    try:
        voter = connection.execute(
            "SELECT face_image_path FROM voters WHERE id = ?",
            (voter_id,)
        ).fetchone()
    finally:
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

    return send_file(photo_path, mimetype="image/jpeg")


@app.route("/voter")
def voter_home():

    if not session.get("voter_verified"):
        return redirect(url_for("voter_login"))

    pending_voter_id = session.get("pending_voter_id")

    if not pending_voter_id:
        session.pop("voter_verified", None)
        return redirect(url_for("voter_login"))

    connection = get_connection()

    try:
        voter = connection.execute(
            """
            SELECT voter_id, full_name
            FROM voters
            WHERE id = ?
            """,
            (pending_voter_id,)
        ).fetchone()

        if not voter:
            session.pop("voter_verified", None)
            session.pop("pending_voter_id", None)
            return redirect(url_for("voter_login"))

        elections = connection.execute(
            """
            SELECT id, election_name, description
            FROM elections
            WHERE status = 'running'
            ORDER BY id DESC
            """
        ).fetchall()

        participated_elections = connection.execute(
            """
            SELECT
                e.id,
                e.election_name,
                e.description,
                vp.participated_at
            FROM voter_participation AS vp
            JOIN elections AS e ON e.id = vp.election_id
            WHERE vp.voter_id = ?
            ORDER BY vp.participated_at DESC
            """,
            (pending_voter_id,)
        ).fetchall()

    finally:
        connection.close()

    return render_template(
        "voter/home.html",
        voter=voter,
        elections=elections,
        participated_elections=participated_elections,
        active_page="dashboard"
    )




# =====================================
# VOTER RUNNING ELECTIONS
# =====================================

@app.route("/voter/running-elections")
def voter_running_elections():

    if not session.get("voter_verified"):
        return redirect(url_for("voter_login"))

    pending_voter_id = session.get("pending_voter_id")

    if not pending_voter_id:
        session.pop("voter_verified", None)
        return redirect(url_for("voter_login"))

    connection = get_connection()

    try:
        voter = connection.execute(
            "SELECT id FROM voters WHERE id = ?",
            (pending_voter_id,)
        ).fetchone()

        if not voter:
            session.pop("voter_verified", None)
            session.pop("pending_voter_id", None)
            return redirect(url_for("voter_login"))

        elections = connection.execute(
            """
            SELECT id, election_name, description
            FROM elections
            WHERE status = 'running'
            ORDER BY id DESC
            """
        ).fetchall()

    finally:
        connection.close()

    return render_template(
        "voter/running_elections.html",
        elections=elections,
        active_page="running"
    )


# =====================================
# VOTER PARTICIPATED ELECTIONS
# =====================================

@app.route("/voter/participated-elections")
def voter_participated_elections():

    if not session.get("voter_verified"):
        return redirect(url_for("voter_login"))

    pending_voter_id = session.get("pending_voter_id")

    if not pending_voter_id:
        session.pop("voter_verified", None)
        return redirect(url_for("voter_login"))

    connection = get_connection()

    try:
        voter = connection.execute(
            "SELECT id FROM voters WHERE id = ?",
            (pending_voter_id,)
        ).fetchone()

        if not voter:
            session.pop("voter_verified", None)
            session.pop("pending_voter_id", None)
            return redirect(url_for("voter_login"))

        participated_elections = connection.execute(
            """
            SELECT
                e.id,
                e.election_name,
                e.description,
                vp.participated_at
            FROM voter_participation AS vp
            JOIN elections AS e ON e.id = vp.election_id
            WHERE vp.voter_id = ?
            ORDER BY vp.participated_at DESC
            """,
            (pending_voter_id,)
        ).fetchall()

    finally:
        connection.close()

    return render_template(
        "voter/participated_elections.html",
        participated_elections=participated_elections,
        active_page="participated"
    )


# =====================================
# VOTER UPDATE PROFILE PAGE
# =====================================

@app.route("/voter/update-profile", methods=["GET", "POST"])
def voter_update_profile():

    if not session.get("voter_verified"):
        return redirect(url_for("voter_login"))

    pending_voter_id = session.get("pending_voter_id")

    if not pending_voter_id:
        session.pop("voter_verified", None)
        return redirect(url_for("voter_login"))

    if request.method == "POST":
        submitted_token = request.form.get("csrf_token", "")
        saved_token = session.get("voter_profile_update_csrf", "")

        if not saved_token or not secrets.compare_digest(
            submitted_token, saved_token
        ):
            flash("Request expired. Please refresh the page and try again.", "error")
            return redirect(url_for("voter_update_profile"))

        current_name = request.form.get("full_name", "").strip()
        photo = request.files.get("profile_photo")

        new_name = current_name or None
        has_photo = bool(photo and photo.filename)

        if new_name and (
            len(new_name) > 100
            or not all(character.isalpha() or character.isspace()
                       for character in new_name)
        ):
            flash("Please enter a valid name using letters and spaces only.", "error")
            return redirect(url_for("voter_update_profile"))

        if not new_name and not has_photo:
            flash("Please change your name or capture a new profile photo.", "error")
            return redirect(url_for("voter_update_profile"))

        connection = None
        saved_photo_path = None

        try:
            connection = get_connection()
            connection.execute("BEGIN IMMEDIATE")

            voter = connection.execute(
                """
                SELECT full_name, face_image_path
                FROM voters
                WHERE id = ? AND is_active = 1
                """,
                (pending_voter_id,)
            ).fetchone()

            if not voter:
                session.pop("voter_verified", None)
                session.pop("pending_voter_id", None)
                connection.rollback()
                flash("Voter account could not be verified. Please log in again.", "error")
                return redirect(url_for("voter_login"))

            if new_name == voter["full_name"]:
                new_name = None

            existing_request = connection.execute(
                """
                SELECT id
                FROM voter_profile_update_requests
                WHERE voter_id = ?
                  AND status IN ('pending_check', 'checking_approved')
                LIMIT 1
                """,
                (pending_voter_id,)
            ).fetchone()

            if existing_request:
                connection.rollback()
                flash("You already have a profile update request under review.", "error")
                return redirect(url_for("voter_update_profile"))

            if has_photo:
                saved_photo_path = save_voter_photo(photo)

                upload_root = os.path.realpath(UPLOAD_FOLDER)

                def load_approved_photo(photo_path):
                    if not photo_path:
                        return None

                    real_path = os.path.realpath(photo_path)

                    try:
                        if os.path.commonpath(
                            [upload_root, real_path]
                        ) != upload_root:
                            return None
                    except ValueError:
                        return None

                    if not os.path.isfile(real_path):
                        return None

                    return load_image(real_path)

                own_approved_image = load_approved_photo(
                    voter["face_image_path"]
                )
                new_image = load_approved_photo(saved_photo_path)

                if own_approved_image is None or new_image is None:
                    connection.rollback()
                    remove_photo_file(saved_photo_path)
                    saved_photo_path = None
                    flash(
                        "Your approved photo or new photo could not be verified. Please try again.",
                        "error"
                    )
                    return redirect(url_for("voter_update_profile"))

                own_score, own_error = compare_faces(
                    own_approved_image,
                    new_image
                )

                if own_score is None:
                    connection.rollback()
                    remove_photo_file(saved_photo_path)
                    saved_photo_path = None
                    flash(
                        "Face verification is temporarily unavailable. Please try again.",
                        "error"
                    )
                    return redirect(url_for("voter_update_profile"))

                # Verify the submitted photo against the voter's own
                # approved photo before checking possible duplicates.
                if own_score < FACE_MATCH_THRESHOLD:
                    connection.rollback()
                    remove_photo_file(saved_photo_path)
                    saved_photo_path = None
                    flash(
                        "This is not the same person.",
                        "error"
                    )
                    return redirect(url_for("voter_update_profile"))

                face_conflict = 0

                other_voters = connection.execute(
                    """
                    SELECT id, face_image_path
                    FROM voters
                    WHERE id != ?
                      AND is_active = 1
                    ORDER BY id ASC
                    """,
                    (pending_voter_id,)
                ).fetchall()

                other_voter_match = False
                comparison_failed = False
                checked_voter_count = 0

                for other_voter in other_voters:
                    other_image = load_approved_photo(
                        other_voter["face_image_path"]
                    )

                    if other_image is None:
                        comparison_failed = True
                        break

                    other_score, other_error = compare_faces(
                        other_image,
                        new_image
                    )

                    if other_score is None:
                        comparison_failed = True
                        break

                    checked_voter_count += 1

                    if other_score >= FACE_MATCH_THRESHOLD:
                        other_voter_match = True
                        face_conflict = 1
                        break

                app.logger.info(
                    "Profile update face check: "
                    "checked_active_voters=%s, conflict=%s, comparison_failed=%s",
                    checked_voter_count,
                    bool(face_conflict),
                    comparison_failed
                )

                if comparison_failed:
                    connection.rollback()
                    remove_photo_file(saved_photo_path)
                    saved_photo_path = None
                    flash(
                        "Face verification could not be completed. Please try again later.",
                        "error"
                    )
                    return redirect(url_for("voter_update_profile"))


            if not new_name and not saved_photo_path:
                connection.rollback()
                flash("No profile changes were detected.", "error")
                return redirect(url_for("voter_update_profile"))

            reference_number = "UPD-" + secrets.token_hex(12).upper()

            connection.execute(
                """
                INSERT INTO voter_profile_update_requests
                    (reference_number, voter_id, requested_full_name,
                     requested_face_image_path, status, face_conflict)
                VALUES (?, ?, ?, ?, 'pending_check', ?)
                """,
                (
                    reference_number,
                    pending_voter_id,
                    new_name,
                    saved_photo_path,
                    face_conflict if has_photo else 0
                )
            )

            connection.commit()
            session.pop("voter_profile_update_csrf", None)

            return redirect(url_for(
                "voter_update_profile",
                reference=reference_number
            ))

        except (ValueError, sqlite3.Error) as error:
            if connection:
                connection.rollback()

            if saved_photo_path:
                remove_photo_file(saved_photo_path)

            if isinstance(error, ValueError):
                flash(str(error), "error")
            else:
                flash("Your request could not be saved. Please try again.", "error")

            return redirect(url_for("voter_update_profile"))

        finally:
            if connection:
                connection.close()

    connection = get_connection()

    try:
        voter = connection.execute(
            """
            SELECT voter_id, full_name
            FROM voters
            WHERE id = ? AND is_active = 1
            """,
            (pending_voter_id,)
        ).fetchone()

        if not voter:
            session.pop("voter_verified", None)
            session.pop("pending_voter_id", None)
            return redirect(url_for("voter_login"))

    finally:
        connection.close()

    token = secrets.token_urlsafe(32)
    session["voter_profile_update_csrf"] = token

    return render_template(
        "voter/update_profile.html",
        voter=voter,
        csrf_token=token,
        submitted_reference=request.args.get("reference", ""),
        active_page="profile"
    )


# VOTER ELECTION DETAILS
# =====================================

@app.route("/voter/election/<int:election_id>")
def voter_election_details(election_id):

    if not session.get("voter_verified"):
        return redirect(url_for("voter_login"))

    pending_voter_id = session.get("pending_voter_id")

    if not pending_voter_id:
        session.pop("voter_verified", None)
        return redirect(url_for("voter_login"))

    connection = get_connection()

    try:
        election = connection.execute(
            """
            SELECT
                id,
                election_name,
                description,
                status
            FROM elections
            WHERE id = ?
            AND status = 'running'
            """,
            (election_id,)
        ).fetchone()

        if not election:
            return render_template(
                "voter/election_details.html",
                election=None,
                candidates=[]
            ), 404

        candidates = connection.execute(
            """
            SELECT
                id,
                candidate_name,
                party_name,
                details
            FROM candidates
            WHERE election_id = ?
            ORDER BY candidate_name ASC
            """,
            (election_id,)
        ).fetchall()

        already_voted = connection.execute(
            """
            SELECT 1
            FROM voter_participation
            WHERE voter_id = ?
            AND election_id = ?
            LIMIT 1
            """,
            (pending_voter_id, election_id)
        ).fetchone() is not None

    finally:
        connection.close()

    csrf_token = secrets.token_urlsafe(32)
    request_id = secrets.token_urlsafe(32)

    session["voter_vote_csrf"] = csrf_token

    return render_template(
        "voter/election_details.html",
        election=election,
        candidates=candidates,
        already_voted=already_voted,
        csrf_token=csrf_token,
        request_id=request_id,
        vote_message=session.pop("vote_message", None),
        vote_message_type=session.pop("vote_message_type", "info")
    )


# =====================================
# VOTER LOGIN
# =====================================

@app.route("/voter/login", methods=["GET", "POST"])
def voter_login():

    if request.method == "GET":

        token = secrets.token_urlsafe(32)
        session["voter_login_csrf"] = token

        return render_template(
            "voter/login.html",
            csrf_token=token
        )

    submitted_token = request.form.get("csrf_token", "")
    saved_token = session.get("voter_login_csrf", "")

    if not saved_token or not secrets.compare_digest(
        submitted_token,
        saved_token
    ):

        new_token = secrets.token_urlsafe(32)
        session["voter_login_csrf"] = new_token

        return render_template(
            "voter/login.html",
            csrf_token=new_token,
            error="Request expired. Please try again."
        )

    session.pop("voter_login_csrf", None)

    voter_id = request.form.get("voter_id", "").strip()

    connection = get_connection()

    try:
        voter = connection.execute(
            "SELECT id FROM voters WHERE voter_id = ? AND is_active = 1",
            (voter_id,)
        ).fetchone()

    finally:
        connection.close()

    session["pending_voter_id"] = (
        voter["id"] if voter else 0
    )

    session["voter_verified"] = False
    session["face_attempts"] = 0

    session.pop("voter_verification_csrf", None)

    return redirect(url_for("voter_verification"))


# =====================================
# FACE VERIFICATION PAGE
# =====================================

@app.route("/voter/verification")
def voter_verification():

    pending_voter_id = session.get("pending_voter_id")

    if not pending_voter_id:
        return redirect(url_for("voter_login"))

    if session.get("voter_verified"):
        return redirect(url_for("voter_home"))

    token = secrets.token_urlsafe(32)
    session["voter_verification_csrf"] = token

    return render_template(
        "voter/verification.html",
        csrf_token=token
    )


# =====================================
# FACE VERIFICATION API
# =====================================

@app.route("/voter/verify-face", methods=["POST"])
def verify_face():

    if session.get("voter_verified"):
        return jsonify({
            "success": True,
            "message": "Identity already verified."
        })

    pending_voter_id = session.get("pending_voter_id", 0)

    if not pending_voter_id:
        return jsonify({
            "success": False,
            "message": "Face verification failed. Please login again."
        }), 401

    submitted_token = request.headers.get(
        "X-CSRF-Token",
        ""
    )

    saved_token = session.get(
        "voter_verification_csrf",
        ""
    )

    if not saved_token or not secrets.compare_digest(
        submitted_token,
        saved_token
    ):
        return jsonify({
            "success": False,
            "message": "Request expired. Please refresh the page."
        }), 403

    attempts = session.get("face_attempts", 0)

    if attempts >= MAX_FACE_ATTEMPTS:
        return jsonify({
            "success": False,
            "message": "Too many attempts. Please start again."
        }), 429

    session["face_attempts"] = attempts + 1

    if (
        request.content_length is not None
        and request.content_length > MAX_FRAME_SIZE
    ):
        return jsonify({
            "success": False,
            "message": "Image is too large. Please try again."
        }), 400

    frame_file = request.files.get("frame")

    if not frame_file:
        return jsonify({
            "success": False,
            "message": "Camera image was not received."
        }), 400

    frame_bytes = frame_file.read(MAX_FRAME_SIZE + 1)

    if not frame_bytes or len(frame_bytes) > MAX_FRAME_SIZE:
        return jsonify({
            "success": False,
            "message": "Invalid camera image."
        }), 400

    live_image = decode_image_bytes(frame_bytes)

    if live_image is None:
        return jsonify({
            "success": False,
            "message": "Camera image could not be processed."
        }), 400

    connection = get_connection()

    try:
        voter = connection.execute(
            """
            SELECT face_image_path
            FROM voters
            WHERE id = ? AND is_active = 1
            """,
            (pending_voter_id,)
        ).fetchone()

    finally:
        connection.close()

    if not voter or not voter["face_image_path"]:
        return jsonify({
            "success": False,
            "message": "Face verification failed. Please try again."
        }), 401

    try:
        reference_path = os.path.realpath(
            voter["face_image_path"]
        )

        upload_path = os.path.realpath(
            UPLOAD_FOLDER
        )

        if os.path.commonpath(
            [upload_path, reference_path]
        ) != upload_path:
            raise ValueError("Invalid photo path.")

        if not os.path.isfile(reference_path):
            raise FileNotFoundError("Registered photo not found.")

    except (ValueError, OSError):
        return jsonify({
            "success": False,
            "message": "Face verification failed. Please try again."
        }), 401

    reference_image = load_image(reference_path)

    if reference_image is None:
        return jsonify({
            "success": False,
            "message": "Face verification failed. Please try again."
        }), 401

    score, error = compare_faces(
        reference_image,
        live_image
    )

    if score is None:
        return jsonify({
            "success": False,
            "message": "Face could not be verified. Please try again."
        }), 401

    if score >= FACE_MATCH_THRESHOLD:

        session["voter_verified"] = True
        session.pop("voter_verification_csrf", None)

        return jsonify({
            "success": True,
            "message": "Identity verified successfully."
        })

    return jsonify({
        "success": False,
        "message": "Face did not match. Please try again."
    }), 401




# =====================================
# VOTER LOGOUT
# =====================================

@app.route("/voter/logout", methods=["POST"])
def voter_logout():

    if not session.get("voter_verified"):
        return redirect(url_for("voter_login"))

    submitted_token = request.form.get("csrf_token", "")
    saved_token = session.get("voter_logout_csrf", "")

    if not saved_token or not secrets.compare_digest(
        submitted_token,
        saved_token
    ):
        abort(400)

    for key in (
        "voter_verified",
        "pending_voter_id",
        "voter_logout_csrf",
        "voter_vote_csrf",
        "voter_verification_csrf",
        "vote_message",
        "vote_message_type"
    ):
        session.pop(key, None)

    return redirect(url_for("home"))


# =====================================
# VOTER VOTE SUBMISSION
# =====================================

@app.route(
    "/voter/election/<int:election_id>/vote",
    methods=["POST"]
)
def submit_vote(election_id):

    if not session.get("voter_verified"):
        return redirect(url_for("voter_login"))

    pending_voter_id = session.get("pending_voter_id")

    if not pending_voter_id:
        session.pop("voter_verified", None)
        return redirect(url_for("voter_login"))

    submitted_token = request.form.get("csrf_token", "")
    saved_token = session.get("voter_vote_csrf", "")

    if not saved_token or not secrets.compare_digest(
        submitted_token,
        saved_token
    ):
        session["vote_message"] = "Request expired. Please try again."
        session["vote_message_type"] = "error"
        return redirect(url_for(
            "voter_election_details",
            election_id=election_id
        ))

    request_id = request.form.get("request_id", "").strip()

    if not 20 <= len(request_id) <= 100:
        session["vote_message"] = "Invalid voting request. Please try again."
        session["vote_message_type"] = "error"
        return redirect(url_for(
            "voter_election_details",
            election_id=election_id
        ))

    try:
        candidate_id = int(request.form.get("candidate_id", ""))
    except (TypeError, ValueError):
        session["vote_message"] = "Please select a valid candidate."
        session["vote_message_type"] = "error"
        return redirect(url_for(
            "voter_election_details",
            election_id=election_id
        ))

    connection = get_connection()
    vote_saved = False

    try:
        # Lock the database for this complete voting transaction.
        connection.execute("BEGIN IMMEDIATE")

        active_voter = connection.execute(
            """
            SELECT id
            FROM voters
            WHERE id = ? AND is_active = 1
            """,
            (pending_voter_id,)
        ).fetchone()

        if not active_voter:
            connection.rollback()

            for key in (
                "voter_verified",
                "pending_voter_id",
                "voter_logout_csrf",
                "voter_vote_csrf",
                "voter_verification_csrf",
                "voter_profile_update_csrf"
            ):
                session.pop(key, None)

            flash("This voter account is inactive. Please contact the administrator.", "error")
            return redirect(url_for("voter_login"))

        # A retry with the same request ID must not create another ballot.
        existing_request = connection.execute(
            """
            SELECT id
            FROM ballots
            WHERE election_id = ?
            AND request_id = ?
            """,
            (election_id, request_id)
        ).fetchone()

        if existing_request:
            connection.commit()
            session["vote_message"] = "Your vote submission was already processed."
            session["vote_message_type"] = "success"

            return redirect(url_for(
                "voter_election_details",
                election_id=election_id
            ))

        election = connection.execute(
            """
            SELECT id
            FROM elections
            WHERE id = ?
            AND status = 'running'
            """,
            (election_id,)
        ).fetchone()

        if not election:
            connection.rollback()
            session["vote_message"] = "This election is no longer running."
            session["vote_message_type"] = "error"

            return redirect(url_for("voter_home"))

        candidate = connection.execute(
            """
            SELECT id
            FROM candidates
            WHERE id = ?
            AND election_id = ?
            """,
            (candidate_id, election_id)
        ).fetchone()

        if not candidate:
            connection.rollback()
            session["vote_message"] = "Selected candidate is not valid."
            session["vote_message_type"] = "error"

            return redirect(url_for(
                "voter_election_details",
                election_id=election_id
            ))

        # This unique voter-election pair prevents repeat voting.
        connection.execute(
            """
            INSERT INTO voter_participation (
                voter_id,
                election_id
            )
            VALUES (?, ?)
            """,
            (pending_voter_id, election_id)
        )

        # The anonymous ballot stores no voter ID.
        connection.execute(
            """
            INSERT INTO ballots (
                election_id,
                candidate_id,
                request_id
            )
            VALUES (?, ?, ?)
            """,
            (election_id, candidate_id, request_id)
        )

        connection.commit()
        vote_saved = True

    except sqlite3.IntegrityError:
        connection.rollback()

        session["vote_message"] = (
            "You have already participated in this election."
        )
        session["vote_message_type"] = "error"

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()

    if vote_saved:
        flash("Your vote has been submitted successfully!", "success")
        return redirect(url_for("voter_home"))

    return redirect(url_for(
        "voter_election_details",
        election_id=election_id
    ))


if __name__ == "__main__":

    initialize_registration_requests()

    app.run(
        host="0.0.0.0",
        port=5000,
        debug=True
    )
