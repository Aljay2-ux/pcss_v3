<?php

return [

    /*
    |--------------------------------------------------------------------------
    | Third Party Services
    |--------------------------------------------------------------------------
    |
    | This file is for storing the credentials for third party services such
    | as Mailgun, Postmark, AWS and more. This file provides the de facto
    | location for this type of information, allowing packages to have
    | a conventional file to locate the various service credentials.
    |
    */

    'postmark' => [
        'token' => env('POSTMARK_TOKEN'),
    ],

    'ses' => [
        'key' => env('AWS_ACCESS_KEY_ID'),
        'secret' => env('AWS_SECRET_ACCESS_KEY'),
        'region' => env('AWS_DEFAULT_REGION', 'us-east-1'),
    ],

    'resend' => [
        'key' => env('RESEND_KEY'),
    ],

    'slack' => [
        'notifications' => [
            'bot_user_oauth_token' => env('SLACK_BOT_USER_OAUTH_TOKEN'),
            'channel' => env('SLACK_BOT_USER_DEFAULT_CHANNEL'),
        ],
    ],

    'yolo' => [
        'python' => env('YOLO_PYTHON', 'python'),
        'ffmpeg' => env('YOLO_FFMPEG', 'ffmpeg'),
        'vehicle_weights' => env('YOLO_VEHICLE_WEIGHTS', base_path('models/vehicle_detetction_v2.pt')),
        'pose_weights' => env('YOLO_POSE_WEIGHTS', env('YOLO_WEIGHTS', base_path('models/keypoint_detection.pt'))),
        'engine' => env('YOLO_ENGINE', 'pt'),
        'config_dir' => env('YOLO_CONFIG_DIR', storage_path('app/private/yolo-config')),
        'confidence' => (float) env('YOLO_CONFIDENCE', 0.4),
        'image_size' => (int) env('YOLO_IMAGE_SIZE', 640),
        'person_classes' => env('YOLO_PERSON_CLASSES', 'person,pedestrian'),
        'roi' => env('YOLO_ROI', '0,0,1,1'),
        'sample_fps' => (float) env('YOLO_SAMPLE_FPS', 0),
    ],

];
