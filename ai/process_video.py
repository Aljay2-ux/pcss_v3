import argparse
import base64
import hashlib
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path

import cv2
from ultralytics import YOLO

from crosswalk_calibration import parse_roi, point_in_roi


SKELETON_EDGES = [
    (0, 1), (0, 2), (0, 3), (0, 4), (0, 5),
    (5, 6), (5, 7),
    (6, 8), (8, 10),
    (7, 9), (9, 11),
    (6, 12), (7, 13), (12, 13),
    (12, 14), (14, 16),
    (13, 15), (15, 17),
]
KEYPOINT_CONFIDENCE_THRESHOLD = 0.25
TRACK_WARNING_GRACE_SECONDS = 0.8
LIVE_FRAME_MAX_WIDTH = 640
MAX_LIVE_FRAME_FPS = 30


def normalized_names(names):
    if isinstance(names, dict):
        return {int(class_id): str(name).strip().lower() for class_id, name in names.items()}

    return {class_id: str(name).strip().lower() for class_id, name in enumerate(names)}


def load_openvino_model(weights, cache_root, image_size, task):
    stat = weights.stat()
    fingerprint = hashlib.sha256(
        f"{weights.resolve()}:{stat.st_size}:{stat.st_mtime_ns}:{image_size}:{task}".encode()
    ).hexdigest()[:16]
    cached_weights = cache_root / f"{weights.stem}_{fingerprint}.pt"
    model_directory = cache_root / f"{weights.stem}_{fingerprint}_openvino_model"
    model_xml = model_directory / f"{cached_weights.stem}.xml"

    if not model_xml.is_file():
        cache_root.mkdir(parents=True, exist_ok=True)
        if model_directory.exists():
            shutil.rmtree(model_directory)
        shutil.copy2(weights, cached_weights)
        try:
            exported_directory = Path(
                YOLO(str(cached_weights), task=task).export(format="openvino", imgsz=image_size)
            )
        finally:
            cached_weights.unlink(missing_ok=True)

        model_directory = exported_directory
        model_xml = model_directory / f"{cached_weights.stem}.xml"

    if not model_xml.is_file():
        raise RuntimeError(f"OpenVINO export did not create the model file: {model_xml}")

    return YOLO(str(model_directory), task=task)


def predict_detections(current_detections, previous_detections, frame_offset, frame_interval):
    if frame_interval <= 0 or frame_offset <= 0:
        return current_detections

    previous_by_track = {
        detection["track_id"]: detection
        for detection in previous_detections
        if detection["track_id"] is not None
    }
    progress = min(frame_offset / frame_interval, 1.0)
    predictions = []

    for detection in current_detections:
        previous = previous_by_track.get(detection["track_id"])
        if previous is None:
            predictions.append(detection)
            continue

        bbox = [
            current + (current - prior) * progress
            for current, prior in zip(detection["bbox"], previous["bbox"])
        ]
        keypoints = []
        for current, prior in zip(detection["keypoints"], previous["keypoints"]):
            if current[2] >= KEYPOINT_CONFIDENCE_THRESHOLD and prior[2] >= KEYPOINT_CONFIDENCE_THRESHOLD:
                keypoints.append([
                    current[0] + (current[0] - prior[0]) * progress,
                    current[1] + (current[1] - prior[1]) * progress,
                    current[2],
                ])
            else:
                keypoints.append(current)

        predictions.append({**detection, "bbox": bbox, "keypoints": keypoints})

    return predictions


