import base64
import json
import math
import os
import queue
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
os.environ.setdefault("YOLO_CONFIG_DIR", str(BASE_DIR / "storage" / "app" / "private" / "yolo-config"))

import cv2
import numpy as np
from ultralytics import YOLO

try:
    import serial
    from serial.tools import list_ports
except ImportError:
    serial = None
    list_ports = None

HOST = "127.0.0.1"
PORT = int(os.environ.get("YOLO_SERVER_PORT", "8765"))
SERVER_VERSION = "2.3-stable"
TRACK_WARNING_GRACE_SECONDS = 0.0
REALTIME_PACE_STREAM = True

# --- LOCAL ESP32 USB SERIAL SETTINGS ---
ESP32_PORT = os.environ.get("ESP32_PORT", "").strip()
ESP32_BAUD_RATE = 115200
ESP32_RETRY_COOLDOWN_SECONDS = 8.0

# --- CCTV RTSP DEFAULTS ---
DEFAULT_RTSP_URL = os.environ.get(
    "CCTV_RTSP_URL",
    "rtsp://admin:Admin12345@192.168.1.55:554/Streaming/Channels/102",
)
DEFAULT_VEHICLE_WEIGHTS = os.environ.get(
    "YOLO_VEHICLE_WEIGHTS",
    str(BASE_DIR / "models" / "not_f_vehicle.pt"),
)
DEFAULT_POSE_WEIGHTS = os.environ.get(
    "YOLO_POSE_WEIGHTS",
    str(BASE_DIR / "models" / "keykey.pt"),
)
DEFAULT_ENGINE = os.environ.get("YOLO_ENGINE", "openvino")
DEFAULT_OPENVINO_CACHE = os.environ.get(
    "YOLO_OPENVINO_CACHE",
    str(BASE_DIR / "storage" / "app" / "private" / "yolo-openvino"),
)

SKELETON_EDGES = [
    (0, 1), (0, 2), (1, 3), (2, 4),
    (5, 6), (5, 7), (7, 9), (6, 8), (8, 10),
    (5, 11), (6, 12), (11, 12),
    (11, 13), (13, 15), (12, 14), (14, 16),
]

INTERVALS_CACHE_FILE = Path(__file__).resolve().parent / "last_warning_intervals.json"

MODEL_CACHE = {}
MODEL_CACHE_LOCK = threading.Lock()
INFERENCE_LOCK = threading.Lock()

_SERIAL_CONN = None
_SERIAL_LOCK = threading.Lock()
_LAST_SERIAL_FAIL_TIME = 0.0
_WARNING_QUEUE = queue.Queue()
_LAST_QUEUED_STATE = None
_STATE_LOCK = threading.Lock()
_PULSE_TIMER = None
_IS_STREAMING = False
_SAVED_INTERVALS = {"default": [], "by_name": {}}

_RTSP_LOCK = threading.Lock()
_RTSP_STOP_EVENT = threading.Event()
_RTSP_CURRENT_ROI = None
_LATEST_RAW_RTSP_FRAME = None
_RTSP_STATE = {
    "active": False,
    "connected": False,
    "warning_active": False,
    "pedestrian_detections": 0,
    "vehicle_detections": 0,
    "in_zone_count": 0,
    "recent_vehicles": [],
    "error": None,
}


