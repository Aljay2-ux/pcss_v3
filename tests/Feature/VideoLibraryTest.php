<?php

namespace Tests\Feature;

use Illuminate\Support\Str;
use Tests\TestCase;

class VideoLibraryTest extends TestCase
{
    private ?string $testVideoPath = null;

    protected function tearDown(): void
    {
        if ($this->testVideoPath !== null && is_file($this->testVideoPath)) {
            unlink($this->testVideoPath);
        }

        parent::tearDown();
    }

    public function test_dashboard_lists_and_previews_project_videos(): void
    {
        $name = $this->createVideo();

        $this->get('/')
            ->assertInertia(fn ($page) => $page->where(
                'availableVideos',
                fn ($videos) => collect($videos)->contains(
                    fn ($video) => $video['name'] === $name
                        && $video['url'] === "/video-library/{$name}",
                ),
            ));

        $this->get("/video-library/{$name}")
            ->assertOk()
            ->assertHeader('Content-Type', 'video/mp4');
    }

    public function test_project_video_can_be_selected_without_uploading_and_paths_are_restricted(): void
    {
        $name = $this->createVideo();
        config(['services.yolo.vehicle_weights' => storage_path('testing/missing-vehicle.pt')]);

        $this->postJson('/video-test', ['video_name' => $name])
            ->assertUnprocessable()
            ->assertJsonPath('errors.video', 'Vehicle detection weights not found. Set YOLO_VEHICLE_WEIGHTS to models/vehicle_detetction_v2.pt.');

        $this->postJson('/video-test', [
            'video_name' => $name,
            'roi' => json_encode([[0.1, 0.2], [0.9, 0.15], [0.95, 0.8], [0.05, 0.9]]),
        ])
            ->assertUnprocessable()
            ->assertJsonPath('errors.video', 'Vehicle detection weights not found. Set YOLO_VEHICLE_WEIGHTS to models/vehicle_detetction_v2.pt.');

        $this->postJson('/video-test', [
            'video_name' => $name,
            'roi' => json_encode([[0, 0], [1, 1], [1, 0], [0, 1]]),
        ])
            ->assertUnprocessable()
            ->assertJsonPath('errors.roi', 'Drag the four corners to form a non-crossing zone.');

        $this->postJson('/video-test', ['video_name' => '..\\models\\vehicle_detetction_v2.pt'])
            ->assertUnprocessable()
            ->assertJsonPath('errors.video', 'Choose a supported video file from the PCSS_V3 videos/ folder.');
    }

    public function test_crosswalk_calibration_only_accepts_project_video_names(): void
    {
        $this->postJson('/video-test/calibrate', [
            'video_name' => '..\\models\\vehicle_detetction_v2.pt',
        ])
            ->assertUnprocessable()
            ->assertJsonPath('errors.video', 'Choose a supported video file from the PCSS_V3 videos/ folder.');
    }

    private function createVideo(): string
    {
        $name = 'test-'.Str::uuid().'.mp4';
        $this->testVideoPath = base_path("videos/{$name}");
        file_put_contents($this->testVideoPath, 'test video content');

        return $name;
    }
}
