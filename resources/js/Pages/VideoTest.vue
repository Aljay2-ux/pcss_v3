<script setup>
import { computed, onBeforeUnmount, ref } from 'vue';

const props = defineProps({
    maxUploadMegabytes: {
        type: Number,
        default: 100,
    },
});

const fileInput = ref(null);
const selectedFile = ref(null);
const result = ref(null);
const errorMessage = ref('');
const isProcessing = ref(false);
const analysisProgress = ref(0);
const analysisStage = ref('idle');
const liveFrameUrl = ref('');
const liveWarningActive = ref(false);
const livePedestrianCount = ref(0);
const liveVehicleCount = ref(0);
const liveTimeSeconds = ref(0);
let activeController = null;

const summary = computed(() => result.value?.summary);
const isWarningActive = computed(() => (
    isProcessing.value ? liveWarningActive.value : Boolean(result.value?.warning)
));

function chooseFile(event) {
    const file = event.target.files?.[0] ?? null;
    if (!file) {
        return;
    }

    selectedFile.value = file;
    result.value = null;
    errorMessage.value = '';
    void processVideo();
}

function stopOrRemoveFile() {
    if (isProcessing.value && activeController) {
        activeController.abort();
        return;
    }

    selectedFile.value = null;
    result.value = null;
    liveFrameUrl.value = '';
    liveWarningActive.value = false;
    livePedestrianCount.value = 0;
    liveVehicleCount.value = 0;
    liveTimeSeconds.value = 0;
    analysisProgress.value = 0;
    analysisStage.value = 'idle';
    if (fileInput.value) {
        fileInput.value.value = '';
    }
}

