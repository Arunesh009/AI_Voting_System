
import os
import threading

import cv2
import numpy as np


# --------------------------------
# Project paths
# --------------------------------

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

DETECTION_MODEL = os.path.join(
    BASE_DIR,
    "models",
    "face_detection_yunet_2023mar.onnx"
)

RECOGNITION_MODEL = os.path.join(
    BASE_DIR,
    "models",
    "face_recognition_sface_2021dec.onnx"
)

MAX_DETECTION_WIDTH = 640

# OpenCV model objects are shared safely through this lock.
_model_lock = threading.Lock()

_detector = None
_recognizer = None


# --------------------------------
# Load AI models once
# --------------------------------

def load_models():

    global _detector, _recognizer

    with _model_lock:

        if _detector is not None and _recognizer is not None:
            return True

        if not os.path.isfile(DETECTION_MODEL):
            raise FileNotFoundError(
                f"YuNet model not found: {DETECTION_MODEL}"
            )

        if not os.path.isfile(RECOGNITION_MODEL):
            raise FileNotFoundError(
                f"SFace model not found: {RECOGNITION_MODEL}"
            )

        detector = cv2.FaceDetectorYN_create(
            DETECTION_MODEL,
            "",
            (320, 320),
            0.7,
            0.3,
            5000
        )

        recognizer = cv2.FaceRecognizerSF_create(
            RECOGNITION_MODEL,
            ""
        )

        _detector = detector
        _recognizer = recognizer

        return True


# --------------------------------
# Load image safely
# Supports special characters in paths
# --------------------------------

def load_image(image_path):

    try:

        image_bytes = np.fromfile(
            image_path,
            dtype=np.uint8
        )

        image = cv2.imdecode(
            image_bytes,
            cv2.IMREAD_COLOR
        )

        return image

    except Exception:
        return None


# --------------------------------
# Decode uploaded camera frame
# --------------------------------

def decode_image_bytes(image_bytes):

    try:

        if not image_bytes:
            return None

        buffer = np.frombuffer(
            image_bytes,
            dtype=np.uint8
        )

        image = cv2.imdecode(
            buffer,
            cv2.IMREAD_COLOR
        )

        return image

    except Exception:
        return None


# --------------------------------
# Face feature extraction
# --------------------------------

def extract_face_feature(image):

    if image is None:
        return None, "Image could not be loaded."

    if not isinstance(image, np.ndarray):
        return None, "Invalid image."

    if image.size == 0 or len(image.shape) != 3:
        return None, "Invalid image."

    height, width = image.shape[:2]

    if width < 80 or height < 80:
        return None, "Image resolution is too small."

    try:

        # Resize oversized images in memory without changing original files.
        if width > 1920 or height > 1920:

            resize_scale = min(
                1920 / width,
                1920 / height
            )

            resized_width = max(
                80,
                int(round(width * resize_scale))
            )

            resized_height = max(
                80,
                int(round(height * resize_scale))
            )

            image = cv2.resize(
                image,
                (resized_width, resized_height),
                interpolation=cv2.INTER_AREA
            )

            height, width = image.shape[:2]

        load_models()

        scale = min(
            1.0,
            MAX_DETECTION_WIDTH / width
        )

        small_width = max(1, int(width * scale))
        small_height = max(1, int(height * scale))

        small_image = cv2.resize(
            image,
            (small_width, small_height)
        )

        with _model_lock:

            _detector.setInputSize(
                (small_width, small_height)
            )

            _, faces = _detector.detect(small_image)

            if faces is None or len(faces) == 0:
                return None, "No face detected."

            # Require exactly one detected face.
            if len(faces) != 1:
                return None, "Please ensure only one face is visible."

            face = faces[0].copy()

            confidence = float(face[14])

            scale_x = width / small_width
            scale_y = height / small_height

            scale_values = [
                scale_x, scale_y,
                scale_x, scale_y,
                scale_x, scale_y,
                scale_x, scale_y,
                scale_x, scale_y,
                scale_x, scale_y,
                scale_x, scale_y,
                1.0
            ]

            face = (
                face * scale_values
            ).astype("float32")

            # Align detected face
            aligned = _recognizer.alignCrop(
                image,
                face
            )

            if aligned is None or aligned.size == 0:
                return None, "Face alignment failed."

            # Extract SFace feature
            feature = _recognizer.feature(
                aligned
            )

            if feature is None or feature.size == 0:
                return None, "Feature extraction failed."

            feature = np.asarray(
                feature,
                dtype=np.float32
            )

            if not np.isfinite(feature).all():
                return None, "Invalid face features."

            return feature, None

    except Exception:
        return None, "Face processing failed."


# --------------------------------
# Compare two face images
# --------------------------------

def compare_faces(reference_image, live_image):

    reference_feature, reference_error = (
        extract_face_feature(reference_image)
    )

    if reference_feature is None:
        return None, reference_error

    live_feature, live_error = (
        extract_face_feature(live_image)
    )

    if live_feature is None:
        return None, live_error

    try:

        load_models()

        with _model_lock:

            score = _recognizer.match(
                reference_feature,
                live_feature,
                cv2.FaceRecognizerSF_FR_COSINE
            )

        score = float(score)

        if not np.isfinite(score):
            return None, "Comparison failed."

        return score, None

    except Exception:
        return None, "Face comparison failed."