def draw_detections(frame, detections):
    line_width = max(2, round(frame.shape[1] / 960 * 2))
    point_radius = max(3, round(frame.shape[1] / 320))
    font_scale = min(0.65, max(0.42, frame.shape[1] / 2000))
    font = cv2.FONT_HERSHEY_SIMPLEX
    text_thickness = max(1, line_width // 2)

    for detection in detections:
        x1, y1, x2, y2 = (round(value) for value in detection["bbox"])
        keypoints = detection["keypoints"]
        is_person = (
            detection["class"].strip().lower() in {"person", "pedestrian"}
            or bool(keypoints)
        )
        detection_color = (0, 190, 255) if is_person else (255, 190, 0)
        cv2.rectangle(frame, (x1, y1), (x2, y2), detection_color, line_width, cv2.LINE_AA)
        track_id = detection["track_id"]
        short_track_id = str(track_id).rsplit("-", 1)[-1] if track_id is not None else "—"
        label = f'{detection["class"]} #{short_track_id} {detection["confidence"]:.2f}'
        (text_width, text_height), baseline = cv2.getTextSize(
            label,
            font,
            font_scale,
            text_thickness,
        )
        padding = max(3, round(font_scale * 5))
        label_width = text_width + padding * 2
        label_height = text_height + baseline + padding * 2
        label_x = min(max(0, x1), frame.shape[1] - label_width)
        label_y = y1 - label_height
        if label_y < 0:
            label_y = min(y1, frame.shape[0] - label_height)
        label_y = max(0, label_y)
        cv2.rectangle(
            frame,
            (label_x, label_y),
            (label_x + label_width, label_y + label_height),
            (12, 20, 27),
            -1,
        )
        cv2.putText(
            frame,
            label,
            (label_x + padding, label_y + padding + text_height),
            font,
            font_scale,
            detection_color,
            text_thickness,
            cv2.LINE_AA,
        )

        for start_index, end_index in SKELETON_EDGES:
            if start_index >= len(keypoints) or end_index >= len(keypoints):
                continue

            start = keypoints[start_index]
            end = keypoints[end_index]
            if start[2] < KEYPOINT_CONFIDENCE_THRESHOLD or end[2] < KEYPOINT_CONFIDENCE_THRESHOLD:
                continue

            cv2.line(
                frame,
                (round(start[0]), round(start[1])),
                (round(end[0]), round(end[1])),
                (0, 255, 255),
                line_width,
                cv2.LINE_AA,
            )

        for x, y, confidence in keypoints:
            if confidence >= KEYPOINT_CONFIDENCE_THRESHOLD:
                cv2.circle(frame, (round(x), round(y)), point_radius, (0, 255, 255), -1, cv2.LINE_AA)

    return frame


def encode_live_frame(frame):
    scale = min(1.0, LIVE_FRAME_MAX_WIDTH / frame.shape[1])
    if scale < 1:
        frame = cv2.resize(
            frame,
            (round(frame.shape[1] * scale), round(frame.shape[0] * scale)),
            interpolation=cv2.INTER_AREA,
        )

    encoded, buffer = cv2.imencode(
        ".jpg",
        frame,
        [cv2.IMWRITE_JPEG_QUALITY, 65],
    )
    if not encoded:
        raise RuntimeError("OpenCV could not encode a live analysis frame.")

    return base64.b64encode(buffer).decode("ascii")


def live_frame_stride(video_fps):
    return max(1, round(video_fps / MAX_LIVE_FRAME_FPS))


def inference_frame_stride(video_fps, sample_fps):
    if sample_fps < 0:
        raise ValueError("YOLO sample frame rate cannot be negative.")
    if sample_fps == 0:
        return 1

    return max(1, round(video_fps / sample_fps))


class FfmpegVideoWriter:
    def __init__(self, executable, output_path, fps, width, height):
        ffmpeg_path = shutil.which(executable)
        if ffmpeg_path is None:
            raise FileNotFoundError(f"FFmpeg executable was not found: {executable}")

        self.process = subprocess.Popen(
            [
                ffmpeg_path,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "bgr24",
                "-s",
                f"{width}x{height}",
                "-r",
                str(fps),
                "-i",
                "pipe:0",
                "-an",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-tune",
                "zerolatency",
                "-crf",
                "28",
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                str(output_path),
            ],
            stdin=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

    def is_opened(self):
        return self.process.poll() is None and self.process.stdin is not None

    def write(self, frame):
        if not self.is_opened():
            raise RuntimeError(self._error_message())

        try:
            self.process.stdin.write(frame.tobytes())
        except (BrokenPipeError, OSError) as error:
            raise RuntimeError(self._error_message()) from error

    def release(self):
        if self.process.stdin is not None and not self.process.stdin.closed:
            self.process.stdin.close()

        return_code = self.process.wait()
        error_output = self.process.stderr.read().decode("utf-8", errors="replace").strip()
        self.process.stderr.close()
        if return_code == 0:
            return None

        return self._error_message(error_output)

    def _error_message(self, error_output=None):
        if error_output is None and self.process.stderr is not None:
            error_output = self.process.stderr.read().decode("utf-8", errors="replace").strip()

        details = error_output or "No additional encoder details were provided."
        return f"FFmpeg could not encode the annotated video: {details}"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--vehicle-weights", required=True, type=Path)
    parser.add_argument("--pose-weights", required=True, type=Path)
    parser.add_argument("--engine", choices=("pt", "openvino"), default="pt")
    parser.add_argument("--openvino-cache", required=True, type=Path)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--confidence", required=True, type=float)
    parser.add_argument("--image-size", required=True, type=int)
    parser.add_argument("--person-classes", required=True)
    parser.add_argument("--roi", required=True)
    parser.add_argument("--sample-fps", required=True, type=float)
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    roi = parse_roi(args.roi)
    if args.sample_fps < 0:
        raise ValueError("YOLO sample frame rate cannot be negative; use 0 to analyze every frame.")

    for model_name, weights in (
        ("vehicle detection", args.vehicle_weights),
        ("person pose", args.pose_weights),
    ):
        if not weights.is_file():
            raise ValueError(f"YOLO {model_name} weights file was not found: {weights}")

    capture = cv2.VideoCapture(str(args.input))
    if not capture.isOpened():
        raise ValueError("The uploaded file could not be opened as a video.")

    fps = capture.get(cv2.CAP_PROP_FPS)
    width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))

    if fps <= 0 or width <= 0 or height <= 0:
        capture.release()
        raise ValueError("The uploaded video has invalid dimensions or frame rate.")

    inference_stride = inference_frame_stride(fps, args.sample_fps)
    live_frame_step = live_frame_stride(fps)
    total_frames = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
    total_inference_frames = math.ceil(total_frames / inference_stride) if total_frames > 0 else 0
    def load_model(weights, task):
        if args.engine == "pt":
            return YOLO(str(weights), task=task)

        return load_openvino_model(weights, args.openvino_cache, args.image_size, task)

    vehicle_model = load_model(args.vehicle_weights, "detect")
    pose_model = load_model(args.pose_weights, "pose")
    vehicle_classes = normalized_names(vehicle_model.names)
    pose_classes = normalized_names(pose_model.names)
    target_classes = {
        class_name.strip().lower()
        for class_name in args.person_classes.split(",")
        if class_name.strip()
    }
    matched_class_ids = [
        class_id for class_id, name in pose_classes.items() if name in target_classes
    ]

    if not matched_class_ids:
        capture.release()
        available = ", ".join(sorted(set(pose_classes.values())))
        raise ValueError(
            "None of the configured pedestrian classes match this model. "
            f"Model classes: {available or 'none'}. "
            "Set YOLO_PERSON_CLASSES in .env to one or more exact class names."
        )

    args.output.parent.mkdir(parents=True, exist_ok=True)
    writer = FfmpegVideoWriter(args.ffmpeg, args.output, fps, width, height)
    if not writer.is_opened():
        capture.release()
        raise RuntimeError("FFmpeg could not create the annotated MP4 output.")

    frame_index = 0
    inference_frames = 0
    warning_frames = 0
    pedestrian_detections = 0
    vehicle_detections = 0
    events = []
    warning_intervals = []
    warning_start_frame = None
    active_tracks = {}
    previous_inference_frame = None
    previous_inference_detections = []
    last_inference_frame = None
    last_inference_detections = []

    try:
        while True:
            has_frame, frame = capture.read()
            if not has_frame:
                break

            frame_index += 1
            frame_has_pedestrian = False
            infer_frame = (frame_index - 1) % inference_stride == 0
            emit_live_frame = (frame_index - 1) % live_frame_step == 0

            if infer_frame:
                inference_frames += 1
                pose_result = pose_model.track(
                    frame,
                    conf=args.confidence,
                    imgsz=args.image_size,
                    verbose=False,
                    persist=True,
                    tracker="bytetrack.yaml",
                )[0]
                vehicle_result = vehicle_model.track(
                    frame,
                    conf=args.confidence,
                    imgsz=args.image_size,
                    verbose=False,
                    persist=True,
                    tracker="bytetrack.yaml",
                )[0]
                frame_detections = []

                if pose_result.boxes is not None:
                    keypoint_coordinates = (
                        pose_result.keypoints.xy.cpu().numpy()
                        if pose_result.keypoints is not None
                        else None
                    )
                    keypoint_scores = (
                        pose_result.keypoints.conf.cpu().numpy()
                        if pose_result.keypoints is not None and pose_result.keypoints.conf is not None
                        else None
                    )
                    for person_index, box in enumerate(pose_result.boxes):
                        class_id = int(box.cls.item())
                        if class_id not in matched_class_ids:
                            continue

                        x1, y1, x2, y2 = box.xyxy[0].tolist()
                        raw_track_id = int(box.id.item()) if box.id is not None else None
                        track_id = f"person-{raw_track_id}" if raw_track_id is not None else None
                        confidence = float(box.conf.item())
                        points = []
                        if keypoint_coordinates is not None and person_index < len(keypoint_coordinates):
                            for point_index, point in enumerate(keypoint_coordinates[person_index]):
                                point_confidence = (
                                    float(keypoint_scores[person_index][point_index])
                                    if keypoint_scores is not None
                                    else 1.0
                                )
                                points.append([
                                    round(float(point[0]), 1),
                                    round(float(point[1]), 1),
                                    round(point_confidence, 3),
                                ])

                        frame_detections.append({
                            "track_id": track_id,
                            "class": pose_classes[class_id],
                            "confidence": round(confidence, 4),
                            "bbox": [round(float(value), 1) for value in (x1, y1, x2, y2)],
                            "keypoints": points,
                        })

                        center_x = ((x1 + x2) / 2) / width
                        center_y = ((y1 + y2) / 2) / height
                        if not point_in_roi((center_x, center_y), roi):
                            continue

                        if confidence >= args.confidence:
                            frame_has_pedestrian = True
                            pedestrian_detections += 1
                            if raw_track_id is not None:
                                active_tracks[raw_track_id] = frame_index
                        elif raw_track_id is not None and raw_track_id in active_tracks:
                            last_confident_frame = active_tracks[raw_track_id]
                            if (frame_index - last_confident_frame) / fps <= TRACK_WARNING_GRACE_SECONDS:
                                frame_has_pedestrian = True

                        if len(events) < 30:
                            if confidence >= args.confidence:
                                events.append({
                                    "frame": frame_index,
                                    "time_seconds": round((frame_index - 1) / fps, 2),
                                    "type": "person",
                                    "class": pose_classes[class_id],
                                    "confidence": round(confidence, 4),
                                    "track_id": raw_track_id,
                                })

                if vehicle_result.boxes is not None:
                    for box in vehicle_result.boxes:
                        class_id = int(box.cls.item())
                        x1, y1, x2, y2 = box.xyxy[0].tolist()
                        raw_track_id = int(box.id.item()) if box.id is not None else None
                        track_id = f"vehicle-{raw_track_id}" if raw_track_id is not None else None
                        confidence = float(box.conf.item())
                        frame_detections.append({
                            "track_id": track_id,
                            "class": vehicle_classes[class_id],
                            "confidence": round(confidence, 4),
                            "bbox": [round(float(value), 1) for value in (x1, y1, x2, y2)],
                            "keypoints": [],
                        })
                        vehicle_detections += 1
                        if len(events) < 30:
                            events.append({
                                "frame": frame_index,
                                "time_seconds": round((frame_index - 1) / fps, 2),
                                "type": "vehicle",
                                "class": vehicle_classes[class_id],
                                "confidence": round(confidence, 4),
                                "track_id": raw_track_id,
                            })

                annotated = draw_detections(frame.copy(), frame_detections)
                previous_inference_frame = last_inference_frame
                previous_inference_detections = last_inference_detections
                last_inference_frame = frame_index
                last_inference_detections = frame_detections

                expired_tracks = [
                    track_id
                    for track_id, last_seen_frame in active_tracks.items()
                    if (frame_index - last_seen_frame) / fps > TRACK_WARNING_GRACE_SECONDS
                ]
                for track_id in expired_tracks:
                    del active_tracks[track_id]
                frame_has_pedestrian = frame_has_pedestrian or bool(active_tracks)
            else:
                annotated = draw_detections(
                    frame.copy(),
                    predict_detections(
                        last_inference_detections,
                        previous_inference_detections,
                        frame_index - last_inference_frame if last_inference_frame is not None else 0,
                        last_inference_frame - previous_inference_frame
                        if previous_inference_frame is not None and last_inference_frame is not None
                        else 0,
                    ),
                )
                frame_has_pedestrian = warning_start_frame is not None

            if frame_has_pedestrian:
                warning_frames += 1
                if warning_start_frame is None:
                    warning_start_frame = frame_index
                cv2.rectangle(annotated, (12, 12), (282, 50), (0, 40, 230), -1)
                cv2.putText(
                    annotated,
                    "PEDESTRIAN WARNING",
                    (22, 38),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.65,
                    (255, 255, 255),
                    2,
                    cv2.LINE_AA,
                )
            elif infer_frame and warning_start_frame is not None:
                warning_intervals.append({
                    "start_seconds": round((warning_start_frame - 1) / fps, 3),
                    "end_seconds": round((frame_index - 1) / fps, 3),
                })
                warning_start_frame = None

            frame_time = round((frame_index - 1) / fps, 3)
            if infer_frame:
                progress = {
                    "type": "progress",
                    "progress_percent": min(
                        100,
                        round(inference_frames / total_inference_frames * 100),
                    ) if total_inference_frames else 0,
                    "frame": frame_index,
                    "time_seconds": frame_time,
                    "analysis_fps": round(fps / inference_stride, 2),
                    "warning_active": frame_has_pedestrian,
                    "pedestrian_detections": pedestrian_detections,
                    "track_count": len(frame_detections),
                    "detections": frame_detections,
                }
                if emit_live_frame:
                    progress["frame_jpeg"] = encode_live_frame(annotated)
                print(json.dumps(progress), flush=True)
            elif emit_live_frame:
                print(json.dumps({
                    "type": "frame",
                    "frame": frame_index,
                    "time_seconds": frame_time,
                    "live_fps": round(min(fps, MAX_LIVE_FRAME_FPS), 2),
                    "warning_active": frame_has_pedestrian,
                    "frame_jpeg": encode_live_frame(annotated),
                }), flush=True)

            writer.write(annotated)
    finally:
        capture.release()
        writer_error = writer.release()

    if writer_error:
        raise RuntimeError(writer_error)

    if frame_index == 0:
        raise ValueError("No readable frames were found in the uploaded video.")

    if warning_start_frame is not None:
        warning_intervals.append({
            "start_seconds": round((warning_start_frame - 1) / fps, 3),
            "end_seconds": round(frame_index / fps, 3),
        })

    print(json.dumps({
        "fps": round(fps, 2),
        "width": width,
        "height": height,
        "frames": frame_index,
        "inference_frames": inference_frames,
        "analysis_fps": round(fps / inference_stride, 2),
        "duration_seconds": round(frame_index / fps, 2),
        "warning_frames": warning_frames,
        "pedestrian_detections": pedestrian_detections,
        "vehicle_detections": vehicle_detections,
        "tracking": "ByteTrack",
        "engine": args.engine,
        "person_classes": sorted(target_classes),
        "roi": roi,
        "events": events,
        "warning_intervals": warning_intervals,
    }))


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
