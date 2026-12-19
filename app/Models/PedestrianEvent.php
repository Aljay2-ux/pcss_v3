<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Model;

class PedestrianEvent extends Model
{
    protected $fillable = [
        'event_id',
        'occurred_at',
        'pedestrian_count',
        'zone_location',
    ];

    protected function casts(): array
    {
        return [
            'occurred_at' => 'datetime',
        ];
    }
}
