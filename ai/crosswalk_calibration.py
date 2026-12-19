import argparse
import base64
import json
import sys
from pathlib import Path

import cv2
import numpy as np


def parse_roi(value):
    try:
        coordinates = [float(part.strip()) for part in value.split(",")]
    except ValueError as error:
        raise ValueError("YOLO_ROI must contain four or eight comma-separated numbers.") from error

    if len(coordinates) == 4:
        x1, y1, x2, y2 = coordinates
        points = ((x1, y1), (x2, y1), (x2, y2), (x1, y2))
    elif len(coordinates) == 8:
        points = tuple(zip(coordinates[::2], coordinates[1::2]))
    else:
        raise ValueError("YOLO_ROI must contain four or eight comma-separated numbers.")

    if any(not (0 <= x <= 1 and 0 <= y <= 1) for x, y in points):
        raise ValueError("YOLO_ROI coordinates must be normalized from 0 to 1.")

    cross_products = []
    for index in range(4):
        current = points[index]
        following = points[(index + 1) % 4]
        after_following = points[(index + 2) % 4]
        cross_products.append(
            (following[0] - current[0]) * (after_following[1] - following[1])
            - (following[1] - current[1]) * (after_following[0] - following[0])
        )

    if not (all(value > 0.000001 for value in cross_products) or all(value < -0.000001 for value in cross_products)):
        raise ValueError("YOLO_ROI must describe a non-crossing four-point polygon.")

    return points


def point_in_roi(point, roi):
    x, y = point
    inside = False
    previous_x, previous_y = roi[-1]

    for current_x, current_y in roi:
        if (current_y > y) != (previous_y > y):
            crossing_x = (
                (previous_x - current_x) * (y - current_y) / (previous_y - current_y)
                + current_x
            )
            if x < crossing_x:
                inside = not inside
        previous_x, previous_y = current_x, current_y

    return inside


def detect_crosswalk_roi(frame):
    if frame is None or frame.ndim != 3:
        return None

    height, width = frame.shape[:2]
    if height < 20 or width < 20:
        return None

    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    saturation = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)[:, :, 1]
    white_pixels = ((gray >= 190) & (saturation <= 110)).astype(np.uint8)

    search_top = round(height * 0.55)
    search_bottom = round(height * 0.95)
    search_left = round(width * 0.05)
    search_right = round(width * 0.95)
    search = white_pixels[search_top:search_bottom, search_left:search_right]
    if search.size == 0:
        return None

    row_profile = search.mean(axis=1)
    row_profile = np.convolve(row_profile, np.ones(7) / 7, mode="same")
    active_rows = np.flatnonzero(row_profile >= 0.15)
    if active_rows.size == 0:
        return None

    runs = []
    for row in active_rows:
        row = int(row)
        if not runs or row - runs[-1][-1] > 1:
            runs.append([row])
        else:
            runs[-1].append(row)

    merge_gap = round(height * 0.025)
    merged_runs = []
    for run in runs:
        if merged_runs and run[0] - merged_runs[-1][-1] <= merge_gap:
            merged_runs[-1].extend(range(merged_runs[-1][-1] + 1, run[0]))
            merged_runs[-1].extend(run)
        else:
            merged_runs.append(run)

    candidates = []
    for run in merged_runs:
        top = search_top + run[0]
        bottom = search_top + run[-1]
        run_height = bottom - top
        if (
            top < height * 0.58
            or run_height < height * 0.03
            or run_height > height * 0.24
        ):
            continue

        mean_white_ratio = float(row_profile[run[0]:run[-1] + 1].mean())
        if mean_white_ratio < 0.17:
            continue

        candidates.append((
            mean_white_ratio * np.sqrt(run_height / height),
            top,
            bottom,
            mean_white_ratio,
        ))

    if not candidates:
        return None

    _, top, bottom, mean_white_ratio = max(candidates, key=lambda candidate: candidate[0])
    region = white_pixels[top:bottom + 1, :]
    contours, _ = cv2.findContours(region, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    components = []
    for contour in contours:
        x, y, component_width, component_height = cv2.boundingRect(contour)
        if (
            component_width < width * 0.015
            or component_width > width * 0.35
            or component_height < height * 0.004
            or component_height > height * 0.1
            or component_width / component_height < 1.5
            or cv2.contourArea(contour) < 50
        ):
            continue

        components.append({
            "x1": x,
            "x2": x + component_width,
            "center_y": top + y + component_height / 2,
        })

    best_group = []
    for component in components:
        group = [
            candidate
            for candidate in components
            if abs(candidate["center_y"] - component["center_y"]) <= height * 0.06
        ]
        if len(group) > len(best_group):
            best_group = group

    if len(best_group) >= 3:
        left = float(min(component["x1"] for component in best_group))
        right = float(max(component["x2"] for component in best_group))
    else:
        region = white_pixels[top:bottom + 1, search_left:search_right]
        _, x_positions = np.where(region)
        if x_positions.size == 0:
            return None

        left = search_left + float(np.quantile(x_positions, 0.025))
        right = search_left + float(np.quantile(x_positions, 0.975))
    left = max(0.0, left - width * 0.02)
    right = min(float(width), right + width * 0.02)
    top = max(0.0, top - height * 0.01)
    bottom = min(float(height), bottom + height * 0.01)

    x1, x2 = left / width, right / width
    y1, y2 = top / height, bottom / height
    if x2 - x1 < 0.12 or y2 - y1 < 0.04:
        return None

    return {
        "roi": [x1, y1, x2, y1, x2, y2, x1, y2],
        "confidence": round(min(0.9, max(0.3, mean_white_ratio * 1.8)), 2),
        "width": width,
        "height": height,
    }


def detect_video_crosswalk(video_path):
    capture = cv2.VideoCapture(str(video_path))
    if not capture.isOpened():
        raise ValueError("The selected video could not be opened.")

    try:
        fps = capture.get(cv2.CAP_PROP_FPS)
        frame_count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        if fps <= 0:
            raise ValueError("The selected video has an invalid frame rate.")

        sample_frame = min(round(frame_count * 0.2), round(fps * 60))
        if frame_count > 0:
            capture.set(cv2.CAP_PROP_POS_FRAMES, sample_frame)
        success, frame = capture.read()
        if not success:
            raise ValueError("No readable frame was found for crosswalk calibration.")

        result = detect_crosswalk_roi(frame)
        encoded, jpeg = cv2.imencode(
            ".jpg",
            frame,
            [cv2.IMWRITE_JPEG_QUALITY, 78],
        )
        if not encoded:
            raise RuntimeError("The calibration preview frame could not be encoded.")

        return {
            "roi": result["roi"] if result is not None else None,
            "confidence": result["confidence"] if result is not None else None,
            "width": int(frame.shape[1]),
            "height": int(frame.shape[0]),
            "sample_time_seconds": round(sample_frame / fps, 2),
            "frame_base64": base64.b64encode(jpeg).decode("ascii"),
            "message": None if result is not None else (
                "OpenCV did not find clear crosswalk markings in this frame. "
                "Set the zone manually and adjust its corners."
            ),
        }
    finally:
        capture.release()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True, type=Path)
    args = parser.parse_args()
    if not args.input.is_file():
        raise ValueError("The selected project video was not found.")

    print(json.dumps(detect_video_crosswalk(args.input)), flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
