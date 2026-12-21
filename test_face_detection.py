
import cv2

MODEL_PATH = "models/face_detection_yunet_2023mar.onnx"

camera = cv2.VideoCapture(0)

if not camera.isOpened():
    print("Camera could not be opened!")
    exit()

detector = cv2.FaceDetectorYN_create(
    MODEL_PATH,
    "",
    (320, 320),
    0.7,
    0.3,
    5000
)

print("Face Detection Started!")
print("Press Q or ESC to close.")

window_name = "AI Face Detection"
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

        if faces is not None:
            for face in faces:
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
                    "Face Detected",
                    (x, max(25, y - 10)),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.7,
                    (0, 255, 0),
                    2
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
    print("Detection stopped.")

finally:
    camera.release()
    cv2.destroyAllWindows()
    cv2.waitKey(1)
    print("Camera closed successfully!")
