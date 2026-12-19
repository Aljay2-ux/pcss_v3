<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Model;

class WarningTrigger extends Model
{
    protected $fillable = [
        'trigger_id',
        'event_id',
        'vehicle_id',
        'occurred_at',
        'trigger_status',
        'response_time_ms',
    ];

    protected function casts(): array
    {
        return [
            'occurred_at' => 'datetime',
        ];
    }
}
