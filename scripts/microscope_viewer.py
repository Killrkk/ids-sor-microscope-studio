"""
Live microscope viewer and operando reflectance (Delta R / R) logger
for IDS UI-5260CP-M-GL (1936 x 1216 monochrome GigE uEye camera).

Controls (in the OpenCV window):
  - Exposure / Gain sliders at top of window
  - Click and drag to select a measurement ROI (default: center 400x400 box)
  - 's' : Save current full-resolution frame to captures/
  - 'r' : Capture baseline reflectance R0 (enables live Delta R / R display)
  - 'l' : Start / stop CSV logging of timestamp, mean intensity R, and Delta R / R
  - 'a' : Reset ROI to center 400x400
  - 'q' or ESC : Quit
"""

import argparse
import csv
import ctypes
import datetime
import os
import time
import cv2
import numpy as np
from pyueye import ueye


class IDSMicroscope:
    def __init__(self, camera_id=0, exposure_ms=30.0, fps=15.0):
        self.hcam = ueye.HIDS(camera_id)
        ret = ueye.is_InitCamera(self.hcam, None)
        if ret != ueye.IS_SUCCESS:
            raise RuntimeError(f"is_InitCamera failed with code {ret}")

        self.sinfo = ueye.SENSORINFO()
        ueye.is_GetSensorInfo(self.hcam, self.sinfo)
        self.width = int(self.sinfo.nMaxWidth)
        self.height = int(self.sinfo.nMaxHeight)
        self.sensor_name = self.sinfo.strSensorName.decode(errors="ignore")

        ueye.is_SetDisplayMode(self.hcam, ueye.IS_SET_DM_DIB)
        ueye.is_SetColorMode(self.hcam, ueye.IS_CM_MONO8)
        self.bpp = 8

        self.mem_ptr = ueye.c_mem_p()
        self.mem_id = ueye.int()
        ueye.is_AllocImageMem(self.hcam, self.width, self.height, self.bpp, self.mem_ptr, self.mem_id)
        ueye.is_SetImageMem(self.hcam, self.mem_ptr, self.mem_id)

        self.pitch = ueye.INT()
        ueye.is_GetImageMemPitch(self.hcam, self.pitch)

        self.set_fps(fps)
        self.set_exposure(exposure_ms)
        self.set_gain(0)

    def set_fps(self, fps):
        actual = ueye.double()
        ueye.is_SetFrameRate(self.hcam, ueye.double(fps), actual)
        return float(actual.value)

    def set_exposure(self, ms):
        exp = ueye.double(max(0.1, float(ms)))
        ueye.is_Exposure(self.hcam, ueye.IS_EXPOSURE_CMD_SET_EXPOSURE, exp, ctypes.sizeof(exp))
        return float(exp.value)

    def set_gain(self, gain_pct):
        gain_pct = max(0, min(100, int(gain_pct)))
        ueye.is_SetHardwareGain(
            self.hcam,
            gain_pct,
            ueye.IS_IGNORE_PARAMETER,
            ueye.IS_IGNORE_PARAMETER,
            ueye.IS_IGNORE_PARAMETER,
        )

    def start_live(self):
        ret = ueye.is_CaptureVideo(self.hcam, ueye.IS_DONT_WAIT)
        if ret != ueye.IS_SUCCESS:
            raise RuntimeError(f"is_CaptureVideo failed with code {ret}")

    def grab_frame(self):
        arr = ueye.get_data(self.mem_ptr, self.width, self.height, self.bpp, int(self.pitch), copy=True)
        return np.reshape(arr, (self.height, self.width))

    def snap_single(self):
        ret = ueye.is_FreezeVideo(self.hcam, ueye.IS_WAIT)
        if ret != ueye.IS_SUCCESS:
            raise RuntimeError(f"is_FreezeVideo failed with code {ret}")
        return self.grab_frame()

    def close(self):
        ueye.is_StopLiveVideo(self.hcam, ueye.IS_FORCE_VIDEO_STOP)
        ueye.is_FreeImageMem(self.hcam, self.mem_ptr, self.mem_id)
        ueye.is_ExitCamera(self.hcam)


