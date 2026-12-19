<?php

return [
    'python_bin' => env('YOLO_PYTHON', 'C:\\laragon\\bin\\python\\python-3.10\\python.exe'),
    'host' => env('YOLO_SERVER_HOST', '127.0.0.1'),
    'port' => (int) env('YOLO_SERVER_PORT', 8765),

    'rtsp_url' => env('CCTV_RTSP_URL', 'rtsp://admin:Admin12345@192.168.1.55:554/Streaming/Channels/102'),
    'esp32_port' => env('ESP32_PORT', 'COM3'),

    'engine' => env('YOLO_ENGINE', 'openvino'),
    'vehicle_weights' => base_path(env('YOLO_VEHICLE_WEIGHTS', 'models/not_f_vehicle.pt')),
    'pose_weights' => base_path(env('YOLO_POSE_WEIGHTS', 'models/keykey.pt')),
    'openvino_cache' => storage_path('app/private/yolo-openvino'),

    'confidence' => (float) env('YOLO_CONFIDENCE', 0.25),
    'vehicle_confidence' => (float) env('YOLO_VEHICLE_CONFIDENCE', 0.25),
    'image_size' => (int) env('YOLO_IMAGE_SIZE', 640),
    'sample_fps' => (float) env('YOLO_SAMPLE_FPS', 6),
    'person_classes' => env('YOLO_PERSON_CLASSES', 'person,pedestrian'),
];