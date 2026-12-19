<script setup>
import {
    computed,
    nextTick,
    onBeforeUnmount,
    onMounted,
    ref,
    watch,
} from "vue";

const props = defineProps({
    events: {
        type: Array,
        default: () => [],
    },
    vehicles: {
        type: Array,
        default: () => [],
    },
    warnings: {
        type: Array,
        default: () => [],
    },
    availableVideos: {
        type: Array,
        default: () => [],
    },
});

const SKELETON_EDGES = [
    [0, 1],
    [0, 2],
    [0, 3],
    [0, 4],
    [0, 5],
    [5, 6],
    [5, 7],
    [6, 8],
    [8, 10],
    [7, 9],
    [9, 11],
    [6, 12],
    [7, 13],
    [12, 13],
    [12, 14],
    [14, 16],
    [13, 15],
    [15, 17],
];

const activePage = ref("live");
const relayTested = ref(false);
const selectedRoiHandle = ref(null);
const activeCalibrationHandle = ref(null);
const isDraggingWholeZone = ref(false);
const calibrationOverlay = ref(null);
const calibrationRoi = ref(null);
const draftCalibrationPoints = ref([]);
const calibrationDimensions = ref({ width: 1920, height: 1080 });
const calibrationFrameUrl = ref("");
const calibrationSampleTime = ref(0);
const calibrationConfidence = ref(null);
const calibrationConfirmed = ref(false);
const calibrationStatus = ref("idle");
const calibrationError = ref("");
const isCalibrating = ref(false);
const cameraAngle = ref("Sidewalk Pole · 3.5m Elevation");
const upstreamDistance = ref(45);
const confidenceThreshold = ref(0.65);
const activePeriod = ref("daytime");
const logSearch = ref("");
const currentTime = ref(new Date());
const libraryVideoInput = ref(null);
const uploadedFileInput = ref(null);
const uploadedFile = ref(null);
const selectedVideo = ref(null);
const sourceVideoUrl = ref("");
const uploadedResult = ref(null);
const previewVideo = ref(null);
const overlayCanvas = ref(null);
const videoError = ref("");
const isAnalyzingVideo = ref(false);
const isCancellingAnalysis = ref(false);
const isPreparingVideoFile = ref(false);
const userPausedVideo = ref(false);
const latestAiTime = ref(0);
const videoAnalysisProgress = ref(0);
const analysisTimeSeconds = ref(0);
const analysisDetectionCount = ref(0);
const analysisVehicleCount = ref(0);
const analysisStarted = ref(false);
const analysisStage = ref("idle");
const videoPlaybackTime = ref(0);

const detectionTimeline = ref([]);
let activeAnalysisController = null;
let activeCalibrationController = null;
let analysisCancelRequested = false;
let isSyncPaused = false;
let activeObjectUrl = null;
let renderAnimationFrameId = null;
let clockTimer;
let zoneDragOrigin = null;
let zoneDragSnapshot = null;

function getDefaultCalibrationBox() {
    return [
        [0.25, 0.65],
        [0.75, 0.65],
        [0.82, 0.9],
        [0.18, 0.9],
    ];
}

const draftPolylinePoints = computed(() =>
    draftCalibrationPoints.value
        .map(
            ([x, y]) =>
                `${x * calibrationDimensions.value.width},${y * calibrationDimensions.value.height}`,
        )
        .join(" "),
);

const calibrationPolygonPoints = computed(() =>
    (calibrationRoi.value ?? [])
        .map(
            ([x, y]) =>
                `${x * calibrationDimensions.value.width},${y * calibrationDimensions.value.height}`,
        )
        .join(" "),
);

const currentFrameState = computed(() => {
    const timeline = detectionTimeline.value;
    if (!timeline.length) {
        return null;
    }

    const t = videoPlaybackTime.value;
    let best = timeline[0];
    for (let i = 0; i < timeline.length; i += 1) {
        if (timeline[i].time_seconds <= t + 0.08) {
            best = timeline[i];
        } else {
            break;
        }
    }

    if (t - best.time_seconds > 0.35) {
        return null;
    }

    return best;
});

const isVideoWarningActive = computed(() =>
    Boolean(currentFrameState.value?.warning_active),
);
const isPedestrianDetected = computed(() =>
    Boolean(selectedVideo.value && isVideoWarningActive.value),
);

let lastSyncedArduinoWarning = null;

function syncArduinoWarning(active, force = false) {
    const state = Boolean(active);
    if (!force && lastSyncedArduinoWarning === state) {
        return;
    }
    lastSyncedArduinoWarning = state;

    fetch("http://127.0.0.1:8765/warning", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ active: state }),
    }).catch(() => {});
}

watch(
    isPedestrianDetected,
    (active) => {
        syncArduinoWarning(active);
    },
    { immediate: true },
);

const pageDetails = computed(() => {
    const pages = {
        live: {
            title: "Live monitoring",
            badge: "REAL-TIME VIDEO FEED  /  CAM 01",
        },
        calibration: {
            title: "Camera & zone calibration",
            description:
                "Drag the corners or move the box directly over the crosswalk.",
            badge: "CROSSWALK ZONE  /  YOLO",
        },
        logs: {
            title: "Detection database",
            description:
                "A transparent record of every detection, vehicle, and roadside response.",
            badge: "LOCAL DATABASE  /  MYSQL",
        },
    };

    return pages[activePage.value];
});

const filteredEvents = computed(() =>
    props.events.filter((event) => {
        const query = logSearch.value.trim().toLowerCase();
        const date = event.occurred_at ? new Date(event.occurred_at) : null;
        const hour = date
            ? Number(
                  new Intl.DateTimeFormat("en", {
                      hour: "2-digit",
                      hourCycle: "h23",
                      timeZone: "Asia/Manila",
                  }).format(date),
              )
            : 0;
        const matchesPeriod =
            activePeriod.value === "all" ||
            (activePeriod.value === "daytime" && hour >= 6 && hour < 18) ||
            (activePeriod.value === "evening" && (hour >= 18 || hour < 6));
        const matchesSearch =
            !query ||
            `${event.event_id} ${event.zone_location} ${event.pedestrian_count}`
                .toLowerCase()
                .includes(query);

        return matchesPeriod && matchesSearch;
    }),
);

const filteredVehicles = computed(() =>
    props.vehicles.filter((vehicle) => {
        const query = logSearch.value.trim().toLowerCase();
        const matchesSearch =
            !query ||
            `${vehicle.vehicle_id} ${vehicle.vehicle_type} ${vehicle.status}`
                .toLowerCase()
                .includes(query);

        return matchesSearch;
    }),
);

const filteredWarnings = computed(() =>
    props.warnings.filter((warning) => {
        const query = logSearch.value.trim().toLowerCase();
        const matchesSearch =
            !query ||
            `${warning.trigger_id} ${warning.event_id} ${warning.vehicle_id} ${warning.trigger_status}`
                .toLowerCase()
                .includes(query);

        return matchesSearch;
    }),
);

const clockLabel = computed(() =>
    new Intl.DateTimeFormat("en-PH", {
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
        hour12: false,
        timeZone: "Asia/Manila",
    }).format(currentTime.value),
);

function revokeActiveObjectUrl() {
    if (activeObjectUrl) {
        URL.revokeObjectURL(activeObjectUrl);
        activeObjectUrl = null;
    }
}

async function loadLibraryVideoBlob(videoUrl) {
    const response = await fetch(videoUrl);
    if (!response.ok) {
        throw new Error(
            `Hindi ma-load ang video file (HTTP ${response.status}).`,
        );
    }
    const blob = await response.blob();
    revokeActiveObjectUrl();
    activeObjectUrl = URL.createObjectURL(blob);
    return activeObjectUrl;
}

function stopCanvasRenderLoop() {
    if (renderAnimationFrameId !== null) {
        window.cancelAnimationFrame(renderAnimationFrameId);
        renderAnimationFrameId = null;
    }
}

function syncPlaybackWithAiStream() {
    const video = previewVideo.value;
    if (!video || !selectedVideo.value) {
        return;
    }

    if (!isAnalyzingVideo.value) {
        if (video.playbackRate !== 1) {
            video.playbackRate = 1;
        }
        if (
            isSyncPaused &&
            video.paused &&
            !video.ended &&
            !userPausedVideo.value
        ) {
            isSyncPaused = false;
            video.play().catch(() => {});
            startCanvasRenderLoop();
        }
        return;
    }

    const lead = latestAiTime.value - video.currentTime;
    const hasAiFrames = analysisStarted.value && lead >= 0.02;

    if (!hasAiFrames) {
        if (!video.paused && !video.ended) {
            isSyncPaused = true;
            video.pause();
        }
        return;
    }

    const targetRate = lead < 0.4 ? 0.85 : 1.0;
    if (Math.abs(video.playbackRate - targetRate) > 0.01) {
        video.playbackRate = targetRate;
    }

    if (
        video.paused &&
        !video.ended &&
        !userPausedVideo.value &&
        video.readyState >= 2
    ) {
        isSyncPaused = false;
        video.play().catch(() => {});
        startCanvasRenderLoop();
    }
}

function startCanvasRenderLoop() {
    stopCanvasRenderLoop();
    const tick = () => {
        const video = previewVideo.value;
        if (video) {
            videoPlaybackTime.value = video.currentTime;
            syncPlaybackWithAiStream();
        }
        renderOverlayFrame();
        if (
            previewVideo.value &&
            !previewVideo.value.paused &&
            !previewVideo.value.ended
        ) {
            renderAnimationFrameId = window.requestAnimationFrame(tick);
        } else {
            renderAnimationFrameId = null;
        }
    };
    renderAnimationFrameId = window.requestAnimationFrame(tick);
}

