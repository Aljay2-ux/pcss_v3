<?php

namespace App\Http\Controllers;

use App\Support\VideoLibrary;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\Storage;
use Illuminate\Support\Str;
use Inertia\Inertia;
use Inertia\Response;
use Symfony\Component\HttpFoundation\StreamedResponse;
use Symfony\Component\Process\Exception\ProcessStartFailedException;
use Symfony\Component\Process\Exception\ProcessTimedOutException;
use Symfony\Component\Process\Process;

class VideoTestController extends Controller
{
    private const SERVER_VERSION = '2.3-stable';

    public function __invoke(): Response
    {
        return Inertia::render('VideoTest', [
            'maxUploadMegabytes' => 100,
        ]);
    }

    public function ensureServer(): JsonResponse
    {
        $error = null;
        $ok = $this->ensureLiveServerRunning(function (array $event) use (&$error): void {
            if (($event['type'] ?? '') === 'error') {
                $error = $event['message'] ?? 'Hindi ma-start ang YOLO server.';
            }
        });

        if (! $ok) {
            return response()->json([
                'ok' => false,
                'message' => $error ?? 'Hindi ma-start ang YOLO server.',
            ], 500);
        }

        return response()->json([
            'ok' => true,
            'server_url' => $this->liveServerBaseUrl(),
        ]);
    }

    public function calibrate(Request $request): JsonResponse
    {
        $validated = $request->validate([
            'video' => ['nullable', 'file', 'mimes:mp4,mov,avi,mkv,webm', 'max:102400'],
            'video_name' => ['nullable', 'string', 'max:255'],
            'roi' => ['nullable', 'string', 'max:512'],
        ]);

        if (isset($validated['video']) === isset($validated['video_name'])) {
            return response()->json([
                'message' => 'Choose exactly one video source.',
                'errors' => ['video' => 'Provide either an uploaded video or a project video name.'],
            ], 422);
        }

        $tempDirectory = null;
        $inputPath = isset($validated['video_name'])
            ? VideoLibrary::resolve($validated['video_name'])
            : null;

        if (isset($validated['video_name']) && $inputPath === null) {
            return response()->json([
                'message' => 'The selected project video could not be found.',
                'errors' => ['video' => 'Choose a supported video file from the PCSS_V3 videos/ folder.'],
            ], 422);
        }

        $disk = Storage::disk('local');
        if ($inputPath === null) {
            $tempDirectory = 'video-calibration-temp/'.Str::uuid();
            $uploadedVideo = $validated['video'];
            $extension = $uploadedVideo->guessExtension() ?: 'mp4';
            $stored = $uploadedVideo->storeAs($tempDirectory, "source.{$extension}", 'local');
            if ($stored === false) {
                return response()->json([
                    'message' => 'The uploaded video could not be read for calibration.',
                    'errors' => ['video' => 'Check that Laravel storage/app/private is writable.'],
                ], 500);
            }
            $inputPath = $disk->path($stored);
        }

        $process = new Process([
            $this->pythonExecutable(),
            base_path('ai/crosswalk_calibration.py'),
            '--input',
            $inputPath,
        ], base_path(), $this->pythonProcessEnvironment());
        $process->setTimeout(90);

        try {
            $process->run();
        } catch (ProcessStartFailedException) {
            return response()->json([
                'message' => 'Could not start the Python crosswalk calibration helper.',
                'errors' => ['video' => 'Check that YOLO_PYTHON points to an installed Python executable.'],
            ], 500);
        } catch (ProcessTimedOutException) {
            return response()->json([
                'message' => 'Crosswalk calibration took too long.',
                'errors' => ['video' => 'Try another project video or adjust the zone manually.'],
            ], 422);
        } finally {
            if ($tempDirectory !== null) {
                $disk->deleteDirectory($tempDirectory);
            }
        }

        if (! $process->isSuccessful()) {
            $details = trim($process->getErrorOutput());

            return response()->json([
                'message' => 'OpenCV could not suggest a crosswalk zone.',
                'errors' => [
                    'video' => $details !== ''
                        ? Str::limit($details, 1200)
                        : 'Adjust the crosswalk zone manually on the calibration page.',
                ],
            ], 422);
        }

        $result = json_decode(trim($process->getOutput()), true);
        if (
            ! is_array($result)
            || ! array_key_exists('roi', $result)
            || ! array_key_exists('confidence', $result)
            || ! isset($result['width'], $result['height'], $result['frame_base64'])
            || ! is_string($result['frame_base64'])
        ) {
            return response()->json([
                'message' => 'The crosswalk calibration helper returned an invalid result.',
                'errors' => ['video' => 'Try again or adjust the zone manually.'],
            ], 500);
        }

        $result['frame_data_url'] = 'data:image/jpeg;base64,'.$result['frame_base64'];
        unset($result['frame_base64']);

        return response()->json($result);
    }

