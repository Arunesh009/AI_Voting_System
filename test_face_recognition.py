
import cv2
import numpy as np

DETECTION_MODEL = "models/face_detection_yunet_2023mar.onnx"
RECOGNITION_MODEL = "models/face_recognition_sface_2021dec.onnx"

camera = cv2.VideoCapture(0)

if not camera.isOpened():
    print("Camera could not be opened!")
    exit()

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

print("SFace Recognition Model Loaded!")
print("Press Q or ESC to close.")

window_name = "SFace Recognition Test"
cv2.namedWindow(window_name, cv2.WINDOW_NORMAL)

try:
    while True:
        success, frame = camera.read()

        if not success:
            print("Camera frame could not be read.")
            break

        height, width = frame.shape[:2]
        detector.setInputSize((width, height))

        _, faces = detector.detect(frame)

        if faces is not None and len(faces) > 0:

            for face in faces:
                aligned_face = recognizer.alignCrop(
                    frame,
                    face
                )

                feature = recognizer.feature(aligned_face)

                feature_norm = np.linalg.norm(feature)

                x, y, w, h = face[:4].astype(int)

                cv2.rectangle(
                    frame,
                    (x, y),
                    (x + w, y + h),
                    (0, 255, 0),
                    2
                )

                cv2.putText(
                    frame,
                    "Face Features Generated",
                    (x, max(25, y - 10)),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.6,
                    (0, 255, 0),
                    2
                )

                print(
                    "Feature shape:",
                    feature.shape,
                    "| Norm:",
                    round(float(feature_norm), 4)
                )

        else:
            cv2.putText(
                frame,
                "No Face Detected",
                (20, 40),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.8,
                (0, 0, 255),
                2
            )

        cv2.imshow(window_name, frame)

        key = cv2.waitKey(10) & 0xFF

        if key == ord("q") or key == 27:
            break

        if cv2.getWindowProperty(
            window_name,
            cv2.WND_PROP_VISIBLE
        ) < 1:
            break

except KeyboardInterrupt:
    print("Recognition test stopped.")

finally:
    camera.release()
    cv2.destroyAllWindows()
    cv2.waitKey(1)
    print("Camera closed successfully!")