function renderOverlayFrame() {
    const canvas = overlayCanvas.value;
    const video = previewVideo.value;
    if (!canvas || !video) {
        return;
    }

    const displayWidth = video.clientWidth;
    const displayHeight = video.clientHeight;
    if (displayWidth <= 0 || displayHeight <= 0) {
        return;
    }

    if (canvas.width !== displayWidth || canvas.height !== displayHeight) {
        canvas.width = displayWidth;
        canvas.height = displayHeight;
    }

    const ctx = canvas.getContext("2d");
    ctx.clearRect(0, 0, displayWidth, displayHeight);

    const state = currentFrameState.value;
    const srcWidth = video.videoWidth || state?.width || 1920;
    const srcHeight = video.videoHeight || state?.height || 1080;

    const scale = Math.min(displayWidth / srcWidth, displayHeight / srcHeight);
    const drawnWidth = srcWidth * scale;
    const drawnHeight = srcHeight * scale;
    const offsetX = (displayWidth - drawnWidth) / 2;
    const offsetY = (displayHeight - drawnHeight) / 2;

    if (
        Array.isArray(calibrationRoi.value) &&
        calibrationRoi.value.length === 4
    ) {
        ctx.save();
        ctx.beginPath();
        calibrationRoi.value.forEach(([nx, ny], idx) => {
            const px = offsetX + nx * drawnWidth;
            const py = offsetY + ny * drawnHeight;
            if (idx === 0) {
                ctx.moveTo(px, py);
            } else {
                ctx.lineTo(px, py);
            }
        });
        ctx.closePath();
        ctx.fillStyle = state?.warning_active
            ? "rgba(239, 68, 68, 0.16)"
            : "rgba(245, 158, 11, 0.10)";
        ctx.fill();
        ctx.lineWidth = 2;
        ctx.strokeStyle = state?.warning_active ? "#ef4444" : "#f59e0b";
        ctx.stroke();
        ctx.restore();
    }

    if (!state) {
        return;
    }

    const detections = state.detections ?? [];
    ctx.font = "600 12px ui-monospace, SFMono-Regular, Menlo, monospace";
    ctx.textBaseline = "top";

    for (const det of detections) {
        const [bx1, by1, bx2, by2] = det.bbox;
        const x = offsetX + bx1 * scale;
        const y = offsetY + by1 * scale;
        const w = (bx2 - bx1) * scale;
        const h = (by2 - by1) * scale;
        const isPerson = det.type === "person";
        const color = isPerson
            ? det.in_zone
                ? "#ef4444"
                : "#38bdf8"
            : "#facc15";

        ctx.strokeStyle = color;
        ctx.lineWidth = 2;
        ctx.strokeRect(x, y, w, h);

        const shortId = det.track_id
            ? String(det.track_id).split("-").pop()
            : "—";
        const label = `${det.class} #${shortId} ${Math.round(det.confidence * 100)}%`;
        const textMetrics = ctx.measureText(label);
        const labelW = textMetrics.width + 10;
        const labelH = 18;
        const labelY = Math.max(offsetY, y - labelH);

        ctx.fillStyle = "rgba(12, 20, 27, 0.85)";
        ctx.fillRect(x, labelY, labelW, labelH);
        ctx.fillStyle = color;
        ctx.fillText(label, x + 5, labelY + 3);

        const keypoints = det.keypoints ?? [];
        if (keypoints.length) {
            ctx.strokeStyle = "#22d3ee";
            ctx.lineWidth = 1.5;
            for (const [sIdx, eIdx] of SKELETON_EDGES) {
                if (sIdx >= keypoints.length || eIdx >= keypoints.length) {
                    continue;
                }
                const s = keypoints[sIdx];
                const e = keypoints[eIdx];
                if (s[2] < 0.25 || e[2] < 0.25) {
                    continue;
                }
                ctx.beginPath();
                ctx.moveTo(offsetX + s[0] * scale, offsetY + s[1] * scale);
                ctx.lineTo(offsetX + e[0] * scale, offsetY + e[1] * scale);
                ctx.stroke();
            }

            ctx.fillStyle = "#22d3ee";
            for (const [kx, ky, kconf] of keypoints) {
                if (kconf >= 0.25) {
                    ctx.beginPath();
                    ctx.arc(
                        offsetX + kx * scale,
                        offsetY + ky * scale,
                        2.5,
                        0,
                        Math.PI * 2,
                    );
                    ctx.fill();
                }
            }
        }
    }

    // if (state.warning_active) {
    //     const bannerX = offsetX + 14;
    //     const bannerY = offsetY + 14;
    //     // ctx.fillStyle = "#dc2626";
    //     // ctx.fillRect(bannerX, bannerY, 224, 34);
    //     // ctx.fillStyle = "#ffffff";
    //     // ctx.font = "700 14px ui-sans-serif, system-ui, sans-serif";
    //     // ctx.fillText("⚠ PEDESTRIAN WARNING", bannerX + 12, bannerY + 9);
    // }
}

function drawVideoElementToDataUrl(videoEl) {
    const width = videoEl.videoWidth || 1920;
    const height = videoEl.videoHeight || 1080;
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext("2d");
    ctx.drawImage(videoEl, 0, 0, width, height);

    return {
        dataUrl: canvas.toDataURL("image/jpeg", 0.88),
        width,
        height,
        time: Number.isFinite(videoEl.currentTime) ? videoEl.currentTime : 0,
    };
}

function captureLocalVideoFrame(videoUrl) {
    return new Promise((resolve, reject) => {
        const tempVideo = document.createElement("video");
        tempVideo.muted = true;
        tempVideo.playsInline = true;
        tempVideo.preload = "auto";
        tempVideo.crossOrigin = "anonymous";

        let settled = false;
        const cleanup = () => {
            tempVideo.onloadeddata = null;
            tempVideo.onseeked = null;
            tempVideo.onerror = null;
            tempVideo.removeAttribute("src");
            tempVideo.load();
        };

        const finishSuccess = () => {
            if (settled) {
                return;
            }
            settled = true;
            try {
                const frame = drawVideoElementToDataUrl(tempVideo);
                cleanup();
                resolve(frame);
            } catch (err) {
                cleanup();
                reject(err);
            }
        };

        const timer = window.setTimeout(() => {
            if (tempVideo.readyState >= 2 && tempVideo.videoWidth > 0) {
                finishSuccess();
            } else if (!settled) {
                settled = true;
                cleanup();
                reject(new Error("Timeout loading local video frame"));
            }
        }, 2500);

        tempVideo.onloadeddata = () => {
            const duration = tempVideo.duration;
            const targetTime =
                Number.isFinite(duration) && duration > 0.3
                    ? Math.min(0.5, duration * 0.1)
                    : 0;
            if (
                targetTime > 0 &&
                Math.abs(tempVideo.currentTime - targetTime) > 0.05
            ) {
                tempVideo.currentTime = targetTime;
            } else {
                window.clearTimeout(timer);
                finishSuccess();
            }
        };

        tempVideo.onseeked = () => {
            window.clearTimeout(timer);
            finishSuccess();
        };

        tempVideo.onerror = () => {
            if (!settled) {
                settled = true;
                window.clearTimeout(timer);
                cleanup();
                reject(new Error("Browser could not decode video frame"));
            }
        };

        tempVideo.src = videoUrl;
    });
}

async function loadInstantCalibrationFrame() {
    if (!selectedVideo.value || !sourceVideoUrl.value) {
        return;
    }

    calibrationError.value = "";
    if (!calibrationRoi.value) {
        calibrationRoi.value = getDefaultCalibrationBox();
    }

    const liveVid = previewVideo.value;
    if (liveVid && liveVid.readyState >= 2 && liveVid.videoWidth > 0) {
        try {
            const frame = drawVideoElementToDataUrl(liveVid);
            calibrationFrameUrl.value = frame.dataUrl;
            calibrationDimensions.value = {
                width: frame.width,
                height: frame.height,
            };
            calibrationSampleTime.value = frame.time;
            calibrationStatus.value = calibrationConfirmed.value
                ? "confirmed"
                : "adjusting";
            return;
        } catch {
            // Fall through to offscreen capture
        }
    }

    try {
        const frame = await captureLocalVideoFrame(sourceVideoUrl.value);
        calibrationFrameUrl.value = frame.dataUrl;
        calibrationDimensions.value = {
            width: frame.width,
            height: frame.height,
        };
        calibrationSampleTime.value = frame.time;
        calibrationStatus.value = calibrationConfirmed.value
            ? "confirmed"
            : "adjusting";
    } catch {
        await autoCalibrateVideo(
            selectedVideo.value.name,
            calibrationConfirmed.value,
            false,
        );
    }
}

function openPage(page) {
    activePage.value = page;
    if (page === "calibration" && selectedVideo.value) {
        if (!calibrationRoi.value) {
            calibrationRoi.value = getDefaultCalibrationBox();
        }
        if (!calibrationFrameUrl.value) {
            void loadInstantCalibrationFrame();
        }
    }
}

function exportCsv() {
    window.location.href = `/logs/export?search=${encodeURIComponent(logSearch.value)}`;
}

function resetVideoSessionState() {
    stopCanvasRenderLoop();
    activeAnalysisController?.abort();
    activeAnalysisController = null;
    activeCalibrationController?.abort();
    activeCalibrationController = null;
    isCalibrating.value = false;
    isPreparingVideoFile.value = false;
    userPausedVideo.value = false;
    isSyncPaused = false;
    latestAiTime.value = 0;
    uploadedResult.value = null;
    detectionTimeline.value = [];
    draftCalibrationPoints.value = [];
    activeCalibrationHandle.value = null;
    isDraggingWholeZone.value = false;
    videoPlaybackTime.value = 0;
    videoAnalysisProgress.value = 0;
    analysisTimeSeconds.value = 0;
    analysisDetectionCount.value = 0;
    analysisVehicleCount.value = 0;
    analysisStarted.value = false;
    analysisStage.value = "ready";
    videoError.value = "";
    calibrationError.value = "";
    calibrationFrameUrl.value = "";
    calibrationSampleTime.value = 0;
    calibrationConfidence.value = null;
}

async function startNativePlaybackAndDetection(alreadyAnalyzing = false) {
    await nextTick();
    userPausedVideo.value = false;
    videoPlaybackTime.value = 0;

    if (previewVideo.value) {
        previewVideo.value.currentTime = 0;
        previewVideo.value.playbackRate = 1.0;
        if (analysisStarted.value && latestAiTime.value >= 0.02) {
            isSyncPaused = false;
            previewVideo.value.play().catch(() => {});
            startCanvasRenderLoop();
        } else {
            isSyncPaused = true;
            previewVideo.value.pause();
            renderOverlayFrame();
        }
    }

    if (!alreadyAnalyzing) {
        void analyzeVideo();
    }
}

function handleVideoMetadataLoaded() {
    const video = previewVideo.value;
    if (video && video.videoWidth === 0) {
        videoError.value =
            "Hindi ma-decode ng browser ang video codec ng file na ito. I-convert muna sa H.264 (.mp4) para mag-play nang malinaw.";
    }
    renderOverlayFrame();
}

