
import cv2

camera = cv2.VideoCapture(0)

if not camera.isOpened():
    print("ERROR: Camera could not be opened!")
    exit()

print("Camera connected successfully!")
print("Press Q or ESC to close the camera.")
print("You can also click the X button.")

window_name = "Camera Test"
cv2.namedWindow(window_name, cv2.WINDOW_NORMAL)

try:
    while True:
        success, frame = camera.read()

        if not success:
            print("Could not read camera frame.")
            break

        cv2.imshow(window_name, frame)

        key = cv2.waitKey(10) & 0xFF

        # Q, q or ESC
        if key == ord("q") or key == 27:
            print("Camera closed successfully!")
            break

        # Check whether X button was clicked
        try:
            if cv2.getWindowProperty(
                window_name,
                cv2.WND_PROP_VISIBLE
            ) < 1:
                print("Camera window closed!")
                break
        except cv2.error:
            break

except KeyboardInterrupt:
    print("Camera stopped!")

finally:
    camera.release()
    cv2.destroyAllWindows()
    cv2.waitKey(1)
    print("Camera released successfully!")
