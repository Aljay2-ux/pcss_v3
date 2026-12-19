<?php

use App\Http\Controllers\DashboardController;
use App\Http\Controllers\SimulationController;
use App\Http\Controllers\VideoTestController;
use Illuminate\Support\Facades\Route;

Route::get('/', DashboardController::class)->name('dashboard');
Route::get('/video-test', VideoTestController::class)->name('video-tests.index');
Route::get('/video-library/{filename}', [VideoTestController::class, 'librarySource'])
    ->name('video-library.source');
Route::post('/video-test/calibrate', [VideoTestController::class, 'calibrate'])
    ->middleware('throttle:60,1')
    ->name('video-tests.calibrate');
Route::post('/video-test', [VideoTestController::class, 'process'])
    ->middleware('throttle:60,1')
    ->name('video-tests.process');
Route::post('/cctv/ensure-server', [VideoTestController::class, 'ensureServer'])
    ->middleware('throttle:60,1')
    ->name('cctv.ensure-server');
Route::get('/video-test/result/{id}', [VideoTestController::class, 'result'])
    ->whereUuid('id')
    ->name('video-tests.result');
Route::post('/simulation', [SimulationController::class, 'update'])->name('simulation.update');
Route::post('/simulation/reset', [SimulationController::class, 'reset'])->name('simulation.reset');
Route::post('/logs/record', [DashboardController::class, 'recordDetection'])
    ->middleware('throttle:120,1')
    ->name('logs.record');
Route::get('/logs/export', [DashboardController::class, 'export'])->name('logs.export');