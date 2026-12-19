<<<<<<< HEAD
# PCSS V3 — Video Test Lab

PCSS V3 is a separate Laravel 12, Vue 3, Inertia, Tailwind CSS, and MySQL version of the crossing dashboard. Select a prerecorded project video from the dashboard's live preview to detect and track vehicles with an Ultralytics YOLO object-detection model and pedestrians with a pose/keypoint model. During analysis, the dashboard displays a live stream of annotated frames and synchronizes the roadside LED warning with detected pedestrian intervals. The completed annotated replay is also available. The separate Video Test page remains available for local video uploads. This is not a live camera connection.

## Requirements

- PHP 8.3 with `pdo_mysql`
- Composer
- Node.js and npm
- MySQL 8 or MariaDB
- Python 3.10+ and a trained Ultralytics YOLO `.pt` weights file
- FFmpeg with the `libx264` encoder (`YOLO_FFMPEG` can point to its executable)
- OpenVINO 2024+ only if using `YOLO_ENGINE=openvino`

## Setup on Laragon

1. Create a separate database named `goa_safe_cross_v3`.
2. Copy `.env.example` to `.env`; set the MySQL connection values if needed.
3. Install project dependencies and generate the app key:

   ```powershell
   composer install
   npm.cmd ci
   php artisan key:generate
   php artisan migrate --seed
   python -m pip install -r requirements.txt
   npm.cmd run build
   ```

4. Put `vehicle_detetction_v2.pt` and `keypoint_detection.pt` in `models/`. This location is ignored by Git. `YOLO_ENGINE=pt` runs both weights directly; alternatively, set `YOLO_VEHICLE_WEIGHTS` and `YOLO_POSE_WEIGHTS` in `.env` to their absolute paths. Set `YOLO_ENGINE=openvino` to export and cache both models instead; OpenVINO's cold-start compilation can delay the first detection on this machine. FFmpeg encodes the annotated replay as H.264 MP4 so video writing does not bottleneck the live feed.
5. Start the app and Vite in separate terminals:

   ```powershell
   php artisan serve --port=8011
   npm.cmd run dev
   ```

   Open `http://127.0.0.1:8011` and choose a clip from the dashboard preview. To analyze a video already on the server, place it in the project-root `videos/` folder and choose it from the **PCSS_V3 VIDEOS** list; project videos are analyzed in place without uploading a second copy. Dashboard previews stream project videos using HTTP byte ranges, so playback does not wait for a full-file download, and playback starts alongside YOLO inference without an AI lead buffer. Browser/network buffering and model inference time can still add natural latency. Once a crosswalk zone has been confirmed for that video in this browser, selecting it starts detection automatically. For a new video, review the OpenCV white-marking suggestion on **Calibration**, adjust the four corners if needed, and confirm once; detection then starts automatically. If the heuristic does not find the crossing, use the manual zone instead. During analysis, annotated preview frames are streamed at up to 30 FPS (scaled to 640 pixels wide) over the same progress connection, avoiding a separate video request while the single-worker development server is busy. YOLO analyzes every source frame by default, and warnings update as detections arrive instead of waiting for the whole clip. Processing speed depends on computer hardware; CPU-only systems may process more slowly than the clip's playback rate, so 30 FPS is not guaranteed. This is live-style analysis of a saved clip, not a live camera connection. After analysis, the annotated replay is available. ByteTrack tracks detections on every processed frame, with a short warning grace period to reduce flicker. The **VIDEO TEST** page remains available for standalone uploads and testing.

## YOLO settings

Set these variables in `.env` to match your model and video:

- `YOLO_PYTHON`: Python executable (`python` by default).
- `YOLO_VEHICLE_WEIGHTS`: vehicle detector path (`models/vehicle_detetction_v2.pt` by default).
- `YOLO_POSE_WEIGHTS`: pedestrian pose/keypoint path (`models/keypoint_detection.pt` by default). Existing `YOLO_WEIGHTS` values remain a fallback for this setting.
- `YOLO_ENGINE`: inference backend (`pt` by default, or `openvino`).
- `YOLO_PERSON_CLASSES`: comma-separated, exact model class names that should trigger a pedestrian warning. Defaults to `person,pedestrian`.
- `YOLO_CONFIDENCE`: detection confidence threshold (default `0.4`).
- `YOLO_IMAGE_SIZE`: inference image size (default `640`).
- `YOLO_ROI`: normalized ROI coordinates from `0` to `1`. Four values (`x1,y1,x2,y2`) keep the legacy rectangular region; eight values describe four polygon corners in order. The default `0,0,1,1` covers the whole image. A dashboard-confirmed crosswalk polygon overrides this setting for that analysis. A warning triggers when a pedestrian box center is inside the active ROI.
- `YOLO_SAMPLE_FPS`: detection sampling rate. Use `0` (default) to analyze every source frame; a positive value samples at that many frames per second, which can run faster but may miss brief pedestrian appearances.

There is no video-duration limit. Project videos in `videos/` are processed in place; the separate Video Test upload is limited to 100 MB. Long clips can take hours to process and need enough disk space for the annotated replay. If PHP rejects uploads larger than 100 MB before Laravel sees them, increase `upload_max_filesize` and `post_max_size` in the active PHP configuration and restart Laragon. The processed replay does not include the source video's audio. Uploaded clips and results are kept under `storage/app/private/video-tests/`.

The dashboard's simulation, logs, and MySQL seed data remain separate from video analysis. Run `php artisan test` to execute the feature tests.
=======
# pcss_v3
>>>>>>> 272f20879b3991fcb89952cab893ef80de11dbc1