function formatBytes(bytes) {
    if (bytes < 1024 * 1024) {
        return `${(bytes / 1024).toFixed(0)} KB`;
    }

    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

async function processVideo() {
    if (!selectedFile.value) {
        errorMessage.value = 'Pumili muna ng video file.';
        return;
    }

    activeController?.abort();
    const controller = new AbortController();
    activeController = controller;

    const formData = new FormData();
    formData.append('video', selectedFile.value);
    formData.append('include_frames', '1');
    formData.append('sync_serial', '1');

    isProcessing.value = true;
    analysisProgress.value = 0;
    analysisStage.value = 'loading_model';
    liveFrameUrl.value = '';
    liveWarningActive.value = false;
    livePedestrianCount.value = 0;
    liveVehicleCount.value = 0;
    liveTimeSeconds.value = 0;
    errorMessage.value = '';
    result.value = null;

    try {
        const response = await fetch('/video-test', {
            method: 'POST',
            headers: {
                'X-CSRF-TOKEN': document.querySelector('meta[name="csrf-token"]')?.content ?? '',
                Accept: 'application/x-ndjson',
            },
            body: formData,
            signal: controller.signal,
        });

        if (!response.ok) {
            const text = await response.text();
            let data = null;
            try {
                data = JSON.parse(text);
            } catch {
                data = null;
            }
            throw new Error(data?.errors?.video ?? data?.message ?? `HTTP ${response.status}`);
        }

        if (!response.body) {
            throw new Error('Hindi suportado ng browser ang live video stream.');
        }

        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';
        let completedResult = null;
        let streamError = null;

        const handleEvent = (line) => {
            if (!line.trim()) {
                return;
            }
            const event = JSON.parse(line);
            if (event.type === 'status') {
                analysisStage.value = event.phase;
            } else if (event.type === 'progress') {
                analysisStage.value = 'detecting';
                analysisProgress.value = event.progress_percent ?? 0;
                liveTimeSeconds.value = event.time_seconds ?? 0;
                liveWarningActive.value = Boolean(event.warning_active);
                livePedestrianCount.value = event.pedestrian_detections ?? 0;
                liveVehicleCount.value = event.vehicle_detections ?? 0;
                if (event.frame_jpeg) {
                    liveFrameUrl.value = `data:image/jpeg;base64,${event.frame_jpeg}`;
                }
            } else if (event.type === 'frame') {
                analysisStage.value = 'detecting';
                liveTimeSeconds.value = event.time_seconds ?? 0;
                liveWarningActive.value = Boolean(event.warning_active);
                if (typeof event.pedestrian_detections === 'number') {
                    livePedestrianCount.value = event.pedestrian_detections;
                }
                if (typeof event.vehicle_detections === 'number') {
                    liveVehicleCount.value = event.vehicle_detections;
                }
                if (event.frame_jpeg) {
                    liveFrameUrl.value = `data:image/jpeg;base64,${event.frame_jpeg}`;
                }
            } else if (event.type === 'complete') {
                analysisStage.value = 'complete';
                analysisProgress.value = 100;
                completedResult = event;
            } else if (event.type === 'error') {
                streamError = event;
            }
        };

        while (true) {
            const { done, value } = await reader.read();
            if (done) {
                break;
            }
            buffer += decoder.decode(value, { stream: true });
            const lines = buffer.split(/\r?\n/);
            buffer = lines.pop() ?? '';
            lines.forEach(handleEvent);
        }

        buffer += decoder.decode();
        if (buffer.trim()) {
            handleEvent(buffer);
        }

        if (streamError) {
            throw new Error(streamError.errors?.video ?? streamError.message ?? 'Hindi naproseso ang video.');
        }
        if (!completedResult) {
            throw new Error('Naputol ang live stream bago matapos ang video.');
        }

        result.value = completedResult;
        liveFrameUrl.value = '';
    } catch (error) {
        if (error.name !== 'AbortError') {
            errorMessage.value = error.message ?? 'Hindi naproseso ang video. Tingnan ang Laravel log para sa detalye.';
        }
        analysisStage.value = 'idle';
    } finally {
        if (activeController === controller) {
            activeController = null;
        }
        isProcessing.value = false;
    }
}

onBeforeUnmount(() => {
    activeController?.abort();
    selectedFile.value = null;
});
</script>

<template>
    <div class="video-test-page">
        <header class="video-test-topbar">
            <a class="video-test-brand" href="/" aria-label="Go to dashboard">
                <span class="video-test-brand-mark">PC</span>
                <span>
                    <strong>PCSS V3</strong>
                    <small>REAL-TIME VIDEO FEED</small>
                </span>
            </a>
            <a class="video-test-back" href="/">←  Dashboard</a>
        </header>

        <main class="video-test-content">
            <section class="video-test-intro">
                <span class="video-test-eyebrow">REAL-TIME YOLO DETECTION STREAM</span>
                <h1>Live pedestrian detection & warning demo</h1>
                <p>
                    Select a video file to start real-time frame-by-frame detection immediately. Bounding boxes and
                    pedestrian warnings trigger live as the feed plays.
                </p>
            </section>

            <div class="video-test-grid">
                <section class="video-test-card upload-card">
                    <div class="video-test-card-heading">
                        <span class="video-test-step">01</span>
                        <div>
                            <h2>Choose a test video</h2>
                            <p>Auto-plays live detection upon selection</p>
                        </div>
                    </div>

                    <label class="video-dropzone" :class="{ 'has-file': selectedFile }">
                        <input
                            ref="fileInput"
                            type="file"
                            accept="video/mp4,video/quicktime,video/x-msvideo,video/x-matroska,video/webm,.mp4,.mov,.avi,.mkv,.webm"
                            :disabled="isProcessing"
                            @change="chooseFile"
                        >
                        <span class="video-upload-icon" aria-hidden="true">↑</span>
                        <strong>{{ selectedFile ? 'Video loaded' : 'Click to select a video' }}</strong>
                        <span>Starts real-time detection feed automatically</span>
                    </label>

                    <div v-if="selectedFile" class="selected-video">
                        <span class="selected-video-icon" aria-hidden="true">▶</span>
                        <span class="selected-video-details">
                            <strong>{{ selectedFile.name }}</strong>
                            <small>{{ formatBytes(selectedFile.size) }}</small>
                        </span>
                        <button
                            class="remove-video-button"
                            type="button"
                            :aria-label="isProcessing ? 'Stop live feed' : 'Remove selected video'"
                            @click="stopOrRemoveFile"
                        >
                            ×
                        </button>
                    </div>

                    <div class="video-limit-note">
                        <span>Maximum upload: {{ maxUploadMegabytes }} MB</span>
                        <span>Real-time 1x stream</span>
                    </div>

                    <button
                        class="process-video-button"
                        type="button"
                        :disabled="!selectedFile"
                        @click="isProcessing ? stopOrRemoveFile() : processVideo()"
                    >
                        <span v-if="isProcessing" class="video-spinner" aria-hidden="true"></span>
                        {{ isProcessing
                            ? (analysisStage === 'loading_model' ? 'Starting live models… (Click to stop)' : `Live feed running ${analysisProgress}%… (Click to stop)`)
                            : (result ? 'Replay live detection feed' : 'Start live detection feed') }}
                    </button>

                    <div v-if="isProcessing" class="processing-progress" role="progressbar" :aria-valuenow="analysisProgress" aria-valuemin="0" aria-valuemax="100">
                        <span :style="{ width: `${analysisProgress}%` }"></span>
                    </div>

                    <p v-if="errorMessage" class="video-error" role="alert">{{ errorMessage }}</p>
                </section>

                <section v-if="isProcessing || result" class="video-test-card result-card">
                    <div class="video-test-card-heading">
                        <span class="video-test-step">02</span>
                        <div>
                            <h2>{{ isProcessing ? 'Live detection feed' : 'Annotated replay' }}</h2>
                            <p>{{ isProcessing ? `Streaming frame at ${liveTimeSeconds.toFixed(1)}s` : 'Completed stream · replay ready' }}</p>
                        </div>
                        <span :class="['result-status', isWarningActive ? 'warning' : 'clear']">
                            {{ isWarningActive ? 'PEDESTRIAN WARNING' : 'ROAD CLEAR' }}
                        </span>
                    </div>

                    <div :class="['video-replay-frame', { 'has-warning': isWarningActive }]">
                        <img
                            v-if="isProcessing && liveFrameUrl"
                            :src="liveFrameUrl"
                            alt="Real-time YOLO detection feed"
                            style="width: 100%; height: auto; display: block;"
                        >
                        <div v-else-if="isProcessing" style="padding: 3rem; text-align: center;">
                            Loading YOLO models for live stream…
                        </div>
                        <video
                            v-else-if="result?.video_url"
                            :key="result.video_url"
                            :src="result.video_url"
                            controls
                            autoplay
                            playsinline
                        >
                            Your browser does not support video playback.
                        </video>
                        <span class="replay-badge">{{ isProcessing ? 'LIVE FEED' : 'SIMULATED REPLAY' }}</span>
                    </div>

                    <div class="video-summary-grid">
                        <div>
                            <small>LIVE STATUS</small>
                            <strong>{{ isWarningActive ? 'WARNING' : 'CLEAR' }}</strong>
                        </div>
                        <div>
                            <small>PERSON DETECTIONS</small>
                            <strong>{{ isProcessing ? livePedestrianCount : summary?.pedestrian_detections ?? 0 }}</strong>
                        </div>
                        <div>
                            <small>VEHICLE DETECTIONS</small>
                            <strong>{{ isProcessing ? liveVehicleCount : summary?.vehicle_detections ?? 0 }}</strong>
                        </div>
                        <div>
                            <small>ELAPSED / DURATION</small>
                            <strong>{{ isProcessing ? `${liveTimeSeconds.toFixed(1)}s` : `${summary?.duration_seconds ?? 0}s` }}</strong>
                        </div>
                        <div v-if="summary">
                            <small>VIDEO SIZE</small>
                            <strong>{{ summary.width }} × {{ summary.height }}</strong>
                        </div>
                    </div>

                    <div class="warning-explanation">
                        <span aria-hidden="true">{{ isWarningActive ? '!' : '✓' }}</span>
                        <p v-if="isWarningActive">
                            Pedestrian detected inside the crossing zone! Warning trigger activated immediately.
                        </p>
                        <p v-else>
                            Monitoring crossing zone in real time. Warnings trigger automatically the instant a pedestrian enters.
                        </p>
                    </div>

                    <div v-if="summary?.events?.length" class="detection-events">
                        <h3>Sample detection events</h3>
                        <div class="detection-events-list">
                            <div v-for="(event, index) in summary.events" :key="`${event.frame}-${index}`">
                                <span>Frame {{ event.frame }} · {{ event.time_seconds }}s</span>
                                <strong>{{ event.class }}</strong>
                                <span>{{ (event.confidence * 100).toFixed(1) }}%</span>
                            </div>
                        </div>
                    </div>
                </section>

                <section v-else class="video-test-card ready-card">
                    <div class="ready-visual" aria-hidden="true">
                        <span class="ready-corner top-left"></span>
                        <span class="ready-corner top-right"></span>
                        <span class="ready-corner bottom-left"></span>
                        <span class="ready-corner bottom-right"></span>
                        <span class="ready-crosswalk"></span>
                        <span class="ready-person">●</span>
                        <span class="ready-detection">PEDESTRIAN</span>
                    </div>
                    <span class="video-test-eyebrow">REAL-TIME WORKFLOW</span>
                    <h2>Select → instant live detection</h2>
                    <p>
                        No waiting for full-video batch processing. As soon as you choose a video, frames stream live
                        with real-time bounding boxes and instant warning triggers.
                    </p>
                    <ul>
                        <li><span>1</span> Select a short road-crossing video</li>
                        <li><span>2</span> YOLO streams annotated frames live at 1x real-time speed</li>
                        <li><span>3</span> Pedestrian warnings trigger instantaneously on detection</li>
                    </ul>
                </section>
            </div>

            <footer class="video-test-footer">
                <span>LOCAL REAL-TIME STREAM MODE</span>
                <span>Uploaded clips stream live on this server.</span>
            </footer>
        </main>
    </div>
</template>