function handleVideoDataReady() {
    renderOverlayFrame();
    syncPlaybackWithAiStream();
}

function handleVideoPlay() {
    isSyncPaused = false;
    userPausedVideo.value = false;
    startCanvasRenderLoop();
}

function handleVideoPause() {
    if (!isSyncPaused && previewVideo.value && !previewVideo.value.ended) {
        userPausedVideo.value = true;
    }
    renderOverlayFrame();
}

function triggerVideoUpload() {
    uploadedFileInput.value?.click();
}

function chooseUploadedVideo(event) {
    const file = event.target.files?.[0] ?? null;
    if (!file) {
        return;
    }

    resetVideoSessionState();
    revokeActiveObjectUrl();
    activeObjectUrl = URL.createObjectURL(file);

    uploadedFile.value = file;
    selectedVideo.value = { name: file.name, isUpload: true };
    sourceVideoUrl.value = activeObjectUrl;

    if (libraryVideoInput.value) {
        libraryVideoInput.value.value = "";
    }

    const savedCalibration = readSavedCalibration(file.name);
    if (savedCalibration) {
        calibrationRoi.value = savedCalibration.points;
        calibrationDimensions.value = savedCalibration.dimensions;
        calibrationConfirmed.value = true;
        calibrationStatus.value = "confirmed";
        activePage.value = "live";
        void startNativePlaybackAndDetection();
    } else {
        calibrationRoi.value = getDefaultCalibrationBox();
        draftCalibrationPoints.value = [];
        calibrationDimensions.value = { width: 1920, height: 1080 };
        calibrationConfirmed.value = false;
        calibrationStatus.value = "adjusting";
        activePage.value = "calibration";
        void loadInstantCalibrationFrame();
    }
}

async function chooseLibraryVideo(event) {
    const name = event.target.value;
    if (!name) {
        return;
    }

    const video = props.availableVideos.find(
        (availableVideo) => availableVideo.name === name,
    );
    if (!video) {
        videoError.value =
            "Hindi makita ang napiling video sa PCSS_V3/videos/.";
        return;
    }

    resetVideoSessionState();
    revokeActiveObjectUrl();
    uploadedFile.value = null;
    if (uploadedFileInput.value) {
        uploadedFileInput.value.value = "";
    }

    selectedVideo.value = { name: video.name, isUpload: false };

    const savedCalibration = readSavedCalibration(video.name);
    if (savedCalibration) {
        calibrationRoi.value = savedCalibration.points;
        calibrationDimensions.value = savedCalibration.dimensions;
        calibrationConfirmed.value = true;
        calibrationStatus.value = "confirmed";
        activePage.value = "live";
        void analyzeVideo();
    }

    isPreparingVideoFile.value = true;
    try {
        sourceVideoUrl.value = await loadLibraryVideoBlob(video.url);
    } catch {
        sourceVideoUrl.value = video.url;
    } finally {
        isPreparingVideoFile.value = false;
    }

    if (savedCalibration) {
        void startNativePlaybackAndDetection(true);
    } else {
        calibrationRoi.value = getDefaultCalibrationBox();
        draftCalibrationPoints.value = [];
        calibrationDimensions.value = { width: 1920, height: 1080 };
        calibrationConfirmed.value = false;
        calibrationStatus.value = "adjusting";
        activePage.value = "calibration";
        void loadInstantCalibrationFrame();
    }
}

function clearVideo() {
    resetVideoSessionState();
    revokeActiveObjectUrl();
    uploadedFile.value = null;
    selectedVideo.value = null;
    sourceVideoUrl.value = "";
    analysisStage.value = "idle";
    calibrationRoi.value = null;
    draftCalibrationPoints.value = [];
    calibrationConfirmed.value = false;
    calibrationStatus.value = "idle";
    syncArduinoWarning(false, true);
    if (libraryVideoInput.value) {
        libraryVideoInput.value.value = "";
    }
    if (uploadedFileInput.value) {
        uploadedFileInput.value.value = "";
    }
}

function readSavedCalibration(videoName) {
    try {
        const saved = window.localStorage.getItem(
            `pcss-crosswalk-roi:${videoName}`,
        );
        if (!saved) {
            return null;
        }

        const calibration = JSON.parse(saved);
        if (
            !Array.isArray(calibration.points) ||
            calibration.points.length !== 4 ||
            !isValidCalibrationPolygon(calibration.points)
        ) {
            return null;
        }

        return {
            points: calibration.points,
            dimensions: calibration.dimensions ?? { width: 1920, height: 1080 },
        };
    } catch {
        return null;
    }
}

function getNormalizedPointerPosition(event) {
    const bounds = calibrationOverlay.value?.getBoundingClientRect();
    if (!bounds || bounds.width <= 0 || bounds.height <= 0) {
        return null;
    }

    return [
        Math.max(0, Math.min(1, (event.clientX - bounds.left) / bounds.width)),
        Math.max(0, Math.min(1, (event.clientY - bounds.top) / bounds.height)),
    ];
}

function orderPolygonCorners(points) {
    const cx = points.reduce((sum, p) => sum + p[0], 0) / points.length;
    const cy = points.reduce((sum, p) => sum + p[1], 0) / points.length;

    return [...points].sort(
        (a, b) =>
            Math.atan2(a[1] - cy, a[0] - cx) - Math.atan2(b[1] - cy, b[0] - cx),
    );
}

function handleCalibrationCanvasClick(event) {
    if (calibrationRoi.value || !calibrationFrameUrl.value) {
        return;
    }

    const pos = getNormalizedPointerPosition(event);
    if (!pos) {
        return;
    }

    const nextPoints = [...draftCalibrationPoints.value, pos];

    if (nextPoints.length < 4) {
        draftCalibrationPoints.value = nextPoints;
        calibrationStatus.value = "manual";
        calibrationError.value = "";
        return;
    }

    const ordered = orderPolygonCorners(nextPoints);
    if (!isValidCalibrationPolygon(ordered)) {
        draftCalibrationPoints.value = [];
        calibrationError.value =
            "I-click nang maayos ang 4 na magkakahiwalay na kanto ng crosswalk.";
        return;
    }

    draftCalibrationPoints.value = [];
    calibrationRoi.value = ordered;
    calibrationConfirmed.value = false;
    calibrationStatus.value = "adjusting";
    calibrationError.value = "";
}

function startCornerDrag(index, event) {
    if (!calibrationRoi.value) {
        return;
    }

    activeCalibrationHandle.value = index;
    selectedRoiHandle.value = index + 1;
    isDraggingWholeZone.value = false;
    calibrationOverlay.value?.setPointerCapture?.(event.pointerId);
}

function startPolygonDrag(event) {
    if (!calibrationRoi.value) {
        return;
    }

    const pos = getNormalizedPointerPosition(event);
    if (!pos) {
        return;
    }

    isDraggingWholeZone.value = true;
    activeCalibrationHandle.value = null;
    zoneDragOrigin = pos;
    zoneDragSnapshot = calibrationRoi.value.map((point) => [...point]);
    calibrationOverlay.value?.setPointerCapture?.(event.pointerId);
}

function handleCalibrationPointerMove(event) {
    if (activeCalibrationHandle.value !== null) {
        updateCalibrationPoint(activeCalibrationHandle.value, event);
        return;
    }

    if (isDraggingWholeZone.value && zoneDragOrigin && zoneDragSnapshot) {
        const pos = getNormalizedPointerPosition(event);
        if (!pos) {
            return;
        }

        const rawDx = pos[0] - zoneDragOrigin[0];
        const rawDy = pos[1] - zoneDragOrigin[1];
        const minX = Math.min(...zoneDragSnapshot.map((p) => p[0]));
        const maxX = Math.max(...zoneDragSnapshot.map((p) => p[0]));
        const minY = Math.min(...zoneDragSnapshot.map((p) => p[1]));
        const maxY = Math.max(...zoneDragSnapshot.map((p) => p[1]));

        const dx = Math.max(-minX, Math.min(1 - maxX, rawDx));
        const dy = Math.max(-minY, Math.min(1 - maxY, rawDy));

        calibrationRoi.value = zoneDragSnapshot.map(([px, py]) => [
            px + dx,
            py + dy,
        ]);
        calibrationConfirmed.value = false;
        calibrationStatus.value = "adjusting";
    }
}

function endCalibrationDrag(event) {
    if (
        event?.pointerId !== undefined &&
        calibrationOverlay.value?.hasPointerCapture?.(event.pointerId)
    ) {
        calibrationOverlay.value.releasePointerCapture(event.pointerId);
    }
    activeCalibrationHandle.value = null;
    isDraggingWholeZone.value = false;
    zoneDragOrigin = null;
    zoneDragSnapshot = null;
}

function undoDraftPoint() {
    if (draftCalibrationPoints.value.length > 0) {
        draftCalibrationPoints.value = draftCalibrationPoints.value.slice(
            0,
            -1,
        );
    }
}

function resetManualCalibration() {
    calibrationRoi.value = null;
    draftCalibrationPoints.value = [];
    activeCalibrationHandle.value = null;
    isDraggingWholeZone.value = false;
    calibrationConfidence.value = null;
    calibrationConfirmed.value = false;
    calibrationStatus.value = "manual";
    calibrationError.value = "";
}

