
import cv2
import tkinter as tk
from tkinter import filedialog

MODEL_PATH = "models/face_detection_yunet_2023mar.onnx"

root = tk.Tk()
root.withdraw()

photo_path = filedialog.askopenfilename(
    title="Select registered voter photo",
    filetypes=[("Images", "*.jpg *.jpeg *.png")]
)

root.destroy()

if not photo_path:
    print("No photo selected.")
    raise SystemExit

image = cv2.imread(photo_path)

if image is None:
    print("ERROR: Photo could not be opened.")
    raise SystemExit

height, width = image.shape[:2]

print("Photo loaded successfully!")
print("Photo size:", width, "x", height)

detector = cv2.FaceDetectorYN_create(
    MODEL_PATH,
    "",
    (width, height),
    0.5,
    0.3,
    5000
)

_, faces = detector.detect(image)

if faces is None:
    print("RESULT: No face detected.")
else:
    print("RESULT: Face detected!")
    print("Number of faces:", len(faces))

    for face in faces:
        print("Face confidence:", round(float(face[14]), 4))

cv2.imshow("Selected Reference Photo", image)
print("Press Q to close the photo window.")

while True:
    if cv2.waitKey(10) & 0xFF in (ord("q"), 27):
        break

    if cv2.getWindowProperty(
        "Selected Reference Photo",
        cv2.WND_PROP_VISIBLE
    ) < 1:
        break

cv2.destroyAllWindows()
cv2.waitKey(1)
