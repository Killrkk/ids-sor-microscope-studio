"""
IDS SOR Microscope Studio — Operando ALD & Surface Optical Reflectometry Suite
Compatible with IDS uEye GigE/USB cameras (e.g., UI-5260CP-M-GL) on Windows 10/11.
Falls back cleanly to Interactive Demo Mode when no IDS camera or driver is attached.
"""

import argparse
import collections
import csv
import ctypes
import datetime
import json
import math
import os
import socket
import sys
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import cv2
import numpy as np
import tifffile

APP_NAME = "IDS SOR Microscope Studio"
APP_VERSION = "2.0.0"

# Lazy/safe import of pyueye so the EXE runs cleanly even on PCs without IDS Software Suite yet
UEYE_AVAILABLE = False
UEYE_IMPORT_ERROR = ""
try:
    from pyueye import ueye  # type: ignore
    UEYE_AVAILABLE = True
except Exception as exc:
    ueye = None
    UEYE_IMPORT_ERROR = str(exc)


def resource_path(rel_path: str) -> str:
    """Resolve bundled resource path both in source checkout and PyInstaller EXE."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel_path)


def default_data_dir() -> str:
    docs = os.path.join(os.path.expanduser("~"), "Documents")
    if os.path.isdir(docs):
        return os.path.join(docs, "IDS_SOR_Microscope_Data")
    return os.path.join(os.path.expanduser("~"), "IDS_SOR_Microscope_Data")


def sanitize_name(name: str) -> str:
    cleaned = "".join(ch if (ch.isalnum() or ch in ("-", "_")) else "_" for ch in (name or "").strip())
    return cleaned[:64] or "ALD_Experiment"


def find_free_port(host: str, preferred: int) -> int:
    for port in range(preferred, preferred + 30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, port))
                return port
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((host, 0))
        return s.getsockname()[1]


def list_ids_cameras() -> list:
    if not UEYE_AVAILABLE:
        return []
    try:
        n_cams = ueye.INT()
        if ueye.is_GetNumberOfCameras(n_cams) != ueye.IS_SUCCESS or n_cams.value <= 0:
            return []
        cam_list = ueye.UEYE_CAMERA_LIST(ueye.UEYE_CAMERA_INFO * n_cams.value)
        cam_list.dwCount = n_cams.value
        if ueye.is_GetCameraList(cam_list) != ueye.IS_SUCCESS:
            return []
        out = []
        for i in range(int(cam_list.dwCount)):
            c = cam_list.uci[i]
            out.append({
                "index": i,
                "camera_id": int(c.dwCameraID),
                "device_id": int(c.dwDeviceID),
                "model": c.Model.decode(errors="ignore").strip(),
                "serial": c.SerNo.decode(errors="ignore").strip(),
                "in_use": bool(int(c.dwInUse)),
                "status": int(c.dwStatus),
            })
        return out
    except Exception:
        return []


def compute_focus_score(patch_float: np.ndarray) -> float:
    """Combined Laplacian variance + Tenengrad focus score inside ROI."""
    if patch_float.size < 64:
        return 0.0
    h, w = patch_float.shape
    if max(h, w) > 512:
        scale = 512.0 / max(h, w)
        patch_float = cv2.resize(patch_float, (max(8, int(w * scale)), max(8, int(h * scale))), interpolation=cv2.INTER_AREA)
    gx = cv2.Sobel(patch_float, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(patch_float, cv2.CV_32F, 0, 1, ksize=3)
    tenengrad = float(np.mean(gx * gx + gy * gy))
    lap = cv2.Laplacian(patch_float, cv2.CV_32F, ksize=3)
    lap_var = float(lap.var())
    return math.sqrt(max(0.0, tenengrad + lap_var))


class DemoCameraSource:
    """Synthetic ALD / 2D-SOR microscope simulator when no physical IDS camera is connected."""

    def __init__(self, width=1936, height=1216):
        self.width = width
        self.height = height
        self.sensor = "Demo Simulator (No IDS Camera)"
        self.serial = "SIM-000000"
        self.ip = "offline"
        self.link_speed_mbps = 0
        self.temp_c = None
        self.bit_depth = 8
        self.max_val = 255.0
        self.exposure_ms = 30.0
        self.exp_min = 0.5
        self.exp_max = 200.0
        self.gain = 0
        self.pixel_clock = 40
        self.target_fps = 15.0
        self._t0 = time.time()
        self._ald_thickness_shift = 0.0
        self._rng = np.random.default_rng(42)

        # Precompute static synthetic wafer + micro-features (at half-res for speed, upscaled cleanly)
        yy, xx = np.mgrid[0:304, 0:484].astype(np.float32)
        cx, cy = 242.0, 152.0
        vignette = 1.0 - 0.18 * (((xx - cx) / 260.0) ** 2 + ((yy - cy) / 180.0) ** 2)
        # Simulated circular substrate pad + micro-grid scratches for focusing
        sample_region = ((xx - cx) ** 2 + (yy - cy) ** 2 < 105.0 ** 2).astype(np.float32)
        rings = 0.04 * np.sin(np.hypot(xx - cx, yy - cy) * 0.28) * sample_region
        grid = 0.05 * ((np.abs(np.sin(xx * 0.18)) > 0.985) | (np.abs(np.sin(yy * 0.18)) > 0.985)).astype(np.float32)
        self._base_small = np.clip((0.42 + 0.18 * sample_region + rings - grid) * vignette, 0.05, 0.95)
        self._sample_mask_small = sample_region

    def set_bit_depth(self, bits: int):
        self.bit_depth = 12 if int(bits) == 12 else 8
        self.max_val = 4095.0 if self.bit_depth == 12 else 255.0

    def set_exposure(self, ms: float) -> float:
        self.exposure_ms = max(self.exp_min, min(self.exp_max, float(ms)))
        return self.exposure_ms

    def set_gain(self, gain_pct: int) -> int:
        self.gain = max(0, min(100, int(gain_pct)))
        return self.gain

    def set_fps(self, fps: float) -> float:
        self.target_fps = max(1.0, min(30.0, float(fps)))
        return self.target_fps

    def set_pixel_clock(self, mhz: int) -> int:
        self.pixel_clock = max(10, min(120, int(mhz)))
        return self.pixel_clock

    def trigger_ald_pulse(self, delta_pct: float = 0.4):
        self._ald_thickness_shift += delta_pct / 100.0

    def read_temperature(self):
        return None

    def grab_frame(self) -> np.ndarray:
        t = time.time() - self._t0
        lamp_drift = 1.0 + 0.0025 * math.sin(t * 0.35)
        scale = (self.exposure_ms / 30.0) * (1.0 + self.gain * 0.02) * lamp_drift
        frame_small = self._base_small * (1.0 + self._ald_thickness_shift * self._sample_mask_small) * scale
        noise = self._rng.normal(0.0, 0.004 * (1.0 + self.gain * 0.015), frame_small.shape).astype(np.float32)
        frame_small = np.clip((frame_small + noise) * self.max_val, 0.0, self.max_val)
        full = cv2.resize(frame_small, (self.width, self.height), interpolation=cv2.INTER_LINEAR)
        if self.bit_depth == 12:
            return full.astype(np.uint16)
        return full.astype(np.uint8)

    def close(self):
        pass


class IDSCameraSource:
    """Real IDS uEye camera backend supporting 8-bit and true 12-bit acquisition."""

    def __init__(self, device_id: int = 0, bit_depth: int = 8, exposure_ms: float = 30.0, fps: float = 15.0):
        if not UEYE_AVAILABLE:
            raise RuntimeError(f"IDS uEye SDK not available: {UEYE_IMPORT_ERROR}")

        self.hcam = ueye.HIDS((device_id | ueye.IS_USE_DEVICE_ID | ueye.IS_ALLOW_STARTER_FW_UPLOAD) if device_id else (0 | ueye.IS_ALLOW_STARTER_FW_UPLOAD))
        ret = ueye.is_InitCamera(self.hcam, None)
        if ret != ueye.IS_SUCCESS:
            err_names = [k for k, v in vars(ueye).items() if v == ret and k.startswith("IS_")]
            raise RuntimeError(f"is_InitCamera failed ({ret}: {', '.join(err_names) or 'UNKNOWN'})")

        sinfo = ueye.SENSORINFO()
        ueye.is_GetSensorInfo(self.hcam, sinfo)
        cinfo = ueye.CAMINFO()
        ueye.is_GetCameraInfo(self.hcam, cinfo)

        self.width = int(sinfo.nMaxWidth)
        self.height = int(sinfo.nMaxHeight)
        self.sensor = sinfo.strSensorName.decode(errors="ignore").strip() or "IDS uEye"
        self.serial = cinfo.SerNo.decode(errors="ignore").strip() or "Unknown"
        self.device_id = device_id
        self.ip = ""
        self.link_speed_mbps = 0
        self.temp_c = None
        self._query_eth_metadata()

        ueye.is_SetDisplayMode(self.hcam, ueye.IS_SET_DM_DIB)
        self.mem_ptr = None
        self.mem_id = None
        self.pitch = 0
        self.bit_depth = 8
        self.max_val = 255.0
        self._capturing = False

        self.pixel_clock = self._get_pixel_clock()
        self.target_fps = self.set_fps(fps)
        self.exp_min, self.exp_max = self._get_exposure_range()
        self.exposure_ms = self.set_exposure(exposure_ms)
        self.gain = self.set_gain(0)

        self.set_bit_depth(bit_depth)

    def _query_eth_metadata(self):
        try:
            dll = ctypes.WinDLL("uEye_api_64.dll")
            info = ueye.UEYE_ETH_DEVICE_INFO()
            dev_handle = ctypes.c_uint(self.device_id | ueye.IS_USE_DEVICE_ID) if self.device_id else self.hcam
            ret = dll.is_GetEthDeviceInfo(dev_handle, ctypes.byref(info), ctypes.c_uint(ctypes.sizeof(info)))
            if ret == 0:
                hb = info.infoDevHeartbeat
                b = hb.ipcfgCurrentIpCfg.ipAddress.by
                self.ip = f"{int(b.by1)}.{int(b.by2)}.{int(b.by3)}.{int(b.by4)}"
                self.link_speed_mbps = int(hb.wLinkSpeed_Mb)
                raw_t = int(hb.wTemperature)
                if raw_t > 0:
                    # IDS uEye heartbeat temperature format: bits 10..4 = integer degC, bits 3..0 = 1/16 degC
                    temp_c = (raw_t & 0x07FF) / 16.0
                    if raw_t & 0x8000:
                        temp_c = -temp_c
                    if -20.0 < temp_c < 110.0:
                        self.temp_c = round(temp_c, 1)
        except Exception:
            pass

    def read_temperature(self):
        try:
            val = ueye.double()
            ret = ueye.is_DeviceFeature(
                self.hcam,
                ueye.IS_DEVICE_FEATURE_CMD_GET_TEMPERATURE,
                val,
                ctypes.sizeof(val),
            )
            if ret == ueye.IS_SUCCESS and -40.0 < float(val.value) < 120.0:
                self.temp_c = round(float(val.value), 1)
                return self.temp_c
        except Exception:
            pass
        self._query_eth_metadata()
        return self.temp_c

    def _get_pixel_clock(self) -> int:
        pclk = ueye.UINT()
        ueye.is_PixelClock(self.hcam, ueye.IS_PIXELCLOCK_CMD_GET, pclk, ctypes.sizeof(pclk))
        return int(pclk.value)

    def set_pixel_clock(self, mhz: int) -> int:
        rng = (ueye.UINT * 3)()
        if ueye.is_PixelClock(self.hcam, ueye.IS_PIXELCLOCK_CMD_GET_RANGE, rng, ctypes.sizeof(rng)) == ueye.IS_SUCCESS:
            lo, hi = int(rng[0]), int(rng[1])
            mhz = max(lo, min(hi, int(mhz)))
        val = ueye.UINT(int(mhz))
        ueye.is_PixelClock(self.hcam, ueye.IS_PIXELCLOCK_CMD_SET, val, ctypes.sizeof(val))
        self.pixel_clock = self._get_pixel_clock()
        self.exp_min, self.exp_max = self._get_exposure_range()
        return self.pixel_clock

    def _get_exposure_range(self):
        rng = (ueye.double * 3)()
        ret = ueye.is_Exposure(self.hcam, ueye.IS_EXPOSURE_CMD_GET_EXPOSURE_RANGE, rng, ctypes.sizeof(rng))
        if ret == ueye.IS_SUCCESS:
            return max(0.05, float(rng[0])), min(2000.0, max(1.0, float(rng[1])))
        return 0.1, 200.0

    def set_fps(self, fps: float) -> float:
        actual = ueye.double()
        ueye.is_SetFrameRate(self.hcam, ueye.double(max(0.5, min(60.0, float(fps)))), actual)
        self.target_fps = float(actual.value)
        self.exp_min, self.exp_max = self._get_exposure_range()
        return self.target_fps

    def set_exposure(self, ms: float) -> float:
        clamped = max(self.exp_min, min(self.exp_max, float(ms)))
        exp = ueye.double(clamped)
        ueye.is_Exposure(self.hcam, ueye.IS_EXPOSURE_CMD_SET_EXPOSURE, exp, ctypes.sizeof(exp))
        self.exposure_ms = float(exp.value)
        return self.exposure_ms

    def set_gain(self, gain_pct: int) -> int:
        gain_pct = max(0, min(100, int(gain_pct)))
        ueye.is_SetHardwareGain(
            self.hcam,
            gain_pct,
            ueye.IS_IGNORE_PARAMETER,
            ueye.IS_IGNORE_PARAMETER,
            ueye.IS_IGNORE_PARAMETER,
        )
        self.gain = gain_pct
        return self.gain

    def set_bit_depth(self, bits: int):
        bits = 12 if int(bits) == 12 else 8
        if self._capturing:
            ueye.is_StopLiveVideo(self.hcam, ueye.IS_FORCE_VIDEO_STOP)
            self._capturing = False
        if self.mem_ptr is not None and self.mem_id is not None:
            ueye.is_FreeImageMem(self.hcam, self.mem_ptr, self.mem_id)
            self.mem_ptr = None
            self.mem_id = None

        if bits == 12:
            ret = ueye.is_SetColorMode(self.hcam, ueye.IS_CM_MONO12)
            if ret != ueye.IS_SUCCESS:
                bits = 8
                ueye.is_SetColorMode(self.hcam, ueye.IS_CM_MONO8)
        else:
            ueye.is_SetColorMode(self.hcam, ueye.IS_CM_MONO8)

        bpp = 16 if bits == 12 else 8
        self.bit_depth = bits
        self.max_val = 4095.0 if bits == 12 else 255.0

        mem_ptr = ueye.c_mem_p()
        mem_id = ueye.int()
        ret = ueye.is_AllocImageMem(self.hcam, self.width, self.height, bpp, mem_ptr, mem_id)
        if ret != ueye.IS_SUCCESS:
            raise RuntimeError(f"is_AllocImageMem failed ({ret})")
        ueye.is_SetImageMem(self.hcam, mem_ptr, mem_id)
        pitch = ueye.INT()
        ueye.is_GetImageMemPitch(self.hcam, pitch)

        self.mem_ptr = mem_ptr
        self.mem_id = mem_id
        self.pitch = int(pitch.value)

        ret = ueye.is_CaptureVideo(self.hcam, ueye.IS_DONT_WAIT)
        if ret != ueye.IS_SUCCESS:
            raise RuntimeError(f"is_CaptureVideo failed ({ret})")
        self._capturing = True

    def grab_frame(self) -> np.ndarray:
        raw_bytes = ctypes.string_at(self.mem_ptr, self.height * self.pitch)
        if self.bit_depth == 12:
            arr = np.frombuffer(raw_bytes, dtype=np.uint16).reshape((self.height, self.pitch // 2))[:, : self.width]
            return np.bitwise_and(arr, 0x0FFF).copy()
        arr = np.frombuffer(raw_bytes, dtype=np.uint8).reshape((self.height, self.pitch))[:, : self.width]
        return arr.copy()

    def close(self):
        try:
            if self._capturing:
                ueye.is_StopLiveVideo(self.hcam, ueye.IS_FORCE_VIDEO_STOP)
            if self.mem_ptr is not None and self.mem_id is not None:
                ueye.is_FreeImageMem(self.hcam, self.mem_ptr, self.mem_id)
            ueye.is_ExitCamera(self.hcam)
        except Exception:
            pass


class MicroscopeStudioController:
    def __init__(self, data_dir: str, demo_only: bool = False):
        self.lock = threading.Lock()
        self.data_dir = data_dir
        os.makedirs(self.data_dir, exist_ok=True)

        self.mode = "demo"
        self.status_note = ""
        self.selected_device_id = 0
        self.cameras_found = []
        self.source = None

        # Processing & optical settings
        self.avg_frames = 1
        self._avg_buffer = collections.deque(maxlen=1)
        self.display_mode = "raw"  # raw | stretch | sor2d | saturation | inferno | viridis
        self.sor_range_pct = 2.0
        self.show_crosshair = False
        self.show_scalebar = True
        self.um_per_px = 0.50  # User-calibratable scale for Navitar zoom lens

        # Dual ROIs
        self.sample_roi = [768, 408, 1168, 808]
        self.ref_roi = [140, 140, 420, 420]
        self.use_ref_roi = False

        # Calibration frames (float32 in current sensor scale)
        self.dark_frame = None
        self.use_dark = False
        self.baseline_2d = None
        self.r0 = None

        # Live telemetry
        self.fps = 0.0
        self.r_sample = 0.0
        self.r_sample_std = 0.0
        self.r_ref = 0.0
        self.r_norm = 0.0
        self.drr = None
        self.noise_sigma = None
        self.focus_score = 0.0
        self.focus_peak = 0.0
        self.frame_min = 0
        self.frame_max = 0
        self.sat_pct = 0.0
        self.histogram = [0] * 64
        self.line_profile = []

        # Time-series & markers
        self._session_t0 = time.time()
        self.history = collections.deque(maxlen=3600)
        self.markers = collections.deque(maxlen=200)
        self._drr_window = collections.deque(maxlen=60)

        # Experiment logging & timelapse
        self.experiment_name = f"ALD_Run_{datetime.datetime.now().strftime('%Y%m%d')}"
        self.logging = False
        self.log_path = None
        self.log_rows = 0
        self._csv_file = None
        self._csv_writer = None
        self._log_t0 = None
        self._pending_marker = ""

        self.timelapse_active = False
        self.timelapse_interval_s = 5.0
        self.timelapse_format = "tiff"
        self.timelapse_count = 0
        self._timelapse_dir = None
        self._last_timelapse_t = 0.0

        self.latest_raw = np.zeros((1216, 1936), dtype=np.uint8)
        self.latest_avg = np.zeros((1216, 1936), dtype=np.float32)
        self.latest_preview_bgr = np.zeros((608, 968, 3), dtype=np.uint8)
        self.latest_jpeg = None
        self._running = True
        self._shutdown_cb = None

        self.connect_camera(device_id=0, demo_only=demo_only)
        self._thread = threading.Thread(target=self._capture_loop, daemon=True)
        self._thread.start()

    def connect_camera(self, device_id: int = 0, demo_only: bool = False):
        with self.lock:
            if self.source is not None:
                self.source.close()
                self.source = None

            self.cameras_found = [] if demo_only else list_ids_cameras()
            if not demo_only and UEYE_AVAILABLE and len(self.cameras_found) > 0:
                target_dev = device_id if device_id else self.cameras_found[0]["device_id"]
                try:
                    self.source = IDSCameraSource(device_id=target_dev, bit_depth=8, exposure_ms=30.0, fps=15.0)
                    self.mode = "live"
                    self.selected_device_id = target_dev
                    self.status_note = f"Connected to {self.source.sensor} (S/N {self.source.serial})"
                except Exception as exc:
                    self.source = DemoCameraSource()
                    self.mode = "demo"
                    self.status_note = f"Camera detected but could not open ({exc}). Running Demo Mode."
            else:
                self.source = DemoCameraSource()
                self.mode = "demo"
                if demo_only:
                    self.status_note = "Demo Simulator Mode active."
                elif not UEYE_AVAILABLE:
                    self.status_note = "IDS Software Suite (uEye driver) not installed on this PC — running Demo Mode."
                else:
                    self.status_note = "No IDS uEye camera detected — running Demo Mode. Plug in camera and click Rescan."

            w, h = self.source.width, self.source.height
            self.sample_roi = [w // 2 - 200, h // 2 - 200, w // 2 + 200, h // 2 + 200]
            self.ref_roi = [max(20, w // 12), max(20, h // 12), max(180, w // 4), max(180, h // 4)]
            self._avg_buffer.clear()
            self.dark_frame = None
            self.use_dark = False
            self.baseline_2d = None
            self.r0 = None
            self.focus_peak = 0.0
            self._drr_window.clear()

    def update_settings(self, payload: dict):
        with self.lock:
            src = self.source
            if "bit_depth" in payload and int(payload["bit_depth"]) != src.bit_depth:
                src.set_bit_depth(int(payload["bit_depth"]))
                self._avg_buffer.clear()
                self.dark_frame = None
                self.use_dark = False
                self.baseline_2d = None
                self.r0 = None
                self._drr_window.clear()
            if "pixel_clock" in payload:
                src.set_pixel_clock(int(payload["pixel_clock"]))
            if "target_fps" in payload:
                src.set_fps(float(payload["target_fps"]))
            if "exposure_ms" in payload:
                src.set_exposure(float(payload["exposure_ms"]))
            if "gain" in payload:
                src.set_gain(int(payload["gain"]))
            if "avg_frames" in payload:
                n = max(1, min(32, int(payload["avg_frames"])))
                if n != self.avg_frames:
                    self.avg_frames = n
                    self._avg_buffer = collections.deque(maxlen=n)
            if "display_mode" in payload and payload["display_mode"] in ("raw", "stretch", "sor2d", "saturation", "inferno", "viridis"):
                self.display_mode = payload["display_mode"]
            if "sor_range_pct" in payload:
                self.sor_range_pct = max(0.05, min(50.0, float(payload["sor_range_pct"])))
            if "show_crosshair" in payload:
                self.show_crosshair = bool(payload["show_crosshair"])
            if "show_scalebar" in payload:
                self.show_scalebar = bool(payload["show_scalebar"])
            if "um_per_px" in payload:
                self.um_per_px = max(0.001, min(1000.0, float(payload["um_per_px"])))
            if "use_ref_roi" in payload:
                new_val = bool(payload["use_ref_roi"])
                if new_val != self.use_ref_roi:
                    self.use_ref_roi = new_val
                    self.r0 = None
                    self._drr_window.clear()
            if "sample_roi" in payload and len(payload["sample_roi"]) == 4:
                self.sample_roi = self._clamp_roi(payload["sample_roi"])
                self.focus_peak = 0.0
            if "ref_roi" in payload and len(payload["ref_roi"]) == 4:
                self.ref_roi = self._clamp_roi(payload["ref_roi"])
            if "experiment_name" in payload:
                self.experiment_name = sanitize_name(str(payload["experiment_name"]))

    def _clamp_roi(self, roi):
        x0, y0, x1, y1 = [int(v) for v in roi]
        w, h = self.source.width, self.source.height
        x0 = max(0, min(w - 16, x0))
        y0 = max(0, min(h - 16, y0))
        x1 = max(x0 + 16, min(w, x1))
        y1 = max(y0 + 16, min(h, y1))
        return [x0, y0, x1, y1]

    def run_auto_exposure(self) -> dict:
        """One-shot iterative auto-exposure targeting ~68% full scale inside Sample ROI."""
        target = 0.68
        for _ in range(7):
            with self.lock:
                frame = self.source.grab_frame().astype(np.float32)
                x0, y0, x1, y1 = self.sample_roi
                mean_val = float(frame[y0:y1, x0:x1].mean())
                max_val = self.source.max_val
                cur_exp = self.source.exposure_ms
                exp_min, exp_max = self.source.exp_min, self.source.exp_max

                frac = mean_val / max_val
                if abs(frac - target) < 0.04:
                    break
                if frac < 0.005:
                    next_exp = min(exp_max, cur_exp * 3.0)
                else:
                    ratio = max(0.25, min(3.0, target / frac))
                    next_exp = max(exp_min, min(exp_max, cur_exp * ratio))
                self.source.set_exposure(next_exp)
            time.sleep(0.12)
        with self.lock:
            return {"ok": True, "exposure_ms": round(self.source.exposure_ms, 2)}

    def handle_dark_frame(self, action: str) -> dict:
        if action == "clear":
            with self.lock:
                self.dark_frame = None
                self.use_dark = False
                return {"ok": True, "has_dark": False, "use_dark": False}
        if action == "toggle":
            with self.lock:
                if self.dark_frame is not None:
                    self.use_dark = not self.use_dark
                return {"ok": True, "has_dark": self.dark_frame is not None, "use_dark": self.use_dark}
        # Capture 8-frame averaged dark frame
        frames = []
        for _ in range(8):
            with self.lock:
                frames.append(self.source.grab_frame().astype(np.float32))
            time.sleep(0.04)
        dark = np.mean(frames, axis=0).astype(np.float32)
        with self.lock:
            self.dark_frame = dark
            self.use_dark = True
            return {"ok": True, "has_dark": True, "use_dark": True, "dark_mean": round(float(dark.mean()), 2)}

    def handle_baseline(self, action: str) -> dict:
        with self.lock:
            if action == "clear":
                self.r0 = None
                self.baseline_2d = None
                self._drr_window.clear()
                return {"ok": True, "r0": None, "has_2d_baseline": False}
            frame = self.latest_avg.copy()
            if self.use_dark and self.dark_frame is not None:
                frame = np.maximum(frame - self.dark_frame, 0.0)
            self.baseline_2d = frame
            self.r0 = self.r_norm if self.use_ref_roi else self.r_sample
            self._drr_window.clear()
            return {"ok": True, "r0": self.r0, "has_2d_baseline": True}

    def add_marker(self, label: str) -> dict:
        label = (label or "Event").strip()[:48]
        with self.lock:
            t_rel = round(time.time() - self._session_t0, 2)
            self.markers.append({"t": t_rel, "label": label})
            self._pending_marker = label
            return {"ok": True, "t": t_rel, "label": label}

    def _exp_dir(self) -> str:
        d = os.path.join(self.data_dir, sanitize_name(self.experiment_name))
        os.makedirs(d, exist_ok=True)
        return d

    def save_snapshot(self, save_tiff: bool = True, annotated: bool = False) -> dict:
        with self.lock:
            raw = self.latest_raw.copy()
            preview = self.latest_preview_bgr.copy()
            bits = self.source.bit_depth
            meta = {
                "timestamp": datetime.datetime.now().isoformat(),
                "sensor": self.source.sensor,
                "serial": self.source.serial,
                "bit_depth": bits,
                "exposure_ms": self.source.exposure_ms,
                "gain_pct": self.source.gain,
                "avg_frames": self.avg_frames,
                "um_per_px": self.um_per_px,
                "sample_roi": self.sample_roi,
                "ref_roi": self.ref_roi,
                "use_ref_roi": self.use_ref_roi,
                "r_sample": self.r_sample,
                "r_ref": self.r_ref,
                "r0": self.r0,
                "drr": self.drr,
                "focus_score": self.focus_score,
            }

        exp_dir = self._exp_dir()
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        saved = []
        if save_tiff:
            tiff_path = os.path.join(exp_dir, f"frame_{ts}_{bits}bit.tiff")
            tifffile.imwrite(tiff_path, raw, metadata=meta)
            saved.append(os.path.relpath(tiff_path, self.data_dir))

        png_path = os.path.join(exp_dir, f"frame_{ts}.png")
        if annotated:
            cv2.imwrite(png_path, preview)
        else:
            img8 = (raw >> 4).astype(np.uint8) if raw.dtype == np.uint16 else raw
            cv2.imwrite(png_path, img8)
        saved.append(os.path.relpath(png_path, self.data_dir))
        return {"ok": True, "files": saved, "folder": exp_dir}

    def toggle_logging(self) -> dict:
        with self.lock:
            if not self.logging:
                exp_dir = self._exp_dir()
                ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                path = os.path.join(exp_dir, f"sor_log_{ts}.csv")
                meta_path = os.path.join(exp_dir, f"sor_meta_{ts}.json")
                with open(meta_path, "w", encoding="utf-8") as mf:
                    json.dump({
                        "app": f"{APP_NAME} v{APP_VERSION}",
                        "experiment": self.experiment_name,
                        "started_at": datetime.datetime.now().isoformat(),
                        "sensor": self.source.sensor,
                        "serial": self.source.serial,
                        "width": self.source.width,
                        "height": self.source.height,
                        "bit_depth": self.source.bit_depth,
                        "exposure_ms": self.source.exposure_ms,
                        "gain_pct": self.source.gain,
                        "avg_frames": self.avg_frames,
                        "um_per_px": self.um_per_px,
                        "sample_roi": self.sample_roi,
                        "ref_roi": self.ref_roi,
                        "use_ref_roi": self.use_ref_roi,
                        "use_dark": self.use_dark,
                    }, mf, indent=2)
                f = open(path, "w", newline="", encoding="utf-8")
                w = csv.writer(f)
                w.writerow([
                    "timestamp", "elapsed_s", "r_sample", "r_sample_std",
                    "r_ref", "r_norm", "delta_R_over_R", "noise_sigma_60",
                    "focus_score", "exposure_ms", "gain_pct", "bit_depth", "temp_c", "event_marker"
                ])
                self._csv_file = f
                self._csv_writer = w
                self._log_t0 = time.time()
                self.log_path = os.path.relpath(path, self.data_dir)
                self.log_rows = 0
                self.logging = True
            else:
                if self._csv_file is not None:
                    self._csv_file.close()
                self._csv_file = None
                self._csv_writer = None
                self.logging = False
            return {"ok": True, "logging": self.logging, "log_path": self.log_path, "log_rows": self.log_rows}

    def toggle_timelapse(self, interval_s: float = None, fmt: str = None) -> dict:
        with self.lock:
            if interval_s is not None:
                self.timelapse_interval_s = max(0.5, min(3600.0, float(interval_s)))
            if fmt in ("tiff", "png"):
                self.timelapse_format = fmt
            if not self.timelapse_active:
                ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                self._timelapse_dir = os.path.join(self._exp_dir(), f"timelapse_{ts}")
                os.makedirs(self._timelapse_dir, exist_ok=True)
                self.timelapse_count = 0
                self._last_timelapse_t = 0.0
                self.timelapse_active = True
            else:
                self.timelapse_active = False
            return {
                "ok": True,
                "timelapse_active": self.timelapse_active,
                "timelapse_interval_s": self.timelapse_interval_s,
                "timelapse_count": self.timelapse_count,
                "timelapse_dir": os.path.relpath(self._timelapse_dir, self.data_dir) if self._timelapse_dir else None,
            }

    def list_saved_files(self) -> list:
        files = []
        for root, _, names in os.walk(self.data_dir):
            for n in names:
                full = os.path.join(root, n)
                rel = os.path.relpath(full, self.data_dir).replace("\\", "/")
                st = os.stat(full)
                files.append({
                    "path": rel,
                    "size_kb": round(st.st_size / 1024.0, 1),
                    "mtime": datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                    "ts": st.st_mtime,
                })
        files.sort(key=lambda x: x["ts"], reverse=True)
        return files[:80]

    def _render_preview(self, corrected_float: np.ndarray, max_val: float, mode: str,
                        baseline_2d, sor_range_pct: float, show_crosshair: bool,
                        show_scalebar: bool, um_per_px: float) -> np.ndarray:
        pw, ph = 968, 608
        small = cv2.resize(corrected_float, (pw, ph), interpolation=cv2.INTER_AREA)

        if mode == "sor2d" and baseline_2d is not None:
            base_s = cv2.resize(baseline_2d, (pw, ph), interpolation=cv2.INTER_AREA)
            denom = np.maximum(base_s, max_val * 0.01)
            drr_map = (small - base_s) / denom * 100.0  # in %
            norm = np.clip((drr_map + sor_range_pct) / (2.0 * sor_range_pct), 0.0, 1.0)
            u8 = (norm * 255.0).astype(np.uint8)
            bgr = cv2.applyColorMap(u8, cv2.COLORMAP_TURBO)
            # Draw mini colorbar on right edge
            bar_h = 180
            grad = np.linspace(255, 0, bar_h, dtype=np.uint8).reshape(bar_h, 1)
            bar = cv2.applyColorMap(np.repeat(grad, 16, axis=1), cv2.COLORMAP_TURBO)
            bgr[24:24 + bar_h, pw - 28:pw - 12] = bar
            cv2.rectangle(bgr, (pw - 29, 23), (pw - 11, 24 + bar_h), (240, 240, 240), 1)
            cv2.putText(bgr, f"+{sor_range_pct:.2f}%", (pw - 96, 36), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1, cv2.LINE_AA)
            cv2.putText(bgr, "0%", (pw - 62, 24 + bar_h // 2 + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1, cv2.LINE_AA)
            cv2.putText(bgr, f"-{sor_range_pct:.2f}%", (pw - 96, 24 + bar_h), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1, cv2.LINE_AA)
        elif mode == "stretch":
            lo, hi = np.percentile(small, (1.0, 99.5))
            if hi - lo < 1e-3:
                u8 = np.clip(small / max_val * 255.0, 0, 255).astype(np.uint8)
            else:
                u8 = np.clip((small - lo) / (hi - lo) * 255.0, 0, 255).astype(np.uint8)
            bgr = cv2.cvtColor(u8, cv2.COLOR_GRAY2BGR)
        elif mode == "saturation":
            u8 = np.clip(small / max_val * 255.0, 0, 255).astype(np.uint8)
            bgr = cv2.cvtColor(u8, cv2.COLOR_GRAY2BGR)
            bgr[small >= max_val * 0.99] = (0, 0, 255)   # Saturated red
            bgr[small <= max_val * 0.005] = (230, 100, 0) # Crushed blue
        elif mode == "inferno":
            u8 = np.clip(small / max_val * 255.0, 0, 255).astype(np.uint8)
            bgr = cv2.applyColorMap(u8, cv2.COLORMAP_INFERNO)
        elif mode == "viridis":
            u8 = np.clip(small / max_val * 255.0, 0, 255).astype(np.uint8)
            bgr = cv2.applyColorMap(u8, cv2.COLORMAP_VIRIDIS)
        else:
            u8 = np.clip(small / max_val * 255.0, 0, 255).astype(np.uint8)
            bgr = cv2.cvtColor(u8, cv2.COLOR_GRAY2BGR)

        if show_crosshair:
            cv2.line(bgr, (pw // 2, 0), (pw // 2, ph), (90, 210, 255), 1)
            cv2.line(bgr, (0, ph // 2), (pw, ph // 2), (90, 210, 255), 1)

        if show_scalebar and um_per_px > 0:
            # Choose a clean human-friendly bar length (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000 um)
            sensor_px_per_preview = self.source.width / float(pw)
            target_um = 140 * sensor_px_per_preview * um_per_px
            nice_vals = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000]
            bar_um = min(nice_vals, key=lambda v: abs(v - target_um))
            bar_px = max(24, min(pw // 3, int(round(bar_um / (um_per_px * sensor_px_per_preview)))))
            x_end = pw - 22
            x_start = x_end - bar_px
            y_bar = ph - 22
            cv2.rectangle(bgr, (x_start - 6, y_bar - 26), (x_end + 6, y_bar + 10), (15, 20, 28), -1)
            cv2.line(bgr, (x_start, y_bar), (x_end, y_bar), (255, 255, 255), 3)
            label = f"{bar_um} um" if bar_um < 1000 else f"{bar_um / 1000:.1f} mm"
            cv2.putText(bgr, label, (x_start, y_bar - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA)

        return bgr

    def _capture_loop(self):
        last_fps_t = time.time()
        last_temp_t = 0.0
        frame_cnt = 0
        while self._running:
            t_start = time.time()
            try:
                with self.lock:
                    src = self.source
                    raw = src.grab_frame()
                    max_val = src.max_val
                    bits = src.bit_depth
                    if t_start - last_temp_t > 5.0:
                        src.read_temperature()
                        last_temp_t = t_start

                    raw_f = raw.astype(np.float32)
                    self._avg_buffer.append(raw_f)
                    avg_f = raw_f if len(self._avg_buffer) == 1 else np.mean(self._avg_buffer, axis=0, dtype=np.float32)

                    self.latest_raw = raw
                    self.latest_avg = avg_f

                    corrected = np.maximum(avg_f - self.dark_frame, 0.0) if (self.use_dark and self.dark_frame is not None) else avg_f

                    sx0, sy0, sx1, sy1 = self.sample_roi
                    s_patch = corrected[sy0:sy1, sx0:sx1]
                    r_sample = float(s_patch.mean()) if s_patch.size else float(corrected.mean())
                    r_sample_std = float(s_patch.std()) if s_patch.size else float(corrected.std())

                    rx0, ry0, rx1, ry1 = self.ref_roi
                    r_patch = corrected[ry0:ry1, rx0:rx1]
                    r_ref = float(r_patch.mean()) if r_patch.size else 1.0
                    r_norm = (r_sample / r_ref) if (self.use_ref_roi and r_ref > 1e-6) else r_sample

                    drr = None
                    if self.r0 is not None and self.r0 > 1e-6:
                        drr = (r_norm - self.r0) / self.r0
                        self._drr_window.append(drr)
                        self.noise_sigma = float(np.std(self._drr_window)) if len(self._drr_window) >= 5 else None
                    else:
                        self.noise_sigma = None

                    focus = compute_focus_score(s_patch)
                    if focus > self.focus_peak:
                        self.focus_peak = focus

                    self.r_sample = r_sample
                    self.r_sample_std = r_sample_std
                    self.r_ref = r_ref
                    self.r_norm = r_norm
                    self.drr = drr
                    self.focus_score = focus
                    self.frame_min = int(raw.min())
                    self.frame_max = int(raw.max())
                    self.sat_pct = float(np.mean(raw >= int(max_val * 0.99)) * 100.0)

                    # 64-bin histogram and horizontal line profile through Sample ROI center
                    hist, _ = np.histogram(raw, bins=64, range=(0, max_val + 1))
                    self.histogram = hist.tolist()
                    mid_y = (sy0 + sy1) // 2
                    prof = corrected[mid_y, sx0:sx1]
                    if prof.size > 120:
                        idx = np.linspace(0, prof.size - 1, 120).astype(int)
                        prof = prof[idx]
                    self.line_profile = [round(float(v), 2) for v in prof]

                    t_rel = round(t_start - self._session_t0, 2)
                    self.history.append({
                        "t": t_rel,
                        "r": round(r_sample, 4),
                        "r_ref": round(r_ref, 4),
                        "drr": round(drr, 7) if drr is not None else None,
                    })

                    marker = self._pending_marker
                    self._pending_marker = ""
                    if self.logging and self._csv_writer is not None:
                        self._csv_writer.writerow([
                            datetime.datetime.now().isoformat(timespec="milliseconds"),
                            f"{t_start - self._log_t0:.3f}",
                            f"{r_sample:.5f}",
                            f"{r_sample_std:.5f}",
                            f"{r_ref:.5f}",
                            f"{r_norm:.6f}",
                            f"{drr:.7e}" if drr is not None else "",
                            f"{self.noise_sigma:.7e}" if self.noise_sigma is not None else "",
                            f"{focus:.2f}",
                            f"{src.exposure_ms:.2f}",
                            src.gain,
                            bits,
                            src.temp_c if src.temp_c is not None else "",
                            marker,
                        ])
                        self.log_rows += 1
                        if self.log_rows % 10 == 0:
                            self._csv_file.flush()

                    # Automated timelapse stack save
                    if self.timelapse_active and self._timelapse_dir and (t_start - self._last_timelapse_t >= self.timelapse_interval_s):
                        self._last_timelapse_t = t_start
                        self.timelapse_count += 1
                        tl_name = f"tl_{self.timelapse_count:05d}_{datetime.datetime.now().strftime('%H%M%S')}"
                        tl_path = os.path.join(self._timelapse_dir, f"{tl_name}.{self.timelapse_format}")
                        if self.timelapse_format == "tiff":
                            tifffile.imwrite(tl_path, raw)
                        else:
                            img8 = (raw >> 4).astype(np.uint8) if raw.dtype == np.uint16 else raw
                            cv2.imwrite(tl_path, img8)

                    disp_mode = self.display_mode
                    base_2d = self.baseline_2d
                    sor_rng = self.sor_range_pct
                    cross = self.show_crosshair
                    sbar = self.show_scalebar
                    umpx = self.um_per_px

                preview_bgr = self._render_preview(corrected, max_val, disp_mode, base_2d, sor_rng, cross, sbar, umpx)
                ok, buf = cv2.imencode(".jpg", preview_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
                if ok:
                    with self.lock:
                        self.latest_preview_bgr = preview_bgr
                        self.latest_jpeg = buf.tobytes()

                frame_cnt += 1
                now = time.time()
                if now - last_fps_t >= 1.0:
                    with self.lock:
                        self.fps = frame_cnt / (now - last_fps_t)
                    frame_cnt = 0
                    last_fps_t = now
            except Exception as exc:
                with self.lock:
                    self.status_note = f"Capture warning: {exc}"
                time.sleep(0.2)

            elapsed = time.time() - t_start
            sleep_for = max(0.02, 0.065 - elapsed)
            time.sleep(sleep_for)

    def get_state(self, history_window_s: float = 120.0) -> dict:
        with self.lock:
            src = self.source
            now_rel = time.time() - self._session_t0
            if history_window_s > 0:
                cutoff = now_rel - history_window_s
                hist_pts = [p for p in self.history if p["t"] >= cutoff]
                marks = [m for m in self.markers if m["t"] >= cutoff]
            else:
                hist_pts = list(self.history)
                marks = list(self.markers)
            # Downsample chart points to <= 300 for ultra-smooth UI rendering
            if len(hist_pts) > 300:
                step = len(hist_pts) / 300.0
                hist_pts = [hist_pts[int(i * step)] for i in range(300)]

            return {
                "app_version": APP_VERSION,
                "mode": self.mode,
                "driver_available": UEYE_AVAILABLE,
                "status_note": self.status_note,
                "cameras": self.cameras_found,
                "selected_device_id": self.selected_device_id,
                "sensor": src.sensor,
                "serial": src.serial,
                "ip": src.ip,
                "link_speed_mbps": src.link_speed_mbps,
                "temp_c": src.temp_c,
                "width": src.width,
                "height": src.height,
                "fps": round(self.fps, 1),
                "target_fps": round(src.target_fps, 1),
                "bit_depth": src.bit_depth,
                "max_val": int(src.max_val),
                "exposure_ms": round(src.exposure_ms, 2),
                "exp_min": round(src.exp_min, 2),
                "exp_max": round(src.exp_max, 2),
                "gain": src.gain,
                "pixel_clock": src.pixel_clock,
                "avg_frames": self.avg_frames,
                "display_mode": self.display_mode,
                "sor_range_pct": self.sor_range_pct,
                "show_crosshair": self.show_crosshair,
                "show_scalebar": self.show_scalebar,
                "um_per_px": self.um_per_px,
                "sample_roi": self.sample_roi,
                "ref_roi": self.ref_roi,
                "use_ref_roi": self.use_ref_roi,
                "has_dark": self.dark_frame is not None,
                "use_dark": self.use_dark,
                "has_2d_baseline": self.baseline_2d is not None,
                "r_sample": round(self.r_sample, 3),
                "r_sample_std": round(self.r_sample_std, 3),
                "r_ref": round(self.r_ref, 3),
                "r_norm": round(self.r_norm, 5),
                "r0": round(self.r0, 5) if self.r0 is not None else None,
                "drr": self.drr,
                "noise_sigma": self.noise_sigma,
                "focus_score": round(self.focus_score, 1),
                "focus_peak": round(self.focus_peak, 1),
                "frame_min": self.frame_min,
                "frame_max": self.frame_max,
                "sat_pct": round(self.sat_pct, 2),
                "histogram": self.histogram,
                "line_profile": self.line_profile,
                "history": hist_pts,
                "markers": marks,
                "experiment_name": self.experiment_name,
                "logging": self.logging,
                "log_path": self.log_path,
                "log_rows": self.log_rows,
                "timelapse_active": self.timelapse_active,
                "timelapse_interval_s": self.timelapse_interval_s,
                "timelapse_format": self.timelapse_format,
                "timelapse_count": self.timelapse_count,
                "data_dir": self.data_dir,
            }

    def close(self):
        self._running = False
        time.sleep(0.1)
        with self.lock:
            if self._csv_file is not None:
                self._csv_file.close()
                self._csv_file = None
            if self.source is not None:
                self.source.close()
                self.source = None


CTRL: MicroscopeStudioController = None
UI_HTML_BYTES: bytes = b""
ICON_PNG_BYTES: bytes = b""


class StudioHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send_json(self, obj, status=200):
        data = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path in ("/", "/index.html"):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(UI_HTML_BYTES)))
            self.end_headers()
            self.wfile.write(UI_HTML_BYTES)
        elif path == "/icon.png":
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(ICON_PNG_BYTES)))
            self.end_headers()
            self.wfile.write(ICON_PNG_BYTES)
        elif path == "/api/state":
            win_s = float(qs.get("window", ["120"])[0])
            self._send_json(CTRL.get_state(history_window_s=win_s))
        elif path == "/api/files":
            self._send_json({"data_dir": CTRL.data_dir, "files": CTRL.list_saved_files()})
        elif path.startswith("/files/"):
            rel = urllib.parse.unquote(path[len("/files/"):])
            full = os.path.abspath(os.path.join(CTRL.data_dir, rel))
            if not full.startswith(os.path.abspath(CTRL.data_dir)) or not os.path.isfile(full):
                self.send_error(404)
                return
            with open(full, "rb") as f:
                data = f.read()
            ext = os.path.splitext(full)[1].lower()
            ctype = {
                ".png": "image/png",
                ".tiff": "image/tiff",
                ".tif": "image/tiff",
                ".csv": "text/csv; charset=utf-8",
                ".json": "application/json",
            }.get(ext, "application/octet-stream")
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Disposition", f'attachment; filename="{os.path.basename(full)}"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif path.startswith("/stream.mjpg"):
            self.send_response(200)
            self.send_header("Cache-Control", "no-cache, private")
            self.send_header("Pragma", "no-cache")
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.end_headers()
            try:
                while CTRL._running:
                    with CTRL.lock:
                        jpg = CTRL.latest_jpeg
                    if jpg is not None:
                        self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\n")
                        self.wfile.write(f"Content-Length: {len(jpg)}\r\n\r\n".encode("ascii"))
                        self.wfile.write(jpg)
                        self.wfile.write(b"\r\n")
                    time.sleep(0.06)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass
        else:
            self.send_error(404)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        body = self._read_json()

        if path == "/api/settings":
            CTRL.update_settings(body)
            self._send_json({"ok": True})
        elif path == "/api/auto_exposure":
            self._send_json(CTRL.run_auto_exposure())
        elif path == "/api/dark_frame":
            self._send_json(CTRL.handle_dark_frame(body.get("action", "capture")))
        elif path == "/api/baseline":
            self._send_json(CTRL.handle_baseline(body.get("action", "set")))
        elif path == "/api/focus_reset":
            with CTRL.lock:
                CTRL.focus_peak = 0.0
            self._send_json({"ok": True})
        elif path == "/api/marker":
            self._send_json(CTRL.add_marker(body.get("label", "Event")))
        elif path == "/api/snapshot":
            self._send_json(CTRL.save_snapshot(
                save_tiff=bool(body.get("save_tiff", True)),
                annotated=bool(body.get("annotated", False)),
            ))
        elif path == "/api/log":
            self._send_json(CTRL.toggle_logging())
        elif path == "/api/timelapse":
            self._send_json(CTRL.toggle_timelapse(
                interval_s=body.get("interval_s"),
                fmt=body.get("format"),
            ))
        elif path == "/api/camera/rescan":
            CTRL.connect_camera(
                device_id=int(body.get("device_id", 0)),
                demo_only=bool(body.get("demo_only", False)),
            )
            self._send_json({"ok": True, "mode": CTRL.mode, "status_note": CTRL.status_note})
        elif path == "/api/demo/pulse":
            with CTRL.lock:
                if isinstance(CTRL.source, DemoCameraSource):
                    CTRL.source.trigger_ald_pulse(float(body.get("delta_pct", 0.4)))
                    self._send_json({"ok": True})
                else:
                    self._send_json({"ok": False, "error": "Only available in Demo Mode"})
        elif path == "/api/shutdown":
            self._send_json({"ok": True})
            if CTRL._shutdown_cb:
                threading.Thread(target=CTRL._shutdown_cb, daemon=True).start()
        else:
            self.send_error(404)


def main():
    global CTRL, UI_HTML_BYTES, ICON_PNG_BYTES

    parser = argparse.ArgumentParser(description=f"{APP_NAME} v{APP_VERSION}")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data-dir", default=default_data_dir())
    parser.add_argument("--demo", action="store_true", help="Force offline Demo Simulator mode")
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open the web browser")
    args = parser.parse_args()

    os.makedirs(args.data_dir, exist_ok=True)
    if sys.stdout is None or sys.stderr is None:
        log_fp = open(os.path.join(args.data_dir, "studio_runtime.log"), "a", encoding="utf-8")
        if sys.stdout is None:
            sys.stdout = log_fp
        if sys.stderr is None:
            sys.stderr = log_fp

    with open(resource_path(os.path.join("ui", "index.html")), "rb") as f:
        UI_HTML_BYTES = f.read()
    icon_file = resource_path(os.path.join("assets", "icon.png"))
    if os.path.isfile(icon_file):
        with open(icon_file, "rb") as f:
            ICON_PNG_BYTES = f.read()

    port = find_free_port(args.host, args.port)
    url = f"http://{args.host}:{port}"

    CTRL = MicroscopeStudioController(data_dir=args.data_dir, demo_only=args.demo)
    server = ThreadingHTTPServer((args.host, port), StudioHandler)

    def shutdown_server():
        time.sleep(0.35)
        server.shutdown()

    CTRL._shutdown_cb = shutdown_server

    print(f"{APP_NAME} v{APP_VERSION}", flush=True)
    print(f"Camera Status: {CTRL.status_note}", flush=True)
    print(f"Data Folder:   {CTRL.data_dir}", flush=True)
    print(f"Web UI URL:    {url}", flush=True)

    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        CTRL.close()
        print("Camera released. Goodbye.", flush=True)


if __name__ == "__main__":
    main()