async function autoCalibrateVideo(
    videoName = selectedVideo.value?.name,
    preserveConfirmed = false,
    applyAutoSuggestion = false,
) {
    if (!videoName) {
        return;
    }

    activeCalibrationController?.abort();
    const controller = new AbortController();
    activeCalibrationController = controller;
    isCalibrating.value = true;
    calibrationStatus.value = "detecting";
    calibrationError.value = "";

    try {
        const formData = new FormData();
        if (uploadedFile.value) {
            formData.append("video", uploadedFile.value);
        } else {
            formData.append("video_name", videoName);
        }
        formData.append(
            "roi",
            JSON.stringify(calibrationRoi.value ?? getDefaultCalibrationBox()),
        );

        const response = await fetch("/video-test/calibrate", {
            method: "POST",
            headers: {
                "X-CSRF-TOKEN":
                    document.querySelector('meta[name="csrf-token"]')
                        ?.content ?? "",
                Accept: "application/json",
            },
            body: formData,
            signal: controller.signal,
        });
        const result = await response.json();
        if (!response.ok) {
            throw new Error(
                result?.errors?.video ??
                    result?.message ??
                    "Hindi ma-load ang frame ng video.",
            );
        }

        if (result.frame_data_url) {
            calibrationFrameUrl.value = result.frame_data_url;
        }
        if (result.width && result.height) {
            calibrationDimensions.value = {
                width: result.width,
                height: result.height,
            };
        }
        calibrationSampleTime.value = Number.isFinite(
            result.sample_time_seconds,
        )
            ? result.sample_time_seconds
            : 0;

        if (preserveConfirmed) {
            calibrationStatus.value = "confirmed";
            return;
        }

        if (!applyAutoSuggestion || !Array.isArray(result.roi)) {
            if (!calibrationRoi.value) {
                calibrationRoi.value = getDefaultCalibrationBox();
            }
            calibrationStatus.value = "adjusting";
            if (applyAutoSuggestion && result.message) {
                calibrationError.value = result.message;
            }
            return;
        }

        draftCalibrationPoints.value = [];
        calibrationRoi.value = [
            [result.roi[0], result.roi[1]],
            [result.roi[2], result.roi[3]],
            [result.roi[4], result.roi[5]],
            [result.roi[6], result.roi[7]],
        ];
        calibrationConfidence.value = result.confidence;
        calibrationConfirmed.value = false;
        calibrationStatus.value = "suggested";
    } catch (error) {
        if (error.name !== "AbortError") {
            calibrationError.value =
                error.message ?? "Hindi ma-detect ang crosswalk.";
            calibrationStatus.value = preserveConfirmed
                ? "confirmed"
                : "adjusting";
        }
    } finally {
        if (activeCalibrationController === controller) {
            activeCalibrationController = null;
            isCalibrating.value = false;
        }
    }
}

function useManualCalibration() {
    if (!selectedVideo.value) {
        return;
    }

    draftCalibrationPoints.value = [];
    activeCalibrationHandle.value = null;
    isDraggingWholeZone.value = false;
    calibrationRoi.value = getDefaultCalibrationBox();
    calibrationConfidence.value = null;
    calibrationConfirmed.value = false;
    calibrationStatus.value = "adjusting";
    calibrationError.value = "";
}

function updateCalibrationPoint(index, event) {
    const pos = getNormalizedPointerPosition(event);
    if (!pos || !calibrationRoi.value) {
        return;
    }

    const next = calibrationRoi.value.map((point) => [...point]);
    next[index] = pos;
    calibrationRoi.value = next;
    calibrationConfirmed.value = false;
    calibrationStatus.value = "adjusting";
}

function isValidCalibrationPolygon(points) {
    if (!Array.isArray(points) || points.length !== 4) {
        return false;
    }

    const crossProducts = points.map((point, index) => {
        const next = points[(index + 1) % 4];
        const afterNext = points[(index + 2) % 4];

        return (
            (next[0] - point[0]) * (afterNext[1] - next[1]) -
            (next[1] - point[1]) * (afterNext[0] - next[0])
        );
    });

    return (
        crossProducts.every((value) => value > 0.000001) ||
        crossProducts.every((value) => value < -0.000001)
    );
}

function confirmCalibration() {
    if (!isValidCalibrationPolygon(calibrationRoi.value)) {
        calibrationError.value =
            "I-click o i-drag ang apat na corner para makabuo ng sarado at hindi nagkakrus na zone.";
        return;
    }

    calibrationConfirmed.value = true;
    calibrationStatus.value = "confirmed";
    calibrationError.value = "";
    try {
        window.localStorage.setItem(
            `pcss-crosswalk-roi:${selectedVideo.value.name}`,
            JSON.stringify({
                points: calibrationRoi.value,
                dimensions: calibrationDimensions.value,
            }),
        );
    } catch {
        // Ignore storage quota errors
    }
    activePage.value = "live";
    void startNativePlaybackAndDetection();
}

function cancelVideoAnalysis() {
    if (!activeAnalysisController || isCancellingAnalysis.value) {
        return;
    }

    analysisCancelRequested = true;
    isCancellingAnalysis.value = true;
    analysisStage.value = "cancelling";
    activeAnalysisController.abort();
}

function cancelOrClearVideo() {
    if (isAnalyzingVideo.value) {
        cancelVideoAnalysis();
        return;
    }

    clearVideo();
}

async function analyzeVideo() {
    if (!selectedVideo.value) {
        return;
    }

    if (
        !Array.isArray(calibrationRoi.value) ||
        calibrationRoi.value.length !== 4
    ) {
        calibrationRoi.value = getDefaultCalibrationBox();
        activePage.value = "calibration";
        void loadInstantCalibrationFrame();
        return;
    }

    const formData = new FormData();
    if (uploadedFile.value) {
        formData.append("video", uploadedFile.value);
    } else {
        formData.append("video_name", selectedVideo.value.name);
    }
    formData.append("roi", JSON.stringify(calibrationRoi.value));

    isAnalyzingVideo.value = true;
    videoAnalysisProgress.value = 0;
    analysisTimeSeconds.value = 0;
    analysisDetectionCount.value = 0;
    analysisVehicleCount.value = 0;
    latestAiTime.value = 0;
    analysisStarted.value = false;
    analysisStage.value = "loading_model";
    detectionTimeline.value = [];
    videoError.value = "";
    uploadedResult.value = null;
    analysisCancelRequested = false;
    isCancellingAnalysis.value = false;
    let controller = null;

    try {
        controller = new AbortController();
        activeAnalysisController = controller;
        let responseBuffer = "";
        let completedResult = null;
        let streamError = null;
        const timelineBuffer = [];

        const handleStreamEvent = (line) => {
            if (!line.trim()) {
                return;
            }

            const event = JSON.parse(line);
            if (event.type === "status") {
                analysisStage.value = event.phase;
            } else if (event.type === "progress") {
                analysisStage.value = "detecting";
                analysisStarted.value = true;
                videoAnalysisProgress.value = event.progress_percent ?? 0;
                analysisTimeSeconds.value = event.time_seconds ?? 0;
                analysisDetectionCount.value = event.pedestrian_detections ?? 0;
                analysisVehicleCount.value = event.vehicle_detections ?? 0;
                latestAiTime.value = Math.max(
                    latestAiTime.value,
                    event.time_seconds ?? 0,
                );
                timelineBuffer.push({
                    time_seconds: event.time_seconds,
                    width: event.width,
                    height: event.height,
                    warning_active: Boolean(event.warning_active),
                    detections: event.detections ?? [],
                });
                detectionTimeline.value = [...timelineBuffer];
                renderOverlayFrame();
                syncPlaybackWithAiStream();
            } else if (event.type === "complete") {
                analysisStage.value = "complete";
                videoAnalysisProgress.value = 100;
                completedResult = event;
                if (previewVideo.value) {
                    previewVideo.value.playbackRate = 1.0;
                    if (
                        previewVideo.value.paused &&
                        !previewVideo.value.ended &&
                        !userPausedVideo.value
                    ) {
                        isSyncPaused = false;
                        previewVideo.value.play().catch(() => {});
                        startCanvasRenderLoop();
                    }
                }
            } else if (event.type === "error") {
                analysisStage.value = "error";
                streamError = event;
            }
        };

        const response = await fetch("/video-test", {
            method: "POST",
            headers: {
                "X-CSRF-TOKEN":
                    document.querySelector('meta[name="csrf-token"]')
                        ?.content ?? "",
                Accept: "application/x-ndjson",
            },
            body: formData,
            signal: controller.signal,
        });
        if (!response.ok) {
            const responseText = await response.text();
            let responseData = null;
            try {
                responseData = JSON.parse(responseText);
            } catch {
                responseData = null;
            }
            videoError.value =
                responseData?.errors?.video ??
                responseData?.message ??
                `Hindi naproseso ang video (HTTP ${response.status}).`;
            throw new Error(videoError.value);
        }
        if (!response.body) {
            throw new Error(
                "Hindi suportado ng browser ang live video-analysis stream.",
            );
        }

        const reader = response.body.getReader();
        const decoder = new TextDecoder();
        while (true) {
            const { done, value } = await reader.read();
            if (done) {
                break;
            }

            responseBuffer += decoder.decode(value, { stream: true });
            const lines = responseBuffer.split(/\r?\n/);
            responseBuffer = lines.pop() ?? "";
            lines.forEach(handleStreamEvent);
        }

        responseBuffer += decoder.decode();
        if (responseBuffer.trim()) {
            handleStreamEvent(responseBuffer);
        }
        if (streamError) {
            videoError.value =
                streamError.errors?.video ??
                streamError.message ??
                "Hindi naproseso ang video.";
            throw new Error(videoError.value);
        }
        if (completedResult) {
            uploadedResult.value = completedResult;
        }
    } catch (error) {
        if (analysisCancelRequested) {
            analysisStage.value = "ready";
            analysisStarted.value = false;
            videoAnalysisProgress.value = 0;
            videoError.value = "";
        } else {
            analysisStage.value = "error";
            if (!videoError.value) {
                videoError.value =
                    error.message ?? "Hindi naproseso ang video.";
            }
        }
    } finally {
        if (activeAnalysisController === controller) {
            activeAnalysisController = null;
        }
        isCancellingAnalysis.value = false;
        isAnalyzingVideo.value = false;
        if (previewVideo.value) {
            previewVideo.value.playbackRate = 1.0;
        }
    }
}

function syncVideoTime(event) {
    videoPlaybackTime.value = event.target.currentTime;
    renderOverlayFrame();
}

function formatTime(value) {
    if (!value) {
        return "—";
    }

    return new Intl.DateTimeFormat("en-PH", {
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
        hour12: false,
        timeZone: "Asia/Manila",
    }).format(new Date(value));
}

onMounted(() => {
    clockTimer = window.setInterval(() => {
        currentTime.value = new Date();
    }, 1000);
});

onBeforeUnmount(() => {
    window.clearInterval(clockTimer);
    stopCanvasRenderLoop();
    revokeActiveObjectUrl();
    syncArduinoWarning(false, true);
    activeCalibrationController?.abort();
    if (activeAnalysisController) {
        analysisCancelRequested = true;
        activeAnalysisController.abort();
    }
});
</script>

