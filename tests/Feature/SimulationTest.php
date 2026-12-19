<?php

namespace Tests\Feature;

use Illuminate\Http\UploadedFile;
use Tests\TestCase;

class SimulationTest extends TestCase
{
    public function test_video_test_page_is_available(): void
    {
        $this->get('/video-test')
            ->assertOk()
            ->assertInertia(fn ($page) => $page->component('VideoTest'));
    }

    public function test_video_upload_explains_when_model_weights_are_missing(): void
    {
        config(['services.yolo.pose_weights' => storage_path('testing/missing-pose.pt')]);

        $this->postJson('/video-test', [
            'video' => UploadedFile::fake()->create('crossing.mp4', 100, 'video/mp4'),
        ])
            ->assertUnprocessable()
            ->assertJsonPath('errors.video', 'Person pose weights not found. Set YOLO_POSE_WEIGHTS to models/keypoint_detection.pt.');
    }

    public function test_video_upload_explains_when_vehicle_weights_are_missing(): void
    {
        config(['services.yolo.vehicle_weights' => storage_path('testing/missing-vehicle.pt')]);

        $this->postJson('/video-test', [
            'video' => UploadedFile::fake()->create('crossing.mp4', 100, 'video/mp4'),
        ])
            ->assertUnprocessable()
            ->assertJsonPath('errors.video', 'Vehicle detection weights not found. Set YOLO_VEHICLE_WEIGHTS to models/vehicle_detetction_v2.pt.');
    }

    public function test_simulation_mode_can_be_changed_and_reset(): void
    {
        $this->post('/simulation', ['mode' => 'pedestrian'])
            ->assertRedirect('/')
            ->assertSessionHas('simulation_mode', 'pedestrian');

        $this->post('/simulation/reset')
            ->assertRedirect('/')
            ->assertSessionMissing('simulation_mode');
    }

    public function test_simulation_mode_only_accepts_supported_values(): void
    {
        $this->from('/')->post('/simulation', ['mode' => 'unknown'])
            ->assertRedirect('/')
            ->assertSessionHasErrors('mode');
    }
}
