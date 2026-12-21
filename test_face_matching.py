
import cv2
import tkinter as tk
from tkinter import filedialog
import ctypes
import time
import os
import numpy as np
from datetime import datetime


DETECTION_MODEL = "models/face_detection_yunet_2023mar.onnx"
RECOGNITION_MODEL = "models/face_recognition_sface_2021dec.onnx"

MAX_DETECTION_WIDTH = 640
SAVE_FOLDER = "face_debug"


# --------------------------------
# Load image (supports special paths)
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

    except Exception as e:

        print("Image loading error:", e)
        return None


# --------------------------------
# Face detection and feature extraction
# --------------------------------

def detect_and_extract(image, detector, recognizer, label):

    start_time = time.time()

    height, width = image.shape[:2]

    scale = min(
        1.0,
        MAX_DETECTION_WIDTH / width
    )

    small_width = int(width * scale)
    small_height = int(height * scale)

    small_image = cv2.resize(
        image,
        (small_width, small_height)
    )

    detector.setInputSize(
        (small_width, small_height)
    )

    _, faces = detector.detect(small_image)

    if faces is None or len(faces) == 0:

        print(f"{label}: No face detected.")
        return None

    face = max(
        faces,
        key=lambda item: item[2] * item[3]
    ).copy()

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

    x, y, w, h = face[:4]

    print(f"\n--- {label} Diagnostics ---")

    print("Image size:", width, "x", height)

    print(
        "Detection confidence:",
        round(confidence, 4)
    )

    print(
        "Face bounding box:",
        tuple(
            round(float(v), 1)
            for v in (x, y, w, h)
        )
    )

    # Align face
    aligned = recognizer.alignCrop(
        image,
        face
    )

    print(
        "Aligned image shape:",
        aligned.shape
    )

    print(
        "Aligned image data type:",
        aligned.dtype
    )

    os.makedirs(
        SAVE_FOLDER,
        exist_ok=True
    )

    timestamp = datetime.now().strftime(
        "%Y%m%d_%H%M%S_%f"
    )

    # Save aligned image
    aligned_path = os.path.join(
        SAVE_FOLDER,
        f"{label}_{timestamp}_aligned.jpg"
    )

    cv2.imwrite(
        aligned_path,
        aligned
    )

    print(
        "Aligned face saved:",
        aligned_path
    )

    # Save enlarged image
    preview = cv2.resize(
        aligned,
        (448, 448),
        interpolation=cv2.INTER_CUBIC
    )

    enlarged_path = os.path.join(
        SAVE_FOLDER,
        f"{label}_{timestamp}_enlarged.jpg"
    )

    cv2.imwrite(
        enlarged_path,
        preview
    )

    print(
        "Enlarged face saved:",
        enlarged_path
    )

    # Extract feature
    feature = recognizer.feature(
        aligned
    )

    print(
        "Feature shape:",
        feature.shape
    )

    print(
        "Feature extraction successful."
    )

    print(
        "Face processing time:",
        round(time.time() - start_time, 3),
        "seconds"
    )

    return feature


# --------------------------------
# Camera window focus
# --------------------------------

def focus_camera_window(window_name):

    try:

        user32 = ctypes.windll.user32

        hwnd = user32.FindWindowW(
            None,
            window_name
        )

        if hwnd:

            user32.ShowWindow(hwnd, 5)

            user32.SetForegroundWindow(hwnd)

            user32.SetFocus(hwnd)

            time.sleep(0.3)

    except Exception:
        pass


# --------------------------------
# Select reference photo
# --------------------------------

root = tk.Tk()

root.withdraw()

root.attributes("-topmost", True)

photo_path = filedialog.askopenfilename(
    title="Select reference face photo",
    filetypes=[
        ("Image files", "*.jpg *.jpeg *.png"),
        ("All files", "*.*")
    ]
)

root.destroy()

if not photo_path:

    print("No photo selected.")
    raise SystemExit


print("\nSelected photo:", photo_path)

reference_image = load_image(
    photo_path
)

if reference_image is None:

    print("Could not load reference photo.")
    raise SystemExit

print("Reference photo loaded successfully!")


# --------------------------------
# Load AI models
# --------------------------------

print("\nLoading AI models...")

if not os.path.exists(DETECTION_MODEL):

    print("Face detection model not found!")
    raise SystemExit

if not os.path.exists(RECOGNITION_MODEL):

    print("Face recognition model not found!")
    raise SystemExit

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


# --------------------------------
# Process reference photo
# --------------------------------

print("\nProcessing reference photo...")

reference_feature = detect_and_extract(
    reference_image,
    detector,
    recognizer,
    "reference"
)

if reference_feature is None:

    print("Reference face detection failed.")
    raise SystemExit

print("\nReference processing completed.")


# --------------------------------
# Start camera
# --------------------------------

print("\nStarting camera...")

camera_start_time = time.time()

camera = cv2.VideoCapture(
    0,
    cv2.CAP_DSHOW
)

if not camera.isOpened():

    print("Trying default camera backend...")

    camera.release()

    camera = cv2.VideoCapture(0)


if not camera.isOpened():

    print("Camera could not be opened.")
    raise SystemExit


camera.set(
    cv2.CAP_PROP_FRAME_WIDTH,
    640
)

camera.set(
    cv2.CAP_PROP_FRAME_HEIGHT,
    480
)

camera.set(
    cv2.CAP_PROP_BUFFERSIZE,
    1
)

print(
    "Camera opened in:",
    round(time.time() - camera_start_time, 2),
    "seconds"
)


# Camera warm-up
print("Preparing camera...")

for _ in range(5):

    success, frame = camera.read()

    if not success:

        print("Camera frame error.")

        camera.release()

        raise SystemExit


# --------------------------------
# Camera window
# --------------------------------

window_name = "Face Matching Diagnostic"

cv2.namedWindow(
    window_name,
    cv2.WINDOW_NORMAL
)

cv2.imshow(
    window_name,
    frame
)

cv2.waitKey(100)

focus_camera_window(
    window_name
)

print("\nCamera ready.")

print("SPACE = Capture and compare")
print("Q = Close")


# --------------------------------
# Capture and compare
# --------------------------------

capture_number = 0

try:

    while True:

        success, frame = camera.read()

        if not success:

            print("Camera frame could not be read.")
            break

        cv2.imshow(
            window_name,
            frame
        )

        key = cv2.waitKeyEx(1)

        if key in (ord("q"), ord("Q"), 27):

            break

        if key == 32:

            capture_number += 1

            print("\n==============================")
            print(
                "CAPTURE NUMBER:",
                capture_number
            )
            print("==============================")

            os.makedirs(
                SAVE_FOLDER,
                exist_ok=True
            )

            raw_path = os.path.join(
                SAVE_FOLDER,
                f"capture_{capture_number}.jpg"
            )

            cv2.imwrite(
                raw_path,
                frame
            )

            print(
                "Original camera frame saved:",
                raw_path
            )

            live_feature = detect_and_extract(
                frame,
                detector,
                recognizer,
                f"live_{capture_number}"
            )

            if live_feature is None:

                print("Live face detection failed.")
                continue

            print(
                "\nComparing reference and live features..."
            )

            score = recognizer.match(
                reference_feature,
                live_feature,
                cv2.FaceRecognizerSF_FR_COSINE
            )

            print(
                "COSINE SIMILARITY SCORE:",
                round(float(score), 4)
            )

            print("==============================")

            print("Press SPACE to test again.")
            print("Press Q to close.")


finally:

    camera.release()

    cv2.destroyAllWindows()

    cv2.waitKey(1)

    print("Diagnostic test closed.")