def main():
    parser = argparse.ArgumentParser(description="IDS UI-5260CP-M-GL Live Microscope Viewer & Delta R/R Logger")
    parser.add_argument("--exposure", type=float, default=30.0, help="Initial exposure in ms (default: 30)")
    parser.add_argument("--fps", type=float, default=15.0, help="Frame rate in fps (default: 15)")
    parser.add_argument("--snap", type=str, default=None, help="Capture a single image to this path and exit")
    args = parser.parse_args()

    cam = IDSMicroscope(exposure_ms=args.exposure, fps=args.fps)
    print(f"Connected: {cam.sensor_name} ({cam.width} x {cam.height})")

    try:
        if args.snap:
            frame = cam.snap_single()
            cv2.imwrite(args.snap, frame)
            print(f"Saved snapshot to {args.snap} (mean={frame.mean():.2f}, min={frame.min()}, max={frame.max()})")
            return

        os.makedirs("captures", exist_ok=True)
        cam.start_live()

        win = "IDS UI-5260CP-M-GL Microscope (s=save, r=baseline R0, l=log CSV, q=quit)"
        cv2.namedWindow(win, cv2.WINDOW_NORMAL)
        cv2.resizeWindow(win, 1100, 720)
        cv2.moveWindow(win, 80, 60)

        # Ensure the Win32 window is shown and brought to the front even if launched from a background shell
        hwnd = ctypes.windll.user32.FindWindowW(None, win)
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 1)  # SW_SHOWNORMAL
            ctypes.windll.user32.SetForegroundWindow(hwnd)
        print(f"Live viewer window opened (hwnd={hwnd})", flush=True)

        state = {
            "exposure_ms": args.exposure,
            "gain": 0,
            "roi": [cam.width // 2 - 200, cam.height // 2 - 200, cam.width // 2 + 200, cam.height // 2 + 200],
            "dragging": False,
            "drag_start": None,
            "r0": None,
            "logging": False,
            "csv_file": None,
            "csv_writer": None,
            "log_t0": None,
            "log_path": None,
        }

        def on_exposure(val):
            state["exposure_ms"] = cam.set_exposure(max(1, val))

        def on_gain(val):
            state["gain"] = val
            cam.set_gain(val)

        def on_mouse(event, x, y, flags, param):
            if event == cv2.EVENT_LBUTTONDOWN:
                state["dragging"] = True
                state["drag_start"] = (x, y)
            elif event == cv2.EVENT_MOUSEMOVE and state["dragging"]:
                x0, y0 = state["drag_start"]
                x1, y1 = max(0, min(cam.width - 1, x)), max(0, min(cam.height - 1, y))
                if abs(x1 - x0) > 10 and abs(y1 - y0) > 10:
                    state["roi"] = [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)]
            elif event == cv2.EVENT_LBUTTONUP:
                state["dragging"] = False

        cv2.createTrackbar("Exposure (ms)", win, int(args.exposure), 200, on_exposure)
        cv2.createTrackbar("Gain (%)", win, 0, 100, on_gain)
        cv2.setMouseCallback(win, on_mouse)

        while True:
            frame = cam.grab_frame()
            x0, y0, x1, y1 = state["roi"]
            roi_patch = frame[y0:y1, x0:x1]
            r_mean = float(roi_patch.mean()) if roi_patch.size else float(frame.mean())
            r_std = float(roi_patch.std()) if roi_patch.size else float(frame.std())

            drr = None
            if state["r0"] is not None and state["r0"] > 0:
                drr = (r_mean - state["r0"]) / state["r0"]

            if state["logging"] and state["csv_writer"] is not None:
                now = time.time()
                state["csv_writer"].writerow([
                    datetime.datetime.now().isoformat(timespec="milliseconds"),
                    f"{now - state['log_t0']:.3f}",
                    f"{r_mean:.4f}",
                    f"{r_std:.4f}",
                    f"{drr:.6e}" if drr is not None else "",
                    f"{state['exposure_ms']:.2f}",
                    state["gain"],
                ])

            display = cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR)
            cv2.rectangle(display, (x0, y0), (x1, y1), (0, 255, 0), 2)

            hud1 = f"ROI Mean R: {r_mean:6.2f} +/- {r_std:5.2f} | Exp: {state['exposure_ms']:.1f} ms | Gain: {state['gain']}%"
            hud2 = f"Delta R/R: {drr:+.4e} (R0={state['r0']:.2f})" if drr is not None else "Press 'r' to set baseline R0"
            if state["logging"]:
                hud2 += "   [REC]"

            cv2.putText(display, hud1, (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 255, 255), 2)
            cv2.putText(display, hud2, (20, 80), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 255, 0) if not state["logging"] else (0, 0, 255), 2)

            cv2.imshow(win, display)
            key = cv2.waitKey(30) & 0xFF

            if key in (ord("q"), 27):
                break
            elif key == ord("s"):
                ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                path = os.path.join("captures", f"microscope_{ts}.png")
                cv2.imwrite(path, frame)
                print(f"Saved {path}")
            elif key == ord("r"):
                state["r0"] = r_mean
                print(f"Baseline R0 set to {r_mean:.4f}")
            elif key == ord("a"):
                state["roi"] = [cam.width // 2 - 200, cam.height // 2 - 200, cam.width // 2 + 200, cam.height // 2 + 200]
            elif key == ord("l"):
                if not state["logging"]:
                    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                    path = os.path.join("captures", f"reflectance_log_{ts}.csv")
                    f = open(path, "w", newline="")
                    w = csv.writer(f)
                    w.writerow(["timestamp", "elapsed_s", "roi_mean_R", "roi_std", "delta_R_over_R", "exposure_ms", "gain_pct"])
                    state["csv_file"] = f
                    state["csv_writer"] = w
                    state["log_t0"] = time.time()
                    state["log_path"] = path
                    state["logging"] = True
                    print(f"Logging started -> {path}")
                else:
                    state["csv_file"].close()
                    state["csv_file"] = None
                    state["csv_writer"] = None
                    state["logging"] = False
                    print(f"Logging stopped -> {state['log_path']}")

        if state["csv_file"] is not None:
            state["csv_file"].close()
        cv2.destroyAllWindows()
    finally:
        cam.close()


if __name__ == "__main__":
    main()