    public function process(Request $request): JsonResponse|StreamedResponse
    {
        $validated = $request->validate([
            'video' => ['nullable', 'file', 'mimes:mp4,mov,avi,mkv,webm', 'max:102400'],
            'video_name' => ['nullable', 'string', 'max:255'],
            'roi' => ['nullable', 'string', 'max:512'],
            'confidence' => ['nullable', 'numeric', 'min:0.1', 'max:0.95'],
            'include_frames' => ['nullable', 'boolean'],
            'sync_serial' => ['nullable', 'boolean'],
        ]);

        if (isset($validated['video']) === isset($validated['video_name'])) {
            return response()->json([
                'message' => 'Choose exactly one video source.',
                'errors' => ['video' => 'Choose a local video or a video from PCSS_V3/videos/, but not both.'],
            ], 422);
        }

        $roi = (string) config('services.yolo.roi', '0.25,0.65,0.75,0.65,0.82,0.90,0.18,0.90');
        if (isset($validated['roi'])) {
            $points = json_decode($validated['roi'], true);
            if (! is_array($points) || ! array_is_list($points) || count($points) !== 4) {
                return response()->json([
                    'message' => 'The crossing zone is invalid.',
                    'errors' => ['roi' => 'Choose four valid crossing-zone corners before analysis.'],
                ], 422);
            }

            $coordinates = [];
            foreach ($points as $point) {
                if (
                    ! is_array($point)
                    || count($point) !== 2
                    || ! is_numeric($point[0])
                    || ! is_numeric($point[1])
                ) {
                    return response()->json([
                        'message' => 'The crossing zone is invalid.',
                        'errors' => ['roi' => 'Each crossing-zone corner must use normalized coordinates from 0 to 1.'],
                    ], 422);
                }

                $coordinates[] = (float) $point[0];
                $coordinates[] = (float) $point[1];
            }

            $roi = implode(',', array_map(
                static fn (float $coordinate): string => number_format($coordinate, 6, '.', ''),
                $coordinates,
            ));
        }

        $inputPath = isset($validated['video_name'])
            ? VideoLibrary::resolve($validated['video_name'])
            : null;
        if (isset($validated['video_name']) && $inputPath === null) {
            return response()->json([
                'message' => 'The selected project video could not be found.',
                'errors' => ['video' => 'Choose a supported video file from the PCSS_V3 videos/ folder.'],
            ], 422);
        }

        $vehicleWeights = $this->resolvePath((string) config('yolo.vehicle_weights', config('services.yolo.vehicle_weights')));
        $poseWeights = $this->resolvePath((string) config('yolo.pose_weights', config('services.yolo.pose_weights')));
        foreach ([
            [$vehicleWeights, "Vehicle detection weights not found: {$vehicleWeights}"],
            [$poseWeights, "Person pose weights not found: {$poseWeights}"],
        ] as [$weights, $message]) {
            if (! is_file($weights)) {
                return response()->json([
                    'message' => 'YOLO model weights are not configured.',
                    'errors' => ['video' => $message],
                ], 422);
            }
        }

        $directory = null;
        $disk = Storage::disk('local');
        if ($inputPath === null) {
            $id = (string) Str::uuid();
            $directory = "video-tests/{$id}";
            $uploadedVideo = $validated['video'];
            $extension = $uploadedVideo->guessExtension() ?: 'mp4';
            $input = $uploadedVideo->storeAs($directory, "source.{$extension}", 'local');
            if ($input === false) {
                return response()->json([
                    'message' => 'The uploaded video could not be saved.',
                    'errors' => ['video' => 'Check that Laravel storage/app/private is writable.'],
                ], 500);
            }

            $inputPath = $disk->path($input);
        }

        $sampleFps = (float) config('yolo.sample_fps', config('services.yolo.sample_fps', 6));
        if ($sampleFps <= 0) {
            $sampleFps = 6.0;
        }

        $confidence = isset($validated['confidence'])
            ? (float) $validated['confidence']
            : (float) config('yolo.confidence', config('services.yolo.confidence', 0.25));

        $vehicleConfidence = (float) config('yolo.vehicle_confidence', config('services.yolo.vehicle_confidence', $confidence));

        $payload = json_encode([
            'input_path' => $inputPath,
            'vehicle_weights' => $vehicleWeights,
            'pose_weights' => $poseWeights,
            'engine' => (string) config('yolo.engine', config('services.yolo.engine', 'openvino')),
            'openvino_cache' => (string) config('yolo.openvino_cache', storage_path('app/private/yolo-openvino')),
            'confidence' => $confidence,
            'vehicle_confidence' => $vehicleConfidence,
            'image_size' => (int) config('yolo.image_size', config('services.yolo.image_size', 640)),
            'person_classes' => (string) config('yolo.person_classes', config('services.yolo.person_classes', 'person,pedestrian')),
            'roi' => $roi,
            'sample_fps' => $sampleFps,
            'include_frames' => (bool) ($validated['include_frames'] ?? false),
            'sync_serial' => array_key_exists('sync_serial', $validated) ? (bool) $validated['sync_serial'] : false,
        ], JSON_UNESCAPED_SLASHES);

        return response()->stream(function () use ($disk, $directory, $payload): void {
            set_time_limit(0);
            ignore_user_abort(true);
            ob_implicit_flush(true);

            $emit = static function (array $event): void {
                echo json_encode($event, JSON_INVALID_UTF8_SUBSTITUTE | JSON_UNESCAPED_SLASHES)."\n";
                if (ob_get_level() > 0) {
                    ob_flush();
                }
                flush();
            };

            if (! $this->ensureLiveServerRunning($emit)) {
                if ($directory !== null) {
                    $disk->deleteDirectory($directory);
                }

                return;
            }

            $url = $this->liveServerBaseUrl().'/stream';
            $ch = curl_init($url);
            curl_setopt_array($ch, [
                CURLOPT_POST => true,
                CURLOPT_POSTFIELDS => $payload,
                CURLOPT_HTTPHEADER => ['Content-Type: application/json'],
                CURLOPT_RETURNTRANSFER => false,
                CURLOPT_CONNECTTIMEOUT => 5,
                CURLOPT_TIMEOUT => 0,
                CURLOPT_WRITEFUNCTION => static function ($curl, string $chunk): int {
                    if (connection_aborted()) {
                        return 0;
                    }
                    echo $chunk;
                    if (ob_get_level() > 0) {
                        ob_flush();
                    }
                    flush();

                    return strlen($chunk);
                },
            ]);

            $ok = curl_exec($ch);
            $curlError = curl_error($ch);
            curl_close($ch);

            if ($directory !== null) {
                $disk->deleteDirectory($directory);
            }

            if ($ok === false && ! connection_aborted()) {
                $emit([
                    'type' => 'error',
                    'message' => 'Naputol ang koneksyon sa YOLO server: '.$curlError,
                ]);
            }
        }, 200, [
            'Content-Type' => 'application/x-ndjson; charset=UTF-8',
            'Cache-Control' => 'no-cache, no-store, must-revalidate',
            'X-Accel-Buffering' => 'no',
        ]);
    }

