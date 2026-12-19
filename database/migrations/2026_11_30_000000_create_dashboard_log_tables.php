<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::create('pedestrian_events', function (Blueprint $table) {
            $table->id();
            $table->string('event_id')->unique();
            $table->dateTime('occurred_at')->index();
            $table->unsignedSmallInteger('pedestrian_count')->default(0);
            $table->string('zone_location');
            $table->timestamps();
        });

        Schema::create('vehicle_logs', function (Blueprint $table) {
            $table->id();
            $table->string('vehicle_id')->index();
            $table->dateTime('last_seen_at')->index();
            $table->string('vehicle_type');
            $table->unsignedTinyInteger('estimated_speed_kmh');
            $table->decimal('confidence', 4, 1);
            $table->string('status');
            $table->timestamps();
        });

        Schema::create('warning_triggers', function (Blueprint $table) {
            $table->id();
            $table->string('trigger_id')->unique();
            $table->string('event_id')->index();
            $table->string('vehicle_id')->index();
            $table->dateTime('occurred_at')->index();
            $table->string('trigger_status');
            $table->unsignedSmallInteger('response_time_ms')->nullable();
            $table->timestamps();
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('warning_triggers');
        Schema::dropIfExists('vehicle_logs');
        Schema::dropIfExists('pedestrian_events');
    }
};
