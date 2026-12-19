<?php

namespace Database\Seeders;

use App\Models\PedestrianEvent;
use App\Models\VehicleLog;
use App\Models\WarningTrigger;
use Carbon\Carbon;
use Illuminate\Database\Seeder;

class DatabaseSeeder extends Seeder
{
    /**
     * Seed the application's database.
     */
    public function run(): void
    {
        $now = Carbon::parse('2026-11-15 05:42:09', 'UTC');

        foreach ([
            ['E019', 2, 'R01_01 · Poblacion', 0],
            ['E018', 1, 'R01_01 · Poblacion', 5],
            ['E017', 3, 'R01_01 · Poblacion', 28],
        ] as [$id, $count, $zone, $minutesAgo]) {
            PedestrianEvent::query()->updateOrCreate(
                ['event_id' => $id],
                [
                    'occurred_at' => $now->copy()->subMinutes($minutesAgo),
                    'pedestrian_count' => $count,
                    'zone_location' => $zone,
                ],
            );
        }

        foreach ([
            ['V0186', 'Jeepney', 38, 98.2, 'Approaching', 0],
            ['V0185', 'Tricycle', 31, 96.7, 'Passed safely', 12],
            ['V0184', 'Motorcycle', 34, 97.5, 'Passed safely', 24],
            ['V0183', 'Car', 32, 95.1, 'Passed safely', 41],
            ['V0182', 'Van', 30, 94.8, 'Passed safely', 53],
            ['V0181', 'Bus', 28, 96.4, 'Passed safely', 67],
            ['V0180', 'Truck', 26, 93.9, 'Passed safely', 82],
        ] as [$id, $type, $speed, $confidence, $status, $secondsAgo]) {
            VehicleLog::query()->updateOrCreate(
                ['vehicle_id' => $id],
                [
                    'last_seen_at' => $now->copy()->subSeconds($secondsAgo),
                    'vehicle_type' => $type,
                    'estimated_speed_kmh' => $speed,
                    'confidence' => $confidence,
                    'status' => $status,
                ],
            );
        }

        foreach ([
            ['T0029', 'E019', 'V0186', 'ACTIVE', 38, 0],
            ['T0028', 'E019', 'V0185', 'ACTIVE', 38, 2],
            ['T0027', 'E017', 'V0181', 'CLEARED', 41, 28],
        ] as [$id, $eventId, $vehicleId, $status, $responseMs, $minutesAgo]) {
            WarningTrigger::query()->updateOrCreate(
                ['trigger_id' => $id],
                [
                    'event_id' => $eventId,
                    'vehicle_id' => $vehicleId,
                    'occurred_at' => $now->copy()->subMinutes($minutesAgo),
                    'trigger_status' => $status,
                    'response_time_ms' => $responseMs,
                ],
            );
        }
    }
}
