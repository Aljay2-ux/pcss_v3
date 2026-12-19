<?php

namespace App\Http\Controllers;

use App\Models\PedestrianEvent;
use App\Models\VehicleLog;
use App\Models\WarningTrigger;
use App\Support\VideoLibrary;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Inertia\Inertia;
use Symfony\Component\HttpFoundation\StreamedResponse;

class DashboardController extends Controller
{
    public function __invoke(Request $request)
    {
        return Inertia::render('Dashboard', [
            'simulationMode' => $request->session()->get('simulation_mode', 'clear'),
            'yoloServerUrl' => sprintf(
                'http://%s:%d',
                config('yolo.host', config('services.yolo.host', '127.0.0.1')),
                (int) config('yolo.port', config('services.yolo.port', 8765))
            ),
            'cctvConfigured' => filled(config('yolo.rtsp_url', config('services.yolo.rtsp_url'))),
            'defaultConfidence' => (float) config('yolo.confidence', config('services.yolo.confidence', 0.25)),
            'availableVideos' => array_map(static fn (string $name): array => [
                'name' => $name,
                'url' => route('video-library.source', ['filename' => $name], false),
            ], VideoLibrary::names()),
            'events' => PedestrianEvent::query()
                ->latest('occurred_at')
                ->limit(50)
                ->get(['id', 'event_id', 'occurred_at', 'pedestrian_count', 'zone_location']),
            'vehicles' => VehicleLog::query()
                ->latest('last_seen_at')
                ->limit(50)
                ->get(['id', 'vehicle_id', 'vehicle_type', 'confidence', 'estimated_speed_kmh', 'status', 'last_seen_at']),
            'warnings' => WarningTrigger::query()
                ->latest('occurred_at')
                ->limit(50)
                ->get(['id', 'trigger_id', 'event_id', 'vehicle_id', 'occurred_at', 'trigger_status', 'response_time_ms']),
        ]);
    }

    public function recordDetection(Request $request): JsonResponse
    {
        $validated = $request->validate([
            'pedestrian_count' => ['required', 'integer', 'min:0', 'max:500'],
            'zone_location' => ['nullable', 'string', 'max:120'],
            'warning_active' => ['required', 'boolean'],
            'response_time_ms' => ['nullable', 'integer', 'min:0', 'max:60000'],
            'vehicles' => ['nullable', 'array', 'max:20'],
            'vehicles.*.track_id' => ['nullable', 'string', 'max:50'],
            'vehicles.*.class' => ['required_with:vehicles', 'string', 'max:60'],
            'vehicles.*.confidence' => ['required_with:vehicles', 'numeric', 'min:0', 'max:100'],
            'vehicles.*.estimated_speed_kmh' => ['nullable', 'integer', 'min:0', 'max:250'],
            'vehicles.*.status' => ['nullable', 'string', 'max:60'],
        ]);

        $now = now();
        $createdEvent = null;
        $createdVehicles = [];
        $createdWarning = null;

        $lastVehicleId = 'V0000';
        foreach ($validated['vehicles'] ?? [] as $item) {
            $rawTrack = preg_replace('/[^0-9]/', '', (string) ($item['track_id'] ?? ''));
            $vehicleId = $rawTrack !== ''
                ? 'V'.str_pad($rawTrack, 4, '0', STR_PAD_LEFT)
                : 'V'.str_pad((string) (VehicleLog::query()->count() + 1), 4, '0', STR_PAD_LEFT);

            $confidence = (float) $item['confidence'];
            if ($confidence <= 1.0) {
                $confidence = round($confidence * 100, 1);
            } else {
                $confidence = round($confidence, 1);
            }

            $vehicle = VehicleLog::query()->create([
                'vehicle_id' => $vehicleId,
                'vehicle_type' => ucfirst(strtolower((string) $item['class'])),
                'confidence' => min(99.9, max(0, $confidence)),
                'estimated_speed_kmh' => (int) ($item['estimated_speed_kmh'] ?? 0),
                'status' => (string) ($item['status'] ?? ($validated['warning_active'] ? 'Yielding' : 'Approaching')),
                'last_seen_at' => $now,
            ]);

            $lastVehicleId = $vehicle->vehicle_id;
            $createdVehicles[] = $vehicle;
        }

        if ($validated['pedestrian_count'] > 0 || $validated['warning_active']) {
            $nextEventNum = PedestrianEvent::query()->count() + 1;
            $eventId = 'E'.str_pad((string) $nextEventNum, 3, '0', STR_PAD_LEFT);
            while (PedestrianEvent::query()->where('event_id', $eventId)->exists()) {
                $nextEventNum++;
                $eventId = 'E'.str_pad((string) $nextEventNum, 3, '0', STR_PAD_LEFT);
            }

            $createdEvent = PedestrianEvent::query()->create([
                'event_id' => $eventId,
                'occurred_at' => $now,
                'pedestrian_count' => max(1, (int) $validated['pedestrian_count']),
                'zone_location' => (string) ($validated['zone_location'] ?? 'R01_01 · Poblacion'),
            ]);

            $nextTriggerNum = WarningTrigger::query()->count() + 1;
            $triggerId = 'T'.str_pad((string) $nextTriggerNum, 4, '0', STR_PAD_LEFT);
            while (WarningTrigger::query()->where('trigger_id', $triggerId)->exists()) {
                $nextTriggerNum++;
                $triggerId = 'T'.str_pad((string) $nextTriggerNum, 4, '0', STR_PAD_LEFT);
            }

            $createdWarning = WarningTrigger::query()->create([
                'trigger_id' => $triggerId,
                'event_id' => $createdEvent->event_id,
                'vehicle_id' => $lastVehicleId,
                'occurred_at' => $now,
                'trigger_status' => $validated['warning_active'] ? 'ACTIVE' : 'CLEARED',
                'response_time_ms' => (int) ($validated['response_time_ms'] ?? 40),
            ]);
        }

        return response()->json([
            'ok' => true,
            'event' => $createdEvent,
            'vehicles' => $createdVehicles,
            'warning' => $createdWarning,
        ]);
    }

    public function export(Request $request): StreamedResponse
    {
        $search = trim((string) $request->query('search', ''));
        $vehicles = VehicleLog::query()
            ->when($search !== '', function ($query) use ($search) {
                $query->where(function ($query) use ($search) {
                    $query->where('vehicle_id', 'like', "%{$search}%")
                        ->orWhere('vehicle_type', 'like', "%{$search}%");
                });
            })
            ->latest('last_seen_at')
            ->get(['vehicle_id', 'last_seen_at', 'vehicle_type', 'estimated_speed_kmh', 'confidence', 'status']);

        return response()->streamDownload(function () use ($vehicles) {
            $output = fopen('php://output', 'w');

            if ($output === false) {
                throw new \RuntimeException('Unable to open the CSV output stream.');
            }

            fputcsv($output, ['vehicle_id', 'timestamp', 'vehicle_type', 'estimated_speed_kmh', 'confidence', 'status']);

            foreach ($vehicles as $vehicle) {
                fputcsv($output, [
                    $vehicle->vehicle_id,
                    $vehicle->last_seen_at->toIso8601String(),
                    $vehicle->vehicle_type,
                    $vehicle->estimated_speed_kmh,
                    $vehicle->confidence,
                    $vehicle->status,
                ]);
            }

            fclose($output);
        }, 'goa-safe-cross-vehicle-logs.csv', [
            'Content-Type' => 'text/csv; charset=UTF-8',
        ]);
    }
}