    private function liveServerBaseUrl(): string
    {
        $host = (string) config('yolo.host', config('services.yolo.host', '127.0.0.1'));
        $port = (int) config('yolo.port', config('services.yolo.port', 8765));

        return "http://{$host}:{$port}";
    }

    private function pythonExecutable(): string
    {
        return (string) config('yolo.python_bin', config('services.yolo.python', 'python'));
    }

    private function resolvePath(string $configuredPath): string
    {
        if ($configuredPath === '') {
            return '';
        }

        return preg_match('/^[A-Za-z]:[\\\\\/]/', $configuredPath) === 1
            || str_starts_with($configuredPath, DIRECTORY_SEPARATOR)
            ? $configuredPath
            : base_path($configuredPath);
    }

    private function ensureLiveServerRunning(callable $emit): bool
    {
        if ($this->isServerListening()) {
            return true;
        }

        $python = $this->pythonExecutable();
        $script = base_path('ai/live_server.py');
        $logFile = storage_path('logs/yolo_live_server.log');

        if ($python === '' || (str_contains($python, DIRECTORY_SEPARATOR) && ! is_file($python))) {
            $emit([
                'type' => 'error',
                'message' => "Hindi makita ang Python executable sa: {$python}",
            ]);

            return false;
        }

        $emit([
            'type' => 'status',
            'phase' => 'loading_model',
            'message' => 'Starting persistent YOLO server (one-time startup)...',
        ]);

        if (! is_dir(dirname($logFile))) {
            @mkdir(dirname($logFile), 0775, true);
        }

        $configDir = $this->resolvePath((string) config('services.yolo.config_dir', storage_path('app/private/yolo-config')));
        putenv('YOLO_CONFIG_DIR='.$configDir);
        putenv('YOLO_SERVER_PORT='.(string) config('yolo.port', config('services.yolo.port', 8765)));
        putenv('ESP32_PORT='.(string) config('yolo.esp32_port', config('services.yolo.esp32_port', '')));
        putenv('CCTV_RTSP_URL='.(string) config('yolo.rtsp_url', config('services.yolo.rtsp_url', '')));
        putenv('YOLO_VEHICLE_WEIGHTS='.$this->resolvePath((string) config('yolo.vehicle_weights', config('services.yolo.vehicle_weights'))));
        putenv('YOLO_POSE_WEIGHTS='.$this->resolvePath((string) config('yolo.pose_weights', config('services.yolo.pose_weights'))));
        putenv('YOLO_ENGINE='.(string) config('yolo.engine', config('services.yolo.engine', 'openvino')));
        putenv('YOLO_OPENVINO_CACHE='.(string) config('yolo.openvino_cache', storage_path('app/private/yolo-openvino')));

        if (PHP_OS_FAMILY === 'Windows') {
            $command = sprintf(
                'cmd /c start "" /B "%s" -u "%s" > "%s" 2>&1',
                $python,
                $script,
                $logFile
            );
            $handle = @popen($command, 'r');
            if (is_resource($handle)) {
                @pclose($handle);
            }
        } else {
            $command = sprintf(
                'nohup %s -u %s > %s 2>&1 &',
                escapeshellarg($python),
                escapeshellarg($script),
                escapeshellarg($logFile)
            );
            @exec($command);
        }

        $deadline = microtime(true) + 35.0;
        while (microtime(true) < $deadline) {
            if ($this->isServerListening()) {
                return true;
            }
            usleep(250_000);
        }

        $logDetails = is_file($logFile) ? trim((string) file_get_contents($logFile)) : '';
        $emit([
            'type' => 'error',
            'message' => $logDetails !== ''
                ? 'YOLO server error: '.Str::limit($logDetails, 600)
                : 'Hindi nag-respond ang YOLO server sa loob ng 35 segundo. Tingnan ang storage/logs/yolo_live_server.log.',
        ]);

        return false;
    }