def _load_saved_intervals():
    global _SAVED_INTERVALS
    try:
        if INTERVALS_CACHE_FILE.is_file():
            data = json.loads(INTERVALS_CACHE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                _SAVED_INTERVALS["default"] = data.get("default", [])
                _SAVED_INTERVALS["by_name"] = data.get("by_name", {})
    except Exception:
        pass


_load_saved_intervals()


def _find_esp32_port():
    if list_ports is None:
        return ESP32_PORT or None

    ports = list(list_ports.comports())
    available_devices = {p.device.upper(): p.device for p in ports}

    if ESP32_PORT and ESP32_PORT.upper() in available_devices:
        return available_devices[ESP32_PORT.upper()]

    keywords = ("cp210", "ch340", "ch910", "silicon labs", "usb-serial", "uart", "esp32")
    for p in ports:
        desc = f"{p.description} {p.manufacturer or ''}".lower()
        if any(k in desc for k in keywords):
            return p.device

    return ports[0].device if len(ports) == 1 else None


def _get_esp32_serial():
    global _SERIAL_CONN, _LAST_SERIAL_FAIL_TIME
    if serial is None:
        return None

    with _SERIAL_LOCK:
        if _SERIAL_CONN is not None and _SERIAL_CONN.is_open:
            return _SERIAL_CONN

        now = time.monotonic()
        if now - _LAST_SERIAL_FAIL_TIME < ESP32_RETRY_COOLDOWN_SECONDS:
            return None

        port = _find_esp32_port()
        if not port:
            _LAST_SERIAL_FAIL_TIME = now
            return None

        try:
            ser = serial.Serial()
            ser.port = port
            ser.baudrate = ESP32_BAUD_RATE
            ser.timeout = 1
            ser.write_timeout = 1
            ser.dtr = False
            ser.rts = False
            ser.open()
            time.sleep(1.2)
            _SERIAL_CONN = ser
            print(f"[ESP32 Serial] Connected on {port} ({ESP32_BAUD_RATE} baud)", flush=True)
            return _SERIAL_CONN
        except Exception as err:
            _LAST_SERIAL_FAIL_TIME = time.monotonic()
            print(f"[ESP32 Serial] Failed to open {port}: {err}", flush=True)
            _SERIAL_CONN = None
            return None


def _publish_warning_state(is_active):
    global _SERIAL_CONN, _LAST_SERIAL_FAIL_TIME
    command = "SLOWDOWN\n" if is_active else "OFF\n"

    ser = _get_esp32_serial()
    if ser is None:
        return

    try:
        with _SERIAL_LOCK:
            ser.write(command.encode("utf-8"))
            ser.flush()
        print(f"[ESP32 Serial] Sent -> {command.strip()}", flush=True)
    except Exception as err:
        print(f"[ESP32 Serial] Send error: {err}", flush=True)
        with _SERIAL_LOCK:
            try:
                if _SERIAL_CONN is not None:
                    _SERIAL_CONN.close()
            except Exception:
                pass
            _SERIAL_CONN = None
            _LAST_SERIAL_FAIL_TIME = time.monotonic()


def _arduino_worker_loop():
    while True:
        is_active = _WARNING_QUEUE.get()
        while not _WARNING_QUEUE.empty():
            try:
                is_active = _WARNING_QUEUE.get_nowait()
            except queue.Empty:
                break
        _publish_warning_state(is_active)


threading.Thread(target=_arduino_worker_loop, daemon=True).start()
threading.Thread(target=_get_esp32_serial, daemon=True).start()


def trigger_arduino_warning(is_active, force=False, pulse_ms=0):
    global _LAST_QUEUED_STATE, _PULSE_TIMER
    state = bool(is_active)
    with _STATE_LOCK:
        if _PULSE_TIMER is not None:
            _PULSE_TIMER.cancel()
            _PULSE_TIMER = None
        if not force and _LAST_QUEUED_STATE is state and pulse_ms <= 0:
            return
        _LAST_QUEUED_STATE = state
        if state and pulse_ms > 0:
            _PULSE_TIMER = threading.Timer(
                pulse_ms / 1000.0,
                trigger_arduino_warning,
                args=(False, True, 0),
            )
            _PULSE_TIMER.daemon = True
            _PULSE_TIMER.start()
    _WARNING_QUEUE.put(state)


def parse_polygon_roi(raw_roi):
    if not raw_roi:
        return [(0.25, 0.65), (0.75, 0.65), (0.82, 0.9), (0.18, 0.9)]
    parts = [float(item.strip()) for item in str(raw_roi).split(",") if item.strip()]
    if len(parts) == 4:
        x1, y1, x2, y2 = parts
        return [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
    if len(parts) >= 6 and len(parts) % 2 == 0:
        return [(parts[i], parts[i + 1]) for i in range(0, len(parts), 2)]
    return [(0.25, 0.65), (0.75, 0.65), (0.82, 0.9), (0.18, 0.9)]


def point_in_polygon(x, y, polygon):
    inside = False
    n = len(polygon)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        if abs(xi - x) < 1e-6 and abs(yi - y) < 1e-6:
            return True
        intersects = ((yi > y) != (yj > y)) and (
            x <= (xj - xi) * (y - yi) / ((yj - yi) or 1e-12) + xi
        )
        if intersects:
            inside = not inside
        j = i
    return inside


def pedestrian_foot_center(x1, y1, x2, y2, width, height):
    box_h = max(0.0, y2 - y1)
    foot_x = min(1.0, max(0.0, ((x1 + x2) / 2.0) / width))
    foot_y = min(1.0, max(0.0, (y2 - box_h * 0.03) / height))
    return foot_x, foot_y


def normalized_names(names):
    if isinstance(names, dict):
        return {int(class_id): str(name).strip().lower() for class_id, name in names.items()}
    return {class_id: str(name).strip().lower() for class_id, name in enumerate(names)}


def get_models(vehicle_weights, pose_weights, engine, openvino_cache, image_size):
    key = (str(vehicle_weights), str(pose_weights), engine, int(image_size))
    with MODEL_CACHE_LOCK:
        if key not in MODEL_CACHE:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            from process_video import load_openvino_model

            def load_one(weights_path, task):
                weights = Path(weights_path)
                if engine == "openvino":
                    return load_openvino_model(weights, Path(openvino_cache), int(image_size), task)
                return YOLO(str(weights), task=task)

            vehicle_model = load_one(vehicle_weights, "detect")
            pose_model = load_one(pose_weights, "pose")
            MODEL_CACHE[key] = (
                vehicle_model,
                pose_model,
                normalized_names(vehicle_model.names),
                normalized_names(pose_model.names),
            )
        return MODEL_CACHE[key]


def reset_trackers(*models):
    for model in models:
        predictor = getattr(model, "predictor", None)
        if predictor is not None and hasattr(predictor, "trackers"):
            for tracker in predictor.trackers:
                try:
                    tracker.reset()
                except Exception:
                    pass


def inference_frame_stride(video_fps, sample_fps):
    if sample_fps <= 0:
        return 1
    return max(1, round(video_fps / sample_fps))


def draw_annotated_frame(frame, detections, roi, warning_active):
    annotated = frame.copy()
    height, width = annotated.shape[:2]

    if roi and len(roi) >= 3:
        pts = np.array(
            [[round(nx * width), round(ny * height)] for nx, ny in roi],
            dtype=np.int32,
        )
        overlay = annotated.copy()
        fill_color = (68, 68, 239) if warning_active else (11, 158, 245)
        cv2.fillPoly(overlay, [pts], fill_color)
        cv2.addWeighted(overlay, 0.16, annotated, 0.84, 0, annotated)
        cv2.polylines(annotated, [pts], True, fill_color, 2, cv2.LINE_AA)

    for det in detections:
        x1, y1, x2, y2 = [round(v) for v in det["bbox"]]
        is_person = det["type"] == "person"
        color = (68, 68, 239) if (is_person and det.get("in_zone")) else ((248, 189, 56) if is_person else (21, 204, 250))
        cv2.rectangle(annotated, (x1, y1), (x2, y2), color, 2, cv2.LINE_AA)

        short_id = str(det["track_id"]).split("-")[-1] if det.get("track_id") else "-"
        label = f'{det["class"]} #{short_id} {round(det["confidence"] * 100)}%'
        cv2.putText(
            annotated,
            label,
            (max(4, x1), max(16, y1 - 6)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            color,
            1,
            cv2.LINE_AA,
        )

        kps = det.get("keypoints") or []
        for s_idx, e_idx in SKELETON_EDGES:
            if s_idx < len(kps) and e_idx < len(kps):
                s, e = kps[s_idx], kps[e_idx]
                if s[2] >= 0.25 and e[2] >= 0.25:
                    cv2.line(
                        annotated,
                        (round(s[0]), round(s[1])),
                        (round(e[0]), round(e[1])),
                        (238, 211, 34),
                        2,
                        cv2.LINE_AA,
                    )

    return annotated


def encode_jpeg_base64(frame, max_width=720, quality=68):
    h, w = frame.shape[:2]
    if w > max_width:
        scale = max_width / w
        frame = cv2.resize(frame, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, quality])
    return base64.b64encode(buf).decode("ascii") if ok else ""


class LiveDetectionHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        return

    def _send_cors_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _send_json(self, data, status=200):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self._send_cors_headers()
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self._send_cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)

        if parsed.path == "/health":
            esp32_port = _SERIAL_CONN.port if (_SERIAL_CONN is not None and _SERIAL_CONN.is_open) else None
            self._send_json({
                "status": "ok",
                "version": SERVER_VERSION,
                "cached_models": len(MODEL_CACHE),
                "esp32_port": esp32_port,
            })
            return

        if parsed.path == "/rtsp/status":
            with _RTSP_LOCK:
                snapshot = dict(_RTSP_STATE)
            self._send_json(snapshot)
            return

        if parsed.path == "/rtsp/snapshot":
            self._handle_rtsp_snapshot()
            return

        if parsed.path == "/rtsp/stream":
            params = urllib.parse.parse_qs(parsed.query)
            raw_roi = params.get("roi", [""])[0]
            confidence = float(params.get("confidence", ["0.25"])[0])
            self._handle_rtsp_mjpeg(raw_roi, confidence)
            return

        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        global _RTSP_CURRENT_ROI
        parsed = urllib.parse.urlparse(self.path)

        if parsed.path == "/warning":
            content_length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(content_length) if content_length > 0 else b"{}"
            payload = json.loads(raw_body.decode("utf-8"))
            active = bool(payload.get("active", False))
            pulse_ms = int(payload.get("pulse_ms", 0) or 0)
            force = bool(payload.get("force", False)) or pulse_ms > 0
            trigger_arduino_warning(active, force=force, pulse_ms=pulse_ms)

            esp32_connected = _SERIAL_CONN is not None and _SERIAL_CONN.is_open
            self._send_json({
                "ok": True,
                "active": active,
                "pulse_ms": pulse_ms,
                "esp32_connected": esp32_connected,
            })
            return

        if parsed.path == "/rtsp/roi":
            content_length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(content_length) if content_length > 0 else b"{}"
            payload = json.loads(raw_body.decode("utf-8"))
            raw_roi = payload.get("roi")
            if isinstance(raw_roi, list):
                flat = ",".join(str(coord) for pt in raw_roi for coord in pt)
                parsed_roi = parse_polygon_roi(flat)
            else:
                parsed_roi = parse_polygon_roi(raw_roi)
            with _RTSP_LOCK:
                _RTSP_CURRENT_ROI = parsed_roi
            self._send_json({"ok": True, "roi": parsed_roi})
            return

        if parsed.path == "/rtsp/stop":
            _RTSP_STOP_EVENT.set()
            trigger_arduino_warning(False, force=True)
            with _RTSP_LOCK:
                _RTSP_STATE["active"] = False
                _RTSP_STATE["connected"] = False
                _RTSP_STATE["warning_active"] = False
            self._send_json({"ok": True})
            return

        if parsed.path == "/playback":
            content_length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(content_length) if content_length > 0 else b"{}"
            payload = json.loads(raw_body.decode("utf-8"))
            current_time = float(payload.get("time", 0.0))
            playing = bool(payload.get("playing", False))
            video_name = Path(str(payload.get("src", ""))).name

            intervals = _SAVED_INTERVALS["by_name"].get(video_name) or _SAVED_INTERVALS["default"]
            active = False
            if playing and not _IS_STREAMING:
                for iv in intervals:
                    if float(iv["start_seconds"]) <= current_time <= float(iv["end_seconds"]):
                        active = True
                        break

            if not _IS_STREAMING:
                trigger_arduino_warning(active)

            self._send_json({"ok": True, "active": active})
            return

        if parsed.path != "/stream":
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        content_length = int(self.headers.get("Content-Length", "0"))
        raw_body = self.rfile.read(content_length)
        payload = json.loads(raw_body.decode("utf-8"))

        self.send_response(200)
        self._send_cors_headers()
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()

        def emit(event):
            line = (json.dumps(event) + "\n").encode("utf-8")
            chunk = f"{len(line):X}\r\n".encode("ascii") + line + b"\r\n"
            self.wfile.write(chunk)
            self.wfile.flush()

        try:
            self.run_stream(payload, emit)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception as error:
            try:
                emit({"type": "error", "message": str(error)})
            except Exception:
                pass
        finally:
            try:
                self.wfile.write(b"0\r\n\r\n")
                self.wfile.flush()
            except Exception:
                pass

    def _handle_rtsp_snapshot(self):
        with _RTSP_LOCK:
            cached = _LATEST_RAW_RTSP_FRAME.copy() if _LATEST_RAW_RTSP_FRAME is not None else None

        if cached is not None:
            h, w = cached.shape[:2]
            b64 = encode_jpeg_base64(cached, max_width=1280, quality=85)
            self._send_json({
                "ok": True,
                "frame_data_url": f"data:image/jpeg;base64,{b64}",
                "width": w,
                "height": h,
            })
            return

        os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "rtsp_transport;tcp|stimeout;5000000"
        cap = cv2.VideoCapture(DEFAULT_RTSP_URL, cv2.CAP_FFMPEG)
        if not cap.isOpened():
            self._send_json(
                {"ok": False, "error": "Hindi maka-connect sa CCTV camera para kumuha ng calibration frame (5s timeout)."},
                status=503,
            )
            return

        frame = None
        for _ in range(5):
            ok, grabbed = cap.read()
            if ok and grabbed is not None:
                frame = grabbed
                break
        cap.release()

        if frame is None:
            self._send_json(
                {"ok": False, "error": "Walang makuha na frame mula sa CCTV stream."},
                status=503,
            )
            return

        h, w = frame.shape[:2]
        b64 = encode_jpeg_base64(frame, max_width=1280, quality=85)
        self._send_json({
            "ok": True,
            "frame_data_url": f"data:image/jpeg;base64,{b64}",
            "width": w,
            "height": h,
        })

    def _handle_rtsp_mjpeg(self, raw_roi, confidence):
        global _RTSP_CURRENT_ROI, _LATEST_RAW_RTSP_FRAME
        _RTSP_STOP_EVENT.clear()
        roi = parse_polygon_roi(raw_roi)

        with _RTSP_LOCK:
            _RTSP_CURRENT_ROI = roi
            _RTSP_STATE.update({
                "active": True,
                "connected": False,
                "warning_active": False,
                "pedestrian_detections": 0,
                "vehicle_detections": 0,
                "in_zone_count": 0,
                "recent_vehicles": [],
                "error": None,
            })

        try:
            vehicle_model, pose_model, vehicle_classes, pose_classes = get_models(
                DEFAULT_VEHICLE_WEIGHTS,
                DEFAULT_POSE_WEIGHTS,
                DEFAULT_ENGINE,
                DEFAULT_OPENVINO_CACHE,
                640,
            )
            target_classes = {"person", "pedestrian"}
            matched_class_ids = [cid for cid, name in pose_classes.items() if name in target_classes]
        except Exception as err:
            with _RTSP_LOCK:
                _RTSP_STATE["active"] = False
                _RTSP_STATE["error"] = f"Model load error: {err}"
            self._send_json({"error": str(err)}, status=500)
            return

        os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "rtsp_transport;tcp|stimeout;5000000"
        cap = cv2.VideoCapture(DEFAULT_RTSP_URL, cv2.CAP_FFMPEG)
        if not cap.isOpened():
            with _RTSP_LOCK:
                _RTSP_STATE["active"] = False
                _RTSP_STATE["error"] = "Hindi maka-connect sa CCTV RTSP stream (5s timeout). I-check ang IP at network."
            self._send_json({"error": "Hindi maka-connect sa CCTV RTSP stream."}, status=503)
            return

        self.send_response(200)
        self._send_cors_headers()
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.end_headers()

        ped_total = 0
        veh_total = 0
        with INFERENCE_LOCK:
            reset_trackers(vehicle_model, pose_model)
            try:
                while not _RTSP_STOP_EVENT.is_set():
                    ok, frame = cap.read()
                    if not ok or frame is None:
                        time.sleep(0.1)
                        continue

                    with _RTSP_LOCK:
                        _LATEST_RAW_RTSP_FRAME = frame.copy()
                        active_roi = _RTSP_CURRENT_ROI or roi

                    height, width = frame.shape[:2]
                    detections = []
                    in_zone_count = 0
                    recent_vehicles = []

                    pose_res = pose_model.track(
                        frame, conf=confidence, imgsz=640, verbose=False, persist=True, tracker="bytetrack.yaml"
                    )[0]
                    veh_res = vehicle_model.track(
                        frame, conf=confidence, imgsz=640, verbose=False, persist=True, tracker="bytetrack.yaml"
                    )[0]

                    if pose_res.boxes is not None:
                        kp_xy = pose_res.keypoints.xy.cpu().numpy() if pose_res.keypoints is not None else None
                        kp_conf = (
                            pose_res.keypoints.conf.cpu().numpy()
                            if pose_res.keypoints is not None and pose_res.keypoints.conf is not None
                            else None
                        )
                        for idx, box in enumerate(pose_res.boxes):
                            cid = int(box.cls.item())
                            if cid not in matched_class_ids:
                                continue
                            x1, y1, x2, y2 = box.xyxy[0].tolist()
                            tid = int(box.id.item()) if box.id is not None else None
                            conf = float(box.conf.item())
                            pts = []
                            if kp_xy is not None and idx < len(kp_xy):
                                for p_idx, pt in enumerate(kp_xy[idx]):
                                    p_c = float(kp_conf[idx][p_idx]) if kp_conf is not None else 1.0
                                    pts.append([round(float(pt[0]), 1), round(float(pt[1]), 1), round(p_c, 2)])
                            fx, fy = pedestrian_foot_center(x1, y1, x2, y2, width, height)
                            in_zone = point_in_polygon(fx, fy, active_roi)
                            if in_zone:
                                in_zone_count += 1
                                ped_total += 1
                            detections.append({
                                "track_id": f"person-{tid}" if tid is not None else None,
                                "type": "person",
                                "class": pose_classes[cid],
                                "confidence": round(conf, 3),
                                "bbox": [x1, y1, x2, y2],
                                "keypoints": pts,
                                "in_zone": in_zone,
                            })

                    if veh_res.boxes is not None:
                        for box in veh_res.boxes:
                            cid = int(box.cls.item())
                            x1, y1, x2, y2 = box.xyxy[0].tolist()
                            tid = int(box.id.item()) if box.id is not None else None
                            conf = float(box.conf.item())
                            veh_total += 1
                            v_info = {
                                "track_id": f"vehicle-{tid}" if tid is not None else None,
                                "type": "vehicle",
                                "class": vehicle_classes[cid],
                                "confidence": round(conf, 3),
                                "bbox": [x1, y1, x2, y2],
                                "keypoints": [],
                                "in_zone": False,
                            }
                            detections.append(v_info)
                            recent_vehicles.append({
                                "track_id": v_info["track_id"],
                                "class": v_info["class"],
                                "confidence": round(conf * 100, 1),
                            })

                    warning_active = in_zone_count > 0
                    trigger_arduino_warning(warning_active)

                    with _RTSP_LOCK:
                        _RTSP_STATE.update({
                            "active": True,
                            "connected": True,
                            "warning_active": warning_active,
                            "pedestrian_detections": ped_total,
                            "vehicle_detections": veh_total,
                            "in_zone_count": in_zone_count,
                            "recent_vehicles": recent_vehicles[:5],
                            "error": None,
                        })

                    annotated = draw_annotated_frame(frame, detections, active_roi, warning_active)
                    ok_enc, jpeg = cv2.imencode(".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 72])
                    if not ok_enc:
                        continue
                    jpg_bytes = jpeg.tobytes()
                    self.wfile.write(
                        b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                        + str(len(jpg_bytes)).encode("ascii")
                        + b"\r\n\r\n"
                        + jpg_bytes
                        + b"\r\n"
                    )
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                cap.release()
                trigger_arduino_warning(False, force=True)
                with _RTSP_LOCK:
                    _LATEST_RAW_RTSP_FRAME = None
                    _RTSP_CURRENT_ROI = None
                    _RTSP_STATE["active"] = False
                    _RTSP_STATE["connected"] = False
                    _RTSP_STATE["warning_active"] = False

    def run_stream(self, payload, emit):
        global _IS_STREAMING
        input_path = Path(payload["input_path"])
        if not input_path.is_file():
            raise ValueError("Video file not found.")

        roi = parse_polygon_roi(payload.get("roi"))
        confidence_threshold = float(payload.get("confidence", 0.25))
        vehicle_confidence = float(payload.get("vehicle_confidence", confidence_threshold))
        image_size = int(payload.get("image_size", 640))
        sample_fps = float(payload.get("sample_fps", 6))
        include_frames = bool(payload.get("include_frames", False))
        sync_serial = bool(payload.get("sync_serial", False))
        target_classes = {
            c.strip().lower() for c in payload["person_classes"].split(",") if c.strip()
        }

        if not MODEL_CACHE:
            emit({"type": "status", "phase": "loading_model", "message": "Loading YOLO models once into RAM..."})

        vehicle_model, pose_model, vehicle_classes, pose_classes = get_models(
            payload["vehicle_weights"],
            payload["pose_weights"],
            payload.get("engine", "openvino"),
            payload["openvino_cache"],
            image_size,
        )

        matched_class_ids = [
            class_id for class_id, name in pose_classes.items() if name in target_classes
        ]
        if not matched_class_ids:
            raise ValueError("No matching pedestrian class in YOLO model.")

        capture = cv2.VideoCapture(str(input_path))
        if not capture.isOpened():
            raise ValueError("Failed to open video file.")

        fps = capture.get(cv2.CAP_PROP_FPS)
        width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
        total_frames = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))

        if fps <= 0 or width <= 0 or height <= 0:
            capture.release()
            raise ValueError("Invalid video dimensions or frame rate.")

        stride = inference_frame_stride(fps, sample_fps)
        total_inference_frames = math.ceil(total_frames / stride) if total_frames > 0 else 0

        frame_index = 0
        inference_frames = 0
        warning_frames = 0
        pedestrian_detections = 0
        vehicle_detections = 0
        active_tracks = {}
        warning_intervals = []
        warning_start_frame = None

        emit({
            "type": "meta",
            "fps": round(fps, 2),
            "width": width,
            "height": height,
            "duration_seconds": round(total_frames / fps, 2) if total_frames > 0 else 0,
        })

        with INFERENCE_LOCK:
            _IS_STREAMING = True
            reset_trackers(vehicle_model, pose_model)
            stream_start_time = time.monotonic()
            try:
                while True:
                    has_frame, frame = capture.read()
                    if not has_frame:
                        break

                    frame_index += 1
                    if (frame_index - 1) % stride != 0:
                        continue

                    inference_frames += 1
                    frame_time = round((frame_index - 1) / fps, 3)
                    frame_has_pedestrian = False
                    frame_detections = []

                    pose_result = pose_model.track(
                        frame,
                        conf=confidence_threshold,
                        imgsz=image_size,
                        verbose=False,
                        persist=True,
                        tracker="bytetrack.yaml",
                    )[0]
                    vehicle_result = vehicle_model.track(
                        frame,
                        conf=vehicle_confidence,
                        imgsz=image_size,
                        verbose=False,
                        persist=True,
                        tracker="bytetrack.yaml",
                    )[0]

                    if pose_result.boxes is not None:
                        kp_xy = (
                            pose_result.keypoints.xy.cpu().numpy()
                            if pose_result.keypoints is not None
                            else None
                        )
                        kp_conf = (
                            pose_result.keypoints.conf.cpu().numpy()
                            if pose_result.keypoints is not None and pose_result.keypoints.conf is not None
                            else None
                        )
                        for idx, box in enumerate(pose_result.boxes):
                            class_id = int(box.cls.item())
                            if class_id not in matched_class_ids:
                                continue

                            x1, y1, x2, y2 = box.xyxy[0].tolist()
                            raw_track_id = int(box.id.item()) if box.id is not None else None
                            conf = float(box.conf.item())
                            points = []
                            if kp_xy is not None and idx < len(kp_xy):
                                for p_idx, pt in enumerate(kp_xy[idx]):
                                    p_conf = float(kp_conf[idx][p_idx]) if kp_conf is not None else 1.0
                                    points.append([
                                        round(float(pt[0]), 1),
                                        round(float(pt[1]), 1),
                                        round(p_conf, 2),
                                    ])

                            foot_x, foot_y = pedestrian_foot_center(x1, y1, x2, y2, width, height)
                            in_zone = point_in_polygon(foot_x, foot_y, roi)

                            frame_detections.append({
                                "track_id": f"person-{raw_track_id}" if raw_track_id is not None else None,
                                "type": "person",
                                "class": pose_classes[class_id],
                                "confidence": round(conf, 3),
                                "bbox": [round(float(v), 1) for v in (x1, y1, x2, y2)],
                                "keypoints": points,
                                "in_zone": in_zone,
                            })

                            if in_zone and conf >= confidence_threshold:
                                frame_has_pedestrian = True
                                pedestrian_detections += 1
                                if raw_track_id is not None and TRACK_WARNING_GRACE_SECONDS > 0:
                                    active_tracks[raw_track_id] = frame_index

                    if vehicle_result.boxes is not None:
                        for box in vehicle_result.boxes:
                            class_id = int(box.cls.item())
                            x1, y1, x2, y2 = box.xyxy[0].tolist()
                            raw_track_id = int(box.id.item()) if box.id is not None else None
                            conf = float(box.conf.item())
                            vehicle_detections += 1
                            frame_detections.append({
                                "track_id": f"vehicle-{raw_track_id}" if raw_track_id is not None else None,
                                "type": "vehicle",
                                "class": vehicle_classes[class_id],
                                "confidence": round(conf, 3),
                                "bbox": [round(float(v), 1) for v in (x1, y1, x2, y2)],
                                "keypoints": [],
                                "in_zone": False,
                            })

                    if TRACK_WARNING_GRACE_SECONDS > 0:
                        expired = [
                            tid for tid, last_f in active_tracks.items()
                            if (frame_index - last_f) / fps > TRACK_WARNING_GRACE_SECONDS
                        ]
                        for tid in expired:
                            del active_tracks[tid]
                        frame_has_pedestrian = frame_has_pedestrian or bool(active_tracks)

                    if REALTIME_PACE_STREAM:
                        remaining = frame_time - (time.monotonic() - stream_start_time)
                        if remaining > 0:
                            time.sleep(remaining)

                    if frame_has_pedestrian:
                        warning_frames += 1
                        if warning_start_frame is None:
                            warning_start_frame = frame_index
                            if sync_serial:
                                trigger_arduino_warning(True)
                    elif warning_start_frame is not None:
                        warning_intervals.append({
                            "start_seconds": round((warning_start_frame - 1) / fps, 3),
                            "end_seconds": frame_time,
                        })
                        warning_start_frame = None
                        if sync_serial:
                            trigger_arduino_warning(False)

                    event_payload = {
                        "type": "progress",
                        "progress_percent": min(100, round(inference_frames / total_inference_frames * 100))
                        if total_inference_frames
                        else 100,
                        "frame": frame_index,
                        "time_seconds": frame_time,
                        "width": width,
                        "height": height,
                        "warning_active": frame_has_pedestrian,
                        "pedestrian_detections": pedestrian_detections,
                        "vehicle_detections": vehicle_detections,
                        "detections": frame_detections,
                    }
                    if include_frames:
                        annotated = draw_annotated_frame(frame, frame_detections, roi, frame_has_pedestrian)
                        event_payload["frame_jpeg"] = encode_jpeg_base64(annotated)

                    emit(event_payload)
            finally:
                _IS_STREAMING = False
                capture.release()
                if warning_start_frame is not None:
                    warning_intervals.append({
                        "start_seconds": round((warning_start_frame - 1) / fps, 3),
                        "end_seconds": round(frame_index / fps, 3),
                    })
                    if sync_serial:
                        trigger_arduino_warning(False)

        emit({
            "type": "complete",
            "warning": warning_frames > 0,
            "summary": {
                "fps": round(fps, 2),
                "width": width,
                "height": height,
                "frames": frame_index,
                "inference_frames": inference_frames,
                "duration_seconds": round(frame_index / fps, 2),
                "warning_frames": warning_frames,
                "pedestrian_detections": pedestrian_detections,
                "vehicle_detections": vehicle_detections,
                "warning_intervals": warning_intervals,
            },
        })


if __name__ == "__main__":
    server = ThreadingHTTPServer((HOST, PORT), LiveDetectionHandler)
    print(f"PCSS V3 Live YOLO Server ({SERVER_VERSION}) listening on http://{HOST}:{PORT}", flush=True)
    server.serve_forever()