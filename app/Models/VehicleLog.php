<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Model;

class VehicleLog extends Model
{
    protected $fillable = [
        'vehicle_id',
        'vehicle_type',
        'confidence',
        'estimated_speed_kmh',
        'status',
        'last_seen_at',
    ];

    protected function casts(): array
    {
        return [
            'confidence' => 'decimal:1',
            'last_seen_at' => 'datetime',
        ];
    }
}