    private function isServerListening(): bool
    {
        $context = stream_context_create([
            'http' => [
                'method' => 'GET',
                'timeout' => 0.4,
                'ignore_errors' => true,
            ],
        ]);
        $raw = @file_get_contents($this->liveServerBaseUrl().'/health', false, $context);
        if ($raw === false) {
            return false;
        }

        $health = json_decode($raw, true);
        if (($health['version'] ?? '') === self::SERVER_VERSION) {
            return true;
        }

        if (PHP_OS_FAMILY === 'Windows') {
            @exec('powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like \'*live_server.py*\' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"');
        } else {
            @exec('pkill -f live_server.py');
        }
        usleep(300_000);

        return false;
    }

    private function pythonProcessEnvironment(): array
    {
        $environment = [];
        $path = getenv('PATH');
        if ($path !== false && $path !== '') {
            $environment['PATH'] = $path;
        }

        if (PHP_OS_FAMILY !== 'Windows') {
            return $environment;
        }

        foreach (['SYSTEMROOT', 'WINDIR'] as $name) {
            $value = getenv($name);
            if ($value !== false && $value !== '') {
                $environment[$name] = $value;
            }
        }

        return $environment;
    }

    public function result(string $id)
    {
        $path = storage_path("app/private/video-tests/{$id}/annotated.mp4");
        abort_unless(Str::isUuid($id) && is_file($path), 404);

        return response()->file($path, [
            'Content-Type' => 'video/mp4',
            'X-Content-Type-Options' => 'nosniff',
            'Cache-Control' => 'private, no-store',
        ]);
    }

    public function librarySource(string $filename)
    {
        $path = VideoLibrary::resolve($filename);
        abort_unless($path !== null, 404);

        return response()->file($path, [
            'Content-Type' => VideoLibrary::mimeType($filename),
            'X-Content-Type-Options' => 'nosniff',
            'Cache-Control' => 'private, no-store',
        ]);
    }
}