<template>
    <div
        class="app-shell relative min-h-screen w-full overflow-x-hidden bg-[#0b0f19] text-white"
    >
        <div
            class="pointer-events-none fixed inset-0 z-0 overflow-hidden"
            aria-hidden="true"
        >
            <div
                class="absolute top-[68%] left-1/2 -translate-x-1/2 -translate-y-1/2 flex"
            >
                <div
                    class="h-80 w-[30rem] rounded-full bg-blue-600/20 blur-[130px]"
                ></div>
                <div
                    class="-ml-32 h-80 w-[30rem] rounded-full bg-fuchsia-700/20 blur-[130px]"
                ></div>
            </div>
        </div>

        <aside
            class="sidebar relative z-10 !border-r !border-white/[0.08] !bg-gradient-to-b from-[#172036]/90 to-[#0f1525]/95 backdrop-blur-md"
            aria-label="Main navigation"
        >
            <div class="brand-mark" aria-label="Goa Safe Cross">
                <img
                    :src="'/images/dashboard/cross.svg'"
                    width="24"
                    height="24"
                    alt=""
                />
            </div>
            <span class="brand-caption">GOA</span>

            <nav class="side-nav">
                <button
                    type="button"
                    :class="{ 'is-active': activePage === 'live' }"
                    :aria-current="activePage === 'live' ? 'page' : undefined"
                    @click="openPage('live')"
                >
                    <img
                        :src="'/images/dashboard/live.svg'"
                        width="24"
                        height="24"
                        alt=""
                    />
                    <span>DASH</span>
                </button>
                <button
                    type="button"
                    :class="{ 'is-active': activePage === 'calibration' }"
                    :aria-current="
                        activePage === 'calibration' ? 'page' : undefined
                    "
                    @click="openPage('calibration')"
                >
                    <img
                        :src="'/images/dashboard/cv.svg'"
                        width="24"
                        height="24"
                        alt=""
                    />
                    <span>CV</span>
                </button>
                <button
                    type="button"
                    :class="{ 'is-active': activePage === 'logs' }"
                    :aria-current="activePage === 'logs' ? 'page' : undefined"
                    @click="openPage('logs')"
                >
                    <img
                        :src="'/images/dashboard/log.svg'"
                        width="24"
                        height="24"
                        alt=""
                    />
                    <span>LOG</span>
                </button>
            </nav>

            <div class="sidebar-bottom">
                <span class="region-tag">PH</span>
                <span>v1.0.4</span>
            </div>
        </aside>

        <div class="workspace relative z-10 !bg-transparent">
            <header
                class="topbar mx-4 mt-4 rounded-2xl border border-white/[0.08] !bg-gradient-to-r from-[#182138]/90 via-[#131a2e]/90 to-[#182138]/90 px-6 py-3 backdrop-blur-md shadow-[inset_0_1px_0_0_rgba(255,255,255,0.07),0_10px_28px_-10px_rgba(0,0,0,0.6)]"
            >
                <div>
                    <h1 class="brand-heading">PEDESTRIAN CROSSING SAFETY SYSTEM</h1>
                </div>
                <div class="header-statuses">
                    <span class="status-pill online">● SYSTEM ONLINE</span>
                    <span class="status-pill privacy">◇ NO FACIAL STORAGE</span>
                </div>
            </header>

            <main class="content">
                <div class="page-intro">
                    <div>
                        <h2 class="page-title">{{ pageDetails.title }}</h2>
                        <p class="page-description">
                            {{ pageDetails.description }}
                        </p>
                    </div>
                    <span class="camera-pill"
                        ><span class="dot">●</span>{{ pageDetails.badge }}</span
                    >
                </div>

                <template v-if="activePage === 'live'">
                    <section
                        class="kpi-grid"
                        aria-label="Live crossing statistics"
                    >
                        <article
                            class="kpi-card !rounded-2xl !border !border-white/[0.08] !bg-gradient-to-br from-[#19223a]/95 via-[#131a2e]/95 to-[#0f1525]/95 !shadow-[inset_0_1px_0_0_rgba(255,255,255,0.07),0_10px_28px_-10px_rgba(0,0,0,0.55)] backdrop-blur-md transition-colors hover:!border-white/[0.15]"
                        >
                            <div class="eyebrow">PEDESTRIAN STATUS</div>
                            <div
                                :class="[
                                    'kpi-value',
                                    !selectedVideo
                                        ? 'text-slate-400'
                                        : isPedestrianDetected
                                          ? 'amber'
                                          : 'green',
                                ]"
                            >
                                {{
                                    !selectedVideo
                                        ? "STANDBY"
                                        : isPedestrianDetected
                                          ? "DETECTED"
                                          : "CLEAR"
                                }}
                            </div>
                            <div class="kpi-note">
                                {{
                                    !selectedVideo
                                        ? "Waiting for video feed"
                                        : isPedestrianDetected
                                          ? "Pedestrian inside crosswalk zone!"
                                          : "Monitoring crossing zone in real time"
                                }}
                            </div>
                        </article>
                        <article
                            class="kpi-card !rounded-2xl !border !border-white/[0.08] !bg-gradient-to-br from-[#19223a]/95 via-[#131a2e]/95 to-[#0f1525]/95 !shadow-[inset_0_1px_0_0_rgba(255,255,255,0.07),0_10px_28px_-10px_rgba(0,0,0,0.55)] backdrop-blur-md transition-colors hover:!border-white/[0.15]"
                        >
                            <div class="eyebrow">VEHICLE STATUS</div>
                            <div class="kpi-value">
                                {{
                                    selectedVideo
                                        ? (uploadedResult?.summary
                                              .vehicle_detections ??
                                          analysisVehicleCount)
                                        : "—"
                                }}
                            </div>
                            <div class="kpi-note">
                                {{
                                    selectedVideo
                                        ? "YOLO vehicle detections"
                                        : "Waiting for video feed"
                                }}
                            </div>
                        </article>
                        <article
                            class="kpi-card !rounded-2xl !border !border-white/[0.08] !bg-gradient-to-br from-[#19223a]/95 via-[#131a2e]/95 to-[#0f1525]/95 !shadow-[inset_0_1px_0_0_rgba(255,255,255,0.07),0_10px_28px_-10px_rgba(0,0,0,0.55)] backdrop-blur-md transition-colors hover:!border-white/[0.15]"
                        >
                            <div class="eyebrow">CURRENT SPEED</div>
                            <div class="kpi-value">—</div>
                            <div class="kpi-note">
                                {{
                                    selectedVideo
                                        ? "Vehicle speed is not estimated from this clip"
                                        : "Waiting for video feed"
                                }}
                            </div>
                        </article>
                        <article
                            class="kpi-card !rounded-2xl !border !border-white/[0.08] !bg-gradient-to-br from-[#19223a]/95 via-[#131a2e]/95 to-[#0f1525]/95 !shadow-[inset_0_1px_0_0_rgba(255,255,255,0.07),0_10px_28px_-10px_rgba(0,0,0,0.55)] backdrop-blur-md transition-colors hover:!border-white/[0.15]"
                        >
                            <div class="eyebrow">PEDESTRIAN DETECTIONS</div>
                            <div class="kpi-value">
                                {{
                                    selectedVideo
                                        ? (uploadedResult?.summary
                                              .pedestrian_detections ??
                                          analysisDetectionCount)
                                        : "0"
                                }}
                            </div>
                            <div class="kpi-note">
                                {{
                                    selectedVideo
                                        ? "Qualifying crossing detections"
                                        : "No active video session"
                                }}
                            </div>
                        </article>
                    </section>

                    <section class="dashboard-grid">
                        <article
                            class="panel camera-panel !rounded-3xl !border !border-white/[0.08] !bg-gradient-to-br from-[#19223a]/95 via-[#131a2e]/95 to-[#0f1525]/95 !shadow-[inset_0_1px_0_0_rgba(255,255,255,0.07),0_16px_40px_-14px_rgba(0,0,0,0.6)] backdrop-blur-md"
                        >
                            <div class="panel-heading">
                                <span>{{
                                    selectedVideo
                                        ? "Live video detection feed"
                                        : "Crossing preview"
                                }}</span>
                                <div class="camera-heading-tools">
                                    <span
                                        v-if="selectedVideo"
                                        class="mini-tag"
                                        >{{
                                            selectedVideo.isUpload
                                                ? "UPLOADED VIDEO"
                                                : "PROJECT VIDEO"
                                        }}</span
                                    >
                                    <span
                                        :class="[
                                            'mini-tag',
                                            { live: Boolean(selectedVideo) },
                                        ]"
                                        >{{
                                            selectedVideo
                                                ? "LIVE OVERLAY"
                                                : "CAM 01 · STANDBY"
                                        }}</span
                                    >
                                    <input
                                        ref="uploadedFileInput"
                                        type="file"
                                        accept="video/*"
                                        class="hidden"
                                        @change="chooseUploadedVideo"
                                    />
                                    <select
                                        ref="libraryVideoInput"
                                        class="camera-library-select"
                                        :value="
                                            selectedVideo &&
                                            !selectedVideo.isUpload
                                                ? selectedVideo.name
                                                : ''
                                        "
                                        :disabled="
                                            isAnalyzingVideo ||
                                            isPreparingVideoFile ||
                                            !availableVideos.length
                                        "
                                        aria-label="Choose a video from PCSS_V3/videos"
                                        @change="chooseLibraryVideo"
                                    >
                                        <option value="">
                                            {{
                                                availableVideos.length
                                                    ? "PCSS_V3 VIDEOS"
                                                    : "NO VIDEOS IN videos/"
                                            }}
                                        </option>
                                        <option
                                            v-for="video in availableVideos"
                                            :key="video.name"
                                            :value="video.name"
                                        >
                                            {{ video.name }}
                                        </option>
                                    </select>
                                </div>
                            </div>
                            <div v-if="selectedVideo" class="camera-upload-row">
                                <span class="camera-upload-name">{{
                                    selectedVideo.name
                                }}</span>
                                <div class="camera-upload-actions">
                                    <span
                                        v-if="isPreparingVideoFile"
                                        class="camera-upload-button"
                                        role="status"
                                        aria-live="polite"
                                    >
                                        LOADING VIDEO FILE…
                                    </span>
                                    <span
                                        v-else-if="isAnalyzingVideo"
                                        class="camera-upload-button"
                                        role="status"
                                        aria-live="polite"
                                    >
                                        {{
                                            analysisStage === "loading_model"
                                                ? "WARMING YOLO MODELS…"
                                                : `STREAMING AI ${videoAnalysisProgress}%…`
                                        }}
                                    </span>
                                    <button
                                        v-else
                                        class="camera-upload-button"
                                        type="button"
                                        @click="startNativePlaybackAndDetection"
                                    >
                                        REPLAY WITH YOLO
                                    </button>
                                    <button
                                        class="camera-upload-button secondary"
                                        type="button"
                                        :disabled="
                                            isAnalyzingVideo ||
                                            isPreparingVideoFile
                                        "
                                        @click="openPage('calibration')"
                                    >
                                        CALIBRATE ZONE
                                    </button>
                                    <button
                                        :class="[
                                            'camera-upload-button',
                                            'secondary',
                                            { cancel: isAnalyzingVideo },
                                        ]"
                                        type="button"
                                        :disabled="isCancellingAnalysis"
                                        @click="cancelOrClearVideo"
                                    >
                                        {{
                                            isAnalyzingVideo
                                                ? isCancellingAnalysis
                                                    ? "STOPPING…"
                                                    : "STOP "
                                                : "CLEAR"
                                        }}
                                    </button>
                                </div>
                            </div>
                            <div
                                v-if="isAnalyzingVideo"
                                class="camera-upload-progress"
                                role="progressbar"
                                :aria-valuenow="videoAnalysisProgress"
                                aria-valuemin="0"
                                aria-valuemax="100"
                            >
                                <span
                                    :style="{
                                        width: `${videoAnalysisProgress}%`,
                                    }"
                                ></span>
                            </div>
                            <p
                                v-if="videoError"
                                class="video-error"
                                role="alert"
                            >
                                {{ videoError }}
                            </p>
                            <div
                                class="camera-scene overflow-hidden !rounded-2xl !border !border-white/[0.06] !bg-[#0a0e18]"
                                style="position: relative"
                                :aria-label="
                                    selectedVideo
                                        ? 'Real-time YOLO video feed'
                                        : 'Camera standby'
                                "
                            >
                                <template v-if="selectedVideo">
                                    <video
                                        v-if="sourceVideoUrl"
                                        :key="sourceVideoUrl"
                                        ref="previewVideo"
                                        class="scene-video"
                                        :src="sourceVideoUrl"
                                        preload="auto"
                                        controls
                                        muted
                                        playsinline
                                        @loadedmetadata="
                                            handleVideoMetadataLoaded
                                        "
                                        @loadeddata="handleVideoDataReady"
                                        @canplay="handleVideoDataReady"
                                        @play="handleVideoPlay"
                                        @pause="handleVideoPause"
                                        @seeked="renderOverlayFrame"
                                        @timeupdate="syncVideoTime"
                                    ></video>
                                    <canvas
                                        ref="overlayCanvas"
                                        style="
                                            position: absolute;
                                            inset: 0;
                                            width: 100%;
                                            height: 100%;
                                            pointer-events: none;
                                            z-index: 2;
                                        "
                                    ></canvas>
                                </template>
                                <template v-else>
                                    <div
                                        class="flex min-h-[340px] w-full flex-col items-center justify-center bg-[radial-gradient(circle_at_center,rgba(56,189,248,0.06),transparent_65%)] px-6 py-12 text-center"
                                    >
                                        <!-- Camera Corner Viewfinder Brackets -->
                                        <span
                                            class="pointer-events-none absolute top-4 left-4 h-4 w-4 border-t-2 border-l-2 border-white/20"
                                        ></span>
                                        <span
                                            class="pointer-events-none absolute top-4 right-4 h-4 w-4 border-t-2 border-r-2 border-white/20"
                                        ></span>
                                        <span
                                            class="pointer-events-none absolute bottom-10 left-4 h-4 w-4 border-b-2 border-l-2 border-white/20"
                                        ></span>
                                        <span
                                            class="pointer-events-none absolute bottom-10 right-4 h-4 w-4 border-b-2 border-r-2 border-white/20"
                                        ></span>

                                        <div
                                            class="mb-4 flex h-14 w-14 items-center justify-center rounded-2xl border border-white/10 bg-white/[0.03] text-slate-400 shadow-inner"
                                        >
                                            <svg
                                                xmlns="http://www.w3.org/2000/svg"
                                                width="26"
                                                height="26"
                                                viewBox="0 0 24 24"
                                                fill="none"
                                                stroke="currentColor"
                                                stroke-width="1.75"
                                                stroke-linecap="round"
                                                stroke-linejoin="round"
                                                aria-hidden="true"
                                            >
                                                <path
                                                    d="m16 13 5.223 3.482a.5.5 0 0 0 .777-.416V7.87a.5.5 0 0 0-.752-.432L16 10.5"
                                                />
                                                <rect
                                                    x="2"
                                                    y="6"
                                                    width="14"
                                                    height="12"
                                                    rx="2"
                                                />
                                            </svg>
                                        </div>
                                        <p
                                            class="font-mono text-xs font-semibold tracking-[0.2em] text-slate-300 uppercase"
                                        >
                                            CAM 01 · WAITING FOR VIDEO FEED
                                        </p>
                                    </div>
                                </template>
                                <!-- <span
                                    class="scene-label fps"
                                    style="z-index: 3"
                                >
                                    {{
                                        selectedVideo
                                            ? "NATIVE 60FPS PLAYBACK · LIVE YOLO OVERLAY"
                                            : "CAM 01 · STANDBY / NO SIGNAL"
                                    }}
                                </span> -->
                            </div>
                            <!-- <div class="camera-footer">
                                <span
                                    :class="
                                        selectedVideo
                                            ? isPedestrianDetected
                                                ? 'warning-note'
                                                : 'clear-note'
                                            : 'text-slate-400'
                                    "
                                >
                                    ●
                                    {{
                                        selectedVideo
                                            ? isPedestrianDetected
                                                ? "PEDESTRIAN WARNING · LIVE DETECTION TRIGGERED"
                                                : `Playback ${videoPlaybackTime.toFixed(1)}s · Monitoring crosswalk`
                                            : "Camera ready · Waiting for video input"
                                    }}
                                </span>
                                <span>{{
                                    selectedVideo
                                        ? `${detectionTimeline.length} YOLO frames synced · ByteTrack`
                                        : `${clockLabel} PHT · STANDBY`
                                }}</span>
                            </div> -->
                        </article>

                        <div class="intelligence-column">
                            <article
                                class="panel intelligence-card !rounded-3xl !border !border-white/[0.08] !bg-gradient-to-br from-[#19223a]/95 via-[#131a2e]/95 to-[#0f1525]/95 !shadow-[inset_0_1px_0_0_rgba(255,255,255,0.07),0_16px_40px_-14px_rgba(0,0,0,0.6)] backdrop-blur-md"
                            >
                                <h3 class="intelligence-title">
                                    Roadside LED preview
                                </h3>
                                <p class="intelligence-subtitle">
                                    40–50m upstream · real-time relay preview
                                </p>
                                <div
                                    :class="[
                                        'led-screen',
                                        '!rounded-2xl',
                                        { warning: isPedestrianDetected },
                                    ]"
                                >
                                    <strong>{{
                                        isPedestrianDetected
                                            ? "SLOW DOWN"
                                            : "ROAD CLEAR"
                                    }}</strong>
                                    <span>{{
                                        isPedestrianDetected
                                            ? "● PEDESTRIAN AHEAD ●"
                                            : "NO ACTIVE WARNING"
                                    }}</span>
                                </div>
                                <div class="led-meta">
                                    <div>
                                        <small>LED STATUS</small>
                                        <strong
                                            :class="
                                                isPedestrianDetected
                                                    ? 'amber-text'
                                                    : 'table-muted'
                                            "
                                        >
                                            {{
                                                isPedestrianDetected
                                                    ? "● ON"
                                                    : "○ OFF"
                                            }}
                                        </strong>
                                    </div>
                                    <div>
                                        <small>WARNING RELAY</small>
                                        <strong
                                            :class="
                                                isPedestrianDetected
                                                    ? 'red'
                                                    : ''
                                            "
                                        >
                                            {{
                                                isPedestrianDetected
                                                    ? "ACTIVE"
                                                    : "Standby"
                                            }}
                                        </strong>
                                    </div>
                                    <div>
                                        <small>RESPONSE TIME</small>
                                        <strong>{{
                                            isPedestrianDetected ? "LIVE" : "—"
                                        }}</strong>
                                    </div>
                                </div>
                            </article>

                            <article
                                class="panel intelligence-card !rounded-3xl !border !border-white/[0.08] !bg-gradient-to-br from-[#19223a]/95 via-[#131a2e]/95 to-[#0f1525]/95 !shadow-[inset_0_1px_0_0_rgba(255,255,255,0.07),0_16px_40px_-14px_rgba(0,0,0,0.6)] backdrop-blur-md"
                            >
                                <h3 class="intelligence-title">
                                    Detection overview
                                </h3>
                                <div class="detection-list">
                                    <div class="detection-row">
                                        <span>Crossing zone</span>
                                        <strong
                                            :class="{
                                                amber: isPedestrianDetected,
                                            }"
                                        >
                                            {{
                                                selectedVideo
                                                    ? isPedestrianDetected
                                                        ? "Pedestrian detected!"
                                                        : "Clear"
                                                    : "Standby (no video)"
                                            }}
                                        </strong>
                                    </div>
                                    <div class="detection-row">
                                        <span>Video source</span>
                                        <strong>{{
                                            selectedVideo
                                                ? "Native video + YOLO canvas overlay"
                                                : "Waiting for video"
                                        }}</strong>
                                    </div>
                                    <div class="detection-row">
                                        <span>Processing</span>
                                        <strong
                                            >Local · persistent RAM
                                            model</strong
                                        >
                                    </div>
                                </div>
                            </article>
                        </div>
                    </section>

                    <section class="lower-grid">
                        <article
                            class="panel table-panel !rounded-3xl !border !border-white/[0.08] !bg-gradient-to-br from-[#19223a]/95 via-[#131a2e]/95 to-[#0f1525]/95 !shadow-[inset_0_1px_0_0_rgba(255,255,255,0.07),0_16px_40px_-14px_rgba(0,0,0,0.6)] backdrop-blur-md"
                        >
                            <div class="panel-heading">
                                <span>Vehicle speed monitoring</span>
                                <span class="mini-tag blue-text"
                                    >APPROACH LANE</span
                                >
                            </div>
                            <div class="table-wrap">
                                <table class="data-table">
                                    <thead>
                                        <tr>
                                            <th>VEHICLE / TRACK ID</th>
                                            <th>CONFIDENCE</th>
                                            <th>SPEED</th>
                                            <th>STATUS</th>
                                            <th>LAST SEEN</th>
                                        </tr>
                                    </thead>
                                    <tbody>
                                        <tr
                                            v-for="vehicle in props.vehicles.slice(
                                                0,
                                                3,
                                            )"
                                            :key="vehicle.vehicle_id"
                                        >
                                            <td>
                                                {{ vehicle.vehicle_type }} #{{
                                                    vehicle.vehicle_id.slice(1)
                                                }}
                                            </td>
                                            <td>
                                                {{
                                                    Number(
                                                        vehicle.confidence,
                                                    ).toFixed(1)
                                                }}%
                                            </td>
                                            <td class="blue-text">
                                                {{
                                                    vehicle.estimated_speed_kmh
                                                }}
                                                km/h
                                            </td>
                                            <td class="green-text">
                                                <span class="status-dot"></span
                                                >{{ vehicle.status }}
                                            </td>
                                            <td class="table-muted">
                                                Just now
                                            </td>
                                        </tr>
                                    </tbody>
                                </table>
                            </div>
                            <div class="table-note">
                                Monocular speed estimate · Calibrated road plane
                                · No plate or facial records stored
                            </div>
                        </article>

                        <article
                            class="panel speed-panel !rounded-3xl !border !border-white/[0.08] !bg-gradient-to-br from-[#19223a]/95 via-[#131a2e]/95 to-[#0f1525]/95 !shadow-[inset_0_1px_0_0_rgba(255,255,255,0.07),0_16px_40px_-14px_rgba(0,0,0,0.6)] backdrop-blur-md"
                        >
                            <div class="panel-heading">
                                <span>Speed history</span>
                                <span class="eyebrow">LAST 30 SECONDS</span>
                            </div>
                            <div class="speed-value-row">
                                <span class="speed-value">38</span>
                                <span class="speed-unit">km/h</span>
                                <span class="speed-trend"
                                    >Stable approach speed</span
                                >
                            </div>
                            <div class="chart-frame">
                                <div class="chart-y-axis" aria-hidden="true">
                                    <span>40</span>
                                    <span>20</span>
                                    <span>0</span>
                                </div>
                                <img
                                    class="chart-svg"
                                    :src="'/images/dashboard/speed-history.svg'"
                                    width="472"
                                    height="210"
                                    alt="Vehicle speed history over the last 30 seconds"
                                />
                            </div>
                            <div class="chart-ticks">
                                <span>−30s</span><span>−15s</span
                                ><span>NOW</span>
                            </div>
                            <div class="chart-legend">
                                <span>● Jeepney N0186</span
                                ><span class="eyebrow">ESTIMATED SPEED</span>
                            </div>
                        </article>
                    </section>
                </template>

                <template v-else-if="activePage === 'calibration'">
                    <section class="calibration-grid">
                        <article
                            class="panel content-panel !rounded-3xl !border !border-white/[0.08] !bg-gradient-to-br from-[#19223a]/95 via-[#131a2e]/95 to-[#0f1525]/95 !shadow-[inset_0_1px_0_0_rgba(255,255,255,0.07),0_16px_40px_-14px_rgba(0,0,0,0.6)] backdrop-blur-md"
                        >
                            <div class="panel-heading">
                                <span>Crosswalk warning zone</span>
                                <span class="eyebrow amber-text">{{
                                    selectedVideo?.name ??
                                    "SELECT OR UPLOAD A VIDEO"
                                }}</span>
                            </div>
                            <div
                                class="calibration-scene overflow-hidden !rounded-2xl !border !border-white/[0.06]"
                                style="position: relative; user-select: none"
                                :style="{
                                    aspectRatio: `${calibrationDimensions.width} / ${calibrationDimensions.height}`,
                                }"
                            >
                                <img
                                    v-if="selectedVideo && calibrationFrameUrl"
                                    class="calibration-frame"
                                    draggable="false"
                                    :src="calibrationFrameUrl"
                                    :alt="`Frame at ${calibrationSampleTime.toFixed(1)} seconds from ${selectedVideo.name}`"
                                />
                                <div
                                    v-else-if="selectedVideo"
                                    class="calibration-empty"
                                >
                                    <strong
                                        >Preparing a calibration frame…</strong
                                    >
                                    <span
                                        >Loading a frame from the selected
                                        video.</span
                                    >
                                </div>
                                <div v-else class="calibration-empty">
                                    <strong
                                        >Choose or upload a video first</strong
                                    >
                                    <span
                                        >Select a video from the Live dashboard,
                                        then return here to mark its crosswalk
                                        zone.</span
                                    >
                                    <button
                                        class="primary-action"
                                        type="button"
                                        @click="openPage('live')"
                                    >
                                        OPEN LIVE DASHBOARD
                                    </button>
                                </div>
                                <svg
                                    v-if="selectedVideo && calibrationFrameUrl"
                                    ref="calibrationOverlay"
                                    class="calibration-overlay"
                                    style="
                                        position: absolute;
                                        inset: 0;
                                        width: 100%;
                                        height: 100%;
                                        z-index: 2;
                                        touch-action: none;
                                        user-select: none;
                                    "
                                    :style="{
                                        cursor: calibrationRoi
                                            ? isDraggingWholeZone
                                                ? 'grabbing'
                                                : 'default'
                                            : 'crosshair',
                                    }"
                                    :viewBox="`0 0 ${calibrationDimensions.width} ${calibrationDimensions.height}`"
                                    preserveAspectRatio="none"
                                    role="img"
                                    aria-label="Crosswalk warning zone"
                                    @click="handleCalibrationCanvasClick"
                                    @pointermove="handleCalibrationPointerMove"
                                    @pointerup="endCalibrationDrag"
                                    @pointercancel="endCalibrationDrag"
                                >
                                    <polygon
                                        v-if="calibrationRoi"
                                        :points="calibrationPolygonPoints"
                                        class="calibration-polygon"
                                        fill="rgba(245, 158, 11, 0.24)"
                                        stroke="#f59e0b"
                                        stroke-width="6"
                                        style="
                                            cursor: move;
                                            pointer-events: all;
                                        "
                                        @pointerdown.stop="startPolygonDrag"
                                    ></polygon>
                                    <polyline
                                        v-if="
                                            !calibrationRoi &&
                                            draftCalibrationPoints.length > 1
                                        "
                                        :points="draftPolylinePoints"
                                        fill="none"
                                        stroke="#f59e0b"
                                        stroke-width="6"
                                        stroke-dasharray="14 10"
                                    ></polyline>
                                    <circle
                                        v-for="(
                                            point, index
                                        ) in calibrationRoi ??
                                        draftCalibrationPoints"
                                        :key="index"
                                        :cx="
                                            point[0] *
                                            calibrationDimensions.width
                                        "
                                        :cy="
                                            point[1] *
                                            calibrationDimensions.height
                                        "
                                        :r="
                                            activeCalibrationHandle === index
                                                ? 42
                                                : 34
                                        "
                                        :fill="
                                            activeCalibrationHandle === index
                                                ? '#ef4444'
                                                : '#f59e0b'
                                        "
                                        stroke="#0f172a"
                                        stroke-width="7"
                                        :class="[
                                            'calibration-point',
                                            {
                                                selected:
                                                    selectedRoiHandle ===
                                                    index + 1,
                                            },
                                        ]"
                                        :style="{
                                            cursor: calibrationRoi
                                                ? 'grab'
                                                : 'pointer',
                                            pointerEvents: 'all',
                                        }"
                                        :aria-label="`Crosswalk zone corner ${index + 1}`"
                                        @pointerdown.stop="
                                            startCornerDrag(index, $event)
                                        "
                                    ></circle>
                                </svg>
                                <span
                                    v-if="selectedVideo && calibrationFrameUrl"
                                    class="scene-label calibration-hint"
                                    style="z-index: 3; pointer-events: none"
                                >
                                    {{
                                        calibrationRoi
                                            ? "DRAG ANY CORNER TO RESIZE · DRAG INSIDE BOX TO MOVE"
                                            : `CLICK 4 CORNERS AROUND THE CROSSWALK (${draftCalibrationPoints.length}/4)`
                                    }}
                                </span>
                            </div>
                            <div class="calibration-actions">
                                <button
                                    class="primary-action"
                                    type="button"
                                    :disabled="!selectedVideo"
                                    @click="resetManualCalibration"
                                >
                                    REDRAW 4 CORNERS
                                </button>
                                <button
                                    v-if="
                                        !calibrationRoi &&
                                        draftCalibrationPoints.length > 0
                                    "
                                    class="primary-action secondary-action"
                                    type="button"
                                    @click="undoDraftPoint"
                                >
                                    UNDO POINT
                                </button>
                                <button
                                    class="primary-action secondary-action"
                                    type="button"
                                    :disabled="!selectedVideo"
                                    @click="useManualCalibration"
                                >
                                    STARTER BOX
                                </button>
                                <button
                                    class="primary-action secondary-action"
                                    type="button"
                                    :disabled="!selectedVideo || isCalibrating"
                                    @click="
                                        autoCalibrateVideo(
                                            selectedVideo?.name,
                                            false,
                                            true,
                                        )
                                    "
                                >
                                    {{
                                        isCalibrating
                                            ? "DETECTING…"
                                            : "AUTO-DETECT"
                                    }}
                                </button>
                                <button
                                    class="primary-action confirm-action"
                                    type="button"
                                    :disabled="
                                        !selectedVideo || !calibrationRoi
                                    "
                                    @click="confirmCalibration"
                                >
                                    {{
                                        calibrationConfirmed
                                            ? "ZONE CONFIRMED & RE-RUN"
                                            : "CONFIRM ZONE & SAVE"
                                    }}
                                </button>
                            </div>
                            <div
                                class="calibration-status !rounded-2xl"
                                role="status"
                            >
                                <strong>{{
                                    calibrationStatus === "confirmed"
                                        ? "Zone ready for YOLO analysis"
                                        : calibrationStatus === "suggested"
                                          ? `OpenCV suggestion · heuristic score ${calibrationConfidence}`
                                          : calibrationStatus === "detecting"
                                            ? "Loading video frame…"
                                            : calibrationStatus === "adjusting"
                                              ? "Zone ready · drag corners or inside box to adjust"
                                              : calibrationStatus === "manual"
                                                ? `Click the 4 corners of the crosswalk (${draftCalibrationPoints.length}/4)`
                                                : "Choose a video to begin"
                                }}</strong>
                                <span
                                    >Drag any of the 4 corner circles to reshape
                                    the rectangle, or drag the shaded box to
                                    move it. Click Confirm Zone & Save when
                                    aligned.</span
                                >
                                <p
                                    v-if="calibrationError"
                                    class="video-error"
                                    role="alert"
                                >
                                    {{ calibrationError }}
                                </p>
                            </div>
                        </article>

                        <article
                            class="panel content-panel !rounded-3xl !border !border-white/[0.08] !bg-gradient-to-br from-[#19223a]/95 via-[#131a2e]/95 to-[#0f1525]/95 !shadow-[inset_0_1px_0_0_rgba(255,255,255,0.07),0_16px_40px_-14px_rgba(0,0,0,0.6)] backdrop-blur-md"
                        >
                            <h3 class="intelligence-title">Configuration</h3>
                            <p class="intelligence-subtitle">
                                Site-specific geometry & detection tuning
                            </p>
                            <div class="config-form">
                                <div class="config-field">
                                    <label for="camera-angle"
                                        >CAMERA ANGLE</label
                                    >
                                    <input
                                        id="camera-angle"
                                        v-model="cameraAngle"
                                        type="text"
                                    />
                                </div>
                                <div class="config-field">
                                    <label for="upstream-distance"
                                        >UPSTREAM LED DISTANCE</label
                                    >
                                    <input
                                        id="upstream-distance"
                                        v-model.number="upstreamDistance"
                                        type="number"
                                        min="10"
                                        max="100"
                                    />
                                    <span class="field-help"
                                        >Warning before the crossing, not at the
                                        crossing.</span
                                    >
                                </div>
                                <div class="config-field">
                                    <label for="confidence"
                                        >CONFIDENCE THRESHOLD
                                        <strong class="blue-text">{{
                                            confidenceThreshold.toFixed(2)
                                        }}</strong></label
                                    >
                                    <input
                                        id="confidence"
                                        v-model.number="confidenceThreshold"
                                        type="range"
                                        min="0.5"
                                        max="0.9"
                                        step="0.01"
                                    />
                                    <span class="field-help field-scale"
                                        ><span>0.50</span
                                        ><span>0.90</span></span
                                    >
                                </div>
                                <button
                                    class="primary-action"
                                    type="button"
                                    @click="relayTested = true"
                                >
                                    ↗ TEST 45M LED RELAY
                                </button>
                                <div
                                    :class="[
                                        'relay-preview',
                                        '!rounded-2xl',
                                        { ready: relayTested },
                                    ]"
                                >
                                    <span>LED SIGN PREVIEW</span>
                                    <strong>{{
                                        relayTested ? "RELAY READY" : "STANDBY"
                                    }}</strong>
                                    <span>{{
                                        relayTested
                                            ? `Test signal sent to ${upstreamDistance}m relay.`
                                            : "Click test to energize the warning relay."
                                    }}</span>
                                </div>
                            </div>
                        </article>
                    </section>
                </template>

                <template v-else>
                    <section
                        class="panel log-toolbar !rounded-2xl !border !border-white/[0.08] !bg-gradient-to-br from-[#19223a]/95 via-[#131a2e]/95 to-[#0f1525]/95 !shadow-[inset_0_1px_0_0_rgba(255,255,255,0.07),0_12px_32px_-12px_rgba(0,0,0,0.55)] backdrop-blur-md"
                        aria-label="Log filters"
                    >
                        <input
                            aria-label="Log date"
                            type="date"
                            value="2026-11-15"
                        />
                        <button
                            type="button"
                            :class="[
                                'filter-button',
                                { selected: activePeriod === 'daytime' },
                            ]"
                            @click="
                                activePeriod =
                                    activePeriod === 'daytime'
                                        ? 'all'
                                        : 'daytime'
                            "
                        >
                            ☼ Daytime
                        </button>
                        <button
                            type="button"
                            :class="[
                                'filter-button',
                                { selected: activePeriod === 'evening' },
                            ]"
                            @click="
                                activePeriod =
                                    activePeriod === 'evening'
                                        ? 'all'
                                        : 'evening'
                            "
                        >
                            ◷ Early evening
                        </button>
                        <input
                            v-model="logSearch"
                            class="search-input"
                            type="search"
                            placeholder="⌕  Search vehicle / Jeepney"
                        />
                        <span class="privacy-note"
                            >◇ PRIVACY COMPLIANT · NUMERICAL RECORDS ONLY</span
                        >
                        <button
                            class="toolbar-action"
                            type="button"
                            @click="exportCsv"
                        >
                            ↓ Export CSV
                        </button>
                    </section>

                    <section
                        class="panel log-section !rounded-3xl !border !border-white/[0.08] !bg-gradient-to-br from-[#19223a]/95 via-[#131a2e]/95 to-[#0f1525]/95 !shadow-[inset_0_1px_0_0_rgba(255,255,255,0.07),0_16px_40px_-14px_rgba(0,0,0,0.6)] backdrop-blur-md"
                    >
                        <div class="log-section-head">
                            <h2>PEDESTRIAN_EVENTS</h2>
                            <p>Crossing-zone presence events</p>
                            <span class="log-count"
                                >{{
                                    String(filteredEvents.length).padStart(
                                        2,
                                        "0",
                                    )
                                }}
                                RECORDS</span
                            >
                        </div>
                        <div class="log-table-wrap">
                            <table class="data-table log-table">
                                <thead>
                                    <tr>
                                        <th>event_id</th>
                                        <th>timestamp</th>
                                        <th>pedestrian_count</th>
                                        <th>zone_location</th>
                                    </tr>
                                </thead>
                                <tbody>
                                    <tr
                                        v-for="event in filteredEvents"
                                        :key="event.event_id"
                                    >
                                        <td class="blue-text">
                                            {{ event.event_id }}
                                        </td>
                                        <td>
                                            {{ formatTime(event.occurred_at) }}
                                        </td>
                                        <td>{{ event.pedestrian_count }}</td>
                                        <td>{{ event.zone_location }}</td>
                                    </tr>
                                    <tr v-if="!filteredEvents.length">
                                        <td class="empty-state" colspan="4">
                                            No pedestrian records match these
                                            filters.
                                        </td>
                                    </tr>
                                </tbody>
                            </table>
                        </div>
                    </section>

                    <section
                        class="panel log-section !rounded-3xl !border !border-white/[0.08] !bg-gradient-to-br from-[#19223a]/95 via-[#131a2e]/95 to-[#0f1525]/95 !shadow-[inset_0_1px_0_0_rgba(255,255,255,0.07),0_16px_40px_-14px_rgba(0,0,0,0.6)] backdrop-blur-md"
                    >
                        <div class="log-section-head">
                            <h2>VEHICLE_LOGS</h2>
                            <p>Homography-based speed estimates</p>
                            <span class="log-count"
                                >{{
                                    String(filteredVehicles.length).padStart(
                                        2,
                                        "0",
                                    )
                                }}
                                RECORDS</span
                            >
                        </div>
                        <div class="log-table-wrap">
                            <table class="data-table log-table">
                                <thead>
                                    <tr>
                                        <th>vehicle_id</th>
                                        <th>timestamp</th>
                                        <th>vehicle_type</th>
                                        <th>estimated_speed_kmh</th>
                                    </tr>
                                </thead>
                                <tbody>
                                    <tr
                                        v-for="vehicle in filteredVehicles"
                                        :key="vehicle.id"
                                    >
                                        <td class="blue-text">
                                            {{ vehicle.vehicle_id }}
                                        </td>
                                        <td>
                                            {{
                                                formatTime(vehicle.last_seen_at)
                                            }}
                                        </td>
                                        <td>{{ vehicle.vehicle_type }}</td>
                                        <td>
                                            {{ vehicle.estimated_speed_kmh }}
                                        </td>
                                    </tr>
                                    <tr v-if="!filteredVehicles.length">
                                        <td class="empty-state" colspan="4">
                                            No vehicle records match this
                                            search.
                                        </td>
                                    </tr>
                                </tbody>
                            </table>
                        </div>
                    </section>

                    <section
                        class="panel log-section !rounded-3xl !border !border-white/[0.08] !bg-gradient-to-br from-[#19223a]/95 via-[#131a2e]/95 to-[#0f1525]/95 !shadow-[inset_0_1px_0_0_rgba(255,255,255,0.07),0_16px_40px_-14px_rgba(0,0,0,0.6)] backdrop-blur-md"
                    >
                        <div class="log-section-head">
                            <h2>WARNING_TRIGGERS</h2>
                            <p>Linked warnings & measured relay latency</p>
                            <span class="log-count"
                                >{{
                                    String(filteredWarnings.length).padStart(
                                        2,
                                        "0",
                                    )
                                }}
                                RECORDS</span
                            >
                        </div>
                        <div class="log-table-wrap">
                            <table class="data-table log-table">
                                <thead>
                                    <tr>
                                        <th>trigger_id</th>
                                        <th>event_id</th>
                                        <th>vehicle_id</th>
                                        <th>timestamp</th>
                                        <th>trigger_status</th>
                                        <th>response_time_ms</th>
                                    </tr>
                                </thead>
                                <tbody>
                                    <tr
                                        v-for="warning in filteredWarnings"
                                        :key="warning.trigger_id"
                                    >
                                        <td class="blue-text">
                                            {{ warning.trigger_id }}
                                        </td>
                                        <td>{{ warning.event_id }}</td>
                                        <td>{{ warning.vehicle_id }}</td>
                                        <td>
                                            {{
                                                formatTime(warning.occurred_at)
                                            }}
                                        </td>
                                        <td
                                            :class="
                                                warning.trigger_status ===
                                                'ACTIVE'
                                                    ? 'amber-text'
                                                    : 'green-text'
                                            "
                                        >
                                            {{ warning.trigger_status }}
                                        </td>
                                        <td>{{ warning.response_time_ms }}</td>
                                    </tr>
                                    <tr v-if="!filteredWarnings.length">
                                        <td class="empty-state" colspan="6">
                                            No warning records match this
                                            search.
                                        </td>
                                    </tr>
                                </tbody>
                            </table>
                        </div>
                    </section>
                </template>
            </main>
        </div>
    </div>
</template>