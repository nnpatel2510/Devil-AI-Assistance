"""Local webcam hand tracking for the optional mouse gesture control."""

from __future__ import annotations

import time
import os


class HandMouseController:
    """Move the desktop pointer with an index finger and click with a pinch.

    The camera frame is processed locally by MediaPipe. The webcam stream is
    owned by the caller; this class only analyses frames and controls the mouse.
    """

    def __init__(self):
        import cv2
        import mediapipe as mp
        import pyautogui

        solutions = getattr(mp, "solutions", None)
        if solutions is None or not hasattr(solutions, "hands"):
            raise RuntimeError(
                "Hand control needs MediaPipe 0.10.x. Install it with "
                "pip install 'mediapipe<0.11'."
            )

        self._cv2 = cv2
        self._pyautogui = pyautogui
        self._screen_w, self._screen_h = pyautogui.size()
        if os.name == "nt":
            import ctypes
            self._move_pointer = ctypes.windll.user32.SetCursorPos
        else:
            self._move_pointer = pyautogui.moveTo
        self._hands = solutions.hands.Hands(
            static_image_mode=False,
            max_num_hands=1,
            model_complexity=0,
            min_detection_confidence=0.65,
            min_tracking_confidence=0.55,
        )
        self._smooth_x = None
        self._smooth_y = None
        self._pinching = False
        self._last_click = 0.0

    def process(self, frame):
        """Track one hand in a BGR frame and return the frame for the preview."""
        mirrored = self._cv2.flip(frame, 1)
        rgb = self._cv2.cvtColor(mirrored, self._cv2.COLOR_BGR2RGB)
        result = self._hands.process(rgb)
        hands = result.multi_hand_landmarks or []
        if not hands:
            self._pinching = False
            return frame

        points = hands[0].landmark
        index = points[8]
        thumb = points[4]

        # Keep an edge margin so the pointer cannot hit pyautogui's corner
        # failsafe while the hand is near the edge of the camera image.
        nx = min(0.94, max(0.06, index.x))
        ny = min(0.94, max(0.06, index.y))
        target_x = nx * (self._screen_w - 1)
        target_y = ny * (self._screen_h - 1)
        if self._smooth_x is None:
            self._smooth_x, self._smooth_y = target_x, target_y
        else:
            self._smooth_x = self._smooth_x * 0.68 + target_x * 0.32
            self._smooth_y = self._smooth_y * 0.68 + target_y * 0.32
        self._move_pointer(round(self._smooth_x), round(self._smooth_y))

        # A short thumb/index pinch clicks once. Holding the pinch does not
        # repeat, and releasing then pinching again makes the next click.
        pinch_distance = ((index.x - thumb.x) ** 2 +
                          (index.y - thumb.y) ** 2) ** 0.5
        pinching = pinch_distance < 0.045
        now = time.monotonic()
        if pinching and not self._pinching and now - self._last_click >= 0.25:
            self._pyautogui.click()
            self._last_click = now
        self._pinching = pinching

        # The camera feed displayed by JARVIS is unmirrored; flip the tracking
        # marker back so it appears over the hand in that preview.
        h, w = frame.shape[:2]
        marker_x = int((1.0 - index.x) * w)
        marker_y = int(index.y * h)
        self._cv2.circle(frame, (marker_x, marker_y), 9, (0, 220, 255), -1)
        return frame

    def close(self) -> None:
        try:
            self._hands.close()
        except Exception:
            pass
