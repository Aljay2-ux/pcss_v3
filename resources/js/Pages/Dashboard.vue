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
    yoloServerUrl: {
        type: String,
        default: "http://127.0.0.1:8765",
    },
    cctvConfigured: {
        type: Boolean,
        default: false,
    },
    defaultConfidence: {
        type: Number,
        default: 0.4,
    },
});

const SKELETON_EDGES = [
    [0, 1],
    [0, 2],
    [1, 3],
    [2, 4],
    [5, 6],
    [5, 7],
    [7, 9],
    [6, 8],
    [8, 10],
    [5, 11],
    [6, 12],
    [11, 12],
    [11, 13],
    [13, 15],
    [12, 14],
    [14, 16],
];

const activePage = ref("live");
const relayTested = ref(false);
const relayTestStatus = ref("");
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
const calibrationSource = ref("video");
const cameraAngle = ref("Sidewalk Pole · 3.5m Elevation");
const upstreamDistance = ref(45);
const confidenceThreshold = ref(
    Math.min(0.9, Math.max(0.25, Number(props.defaultConfidence) || 0.4)),
);
const activePeriod = ref("all");
const selectedLogDate = ref("");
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
const isVideoPlaying = ref(false);
const shouldAutoPlayVideo = ref(false);
const videoAnalysisProgress = ref(0);
const analysisTimeSeconds = ref(0);
const analysisDetectionCount = ref(0);
const analysisVehicleCount = ref(0);
const analysisStarted = ref(false);
const analysisStage = ref("idle");
const videoPlaybackTime = ref(0);

// Live CCTV RTSP state
const isCctvActive = ref(false);
const isStartingCctv = ref(false);
const cctvFrameReady = ref(false);
const cctvStreamUrl = ref("");
const cctvWarningActive = ref(false);
const cctvPedestrianCount = ref(0);
const cctvVehicleCount = ref(0);
const cctvRecentVehicles = ref([]);

// Reactive DB logs (seeded from props + appended live)
const eventRecords = ref([...props.events]);
const vehicleRecords = ref([...props.vehicles]);
const warningRecords = ref([...props.warnings]);

const detectionTimeline = ref([]);
let activeAnalysisController = null;
let activeCalibrationController = null;
let analysisCancelRequested = false;
let activeObjectUrl = null;
let renderAnimationFrameId = null;
let clockTimer = null;
let cctvPollTimer = null;
let zoneDragOrigin = null;
let zoneDragSnapshot = null;
let lastDbLogTimestamp = 0;

function getDefaultCalibrationBox() {
    return [
        [0.25, 0.65],
        [0.75, 0.65],
        [0.82, 0.9],
        [0.18, 0.9],
    ];
}

const hasActiveFeed = computed(() =>
    Boolean(selectedVideo.value || isCctvActive.value),
);

const hasCalibrationTarget = computed(() =>
    Boolean(selectedVideo.value || calibrationSource.value === "cctv"),
);

const calibrationTargetLabel = computed(() =>
    calibrationSource.value === "cctv"
        ? "LIVE CCTV · CAM 01"
        : (selectedVideo.value?.name ?? "SELECT OR UPLOAD A VIDEO"),
);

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

    const targetTime = videoPlaybackTime.value + 0.12;
    let low = 0;
    let high = timeline.length - 1;
    let best = -1;

    while (low <= high) {
        const middle = Math.floor((low + high) / 2);
        if (timeline[middle].time_seconds <= targetTime) {
            best = middle;
            low = middle + 1;
        } else {
            high = middle - 1;
        }
    }

    return best >= 0 ? timeline[best] : null;
});

const isVideoWarningActive = computed(() =>
    Boolean(isVideoPlaying.value && currentFrameState.value?.warning_active),
);

const isPedestrianDetected = computed(() => {
    if (isCctvActive.value) {
        return Boolean(cctvWarningActive.value);
    }
    return Boolean(selectedVideo.value && isVideoWarningActive.value);
});

const displayedVehicles = computed(() => {
    if (isCctvActive.value && cctvRecentVehicles.value.length) {
        return cctvRecentVehicles.value.slice(0, 3).map((v, idx) => ({
            id: v.track_id ?? `cctv-${idx}`,
            vehicle_id: v.track_id
                ? `V${String(v.track_id).replace(/\D/g, "").padStart(4, "0")}`
                : `V000${idx + 1}`,
            vehicle_type:
                (v.class ?? "Vehicle").charAt(0).toUpperCase() +
                (v.class ?? "Vehicle").slice(1),
            confidence: v.confidence ?? 0,
            estimated_speed_kmh: "—",
            status: cctvWarningActive.value ? "Yielding" : "Approaching",
            last_seen_label: "Live",
        }));
    }

    const frameVehicles = (currentFrameState.value?.detections ?? []).filter(
        (d) => d.type === "vehicle",
    );
    if (selectedVideo.value && frameVehicles.length) {
        return frameVehicles.slice(0, 3).map((v, idx) => ({
            id: v.track_id ?? `frame-${idx}`,
            vehicle_id: v.track_id
                ? `V${String(v.track_id).replace(/\D/g, "").padStart(4, "0")}`
                : `V000${idx + 1}`,
            vehicle_type:
                (v.class ?? "Vehicle").charAt(0).toUpperCase() +
                (v.class ?? "Vehicle").slice(1),
            confidence: Number(v.confidence ?? 0) * 100,
            estimated_speed_kmh: "—",
            status: isVideoWarningActive.value ? "Yielding" : "Approaching",
            last_seen_label: `${videoPlaybackTime.value.toFixed(1)}s`,
        }));
    }

    return vehicleRecords.value.slice(0, 3).map((v) => ({
        ...v,
        last_seen_label: formatTime(v.last_seen_at),
    }));
});

let lastSyncedArduinoWarning = null;

function syncArduinoWarning(active, force = false, pulseMs = 0) {
    const state = Boolean(active);
    if (!force && pulseMs <= 0 && lastSyncedArduinoWarning === state) {
        return;
    }
    lastSyncedArduinoWarning = state;

    return fetch(`${props.yoloServerUrl}/warning`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
            active: state,
            force,
            pulse_ms: pulseMs,
        }),
    })
        .then((res) => res.json())
        .catch(() => null);
}

async function logLiveEventToDatabase(warningActive, detections = []) {
    const now = Date.now();
    if (now - lastDbLogTimestamp < 5000) {
        return;
    }
    lastDbLogTimestamp = now;

    const peopleInZone = detections.filter(
        (d) => d.type === "person" && d.in_zone,
    ).length;
    const detectedVehicles = detections
        .filter((d) => d.type === "vehicle")
        .slice(0, 5)
        .map((v) => ({
            track_id: v.track_id ?? "",
            class: v.class ?? "vehicle",
            confidence: Math.round((Number(v.confidence) || 0) * 1000) / 10,
            estimated_speed_kmh: 0,
            status: warningActive ? "Yielding" : "Approaching",
        }));

    try {
        const res = await fetch("/logs/record", {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
                "X-CSRF-TOKEN":
                    document.querySelector('meta[name="csrf-token"]')
                        ?.content ?? "",
                Accept: "application/json",
            },
            body: JSON.stringify({
                pedestrian_count: Math.max(1, peopleInZone),
                zone_location: "R01_01 · Poblacion",
                warning_active: Boolean(warningActive),
                response_time_ms: 42,
                vehicles: detectedVehicles,
            }),
        });
        if (!res.ok) {
            return;
        }
        const saved = await res.json();
        if (saved.event) {
            eventRecords.value = [
                saved.event,
                ...eventRecords.value.slice(0, 49),
            ];
        }
        if (Array.isArray(saved.vehicles) && saved.vehicles.length) {
            vehicleRecords.value = [
                ...saved.vehicles,
                ...vehicleRecords.value,
            ].slice(0, 50);
        }
        if (saved.warning) {
            warningRecords.value = [
                saved.warning,
                ...warningRecords.value.slice(0, 49),
            ];
        }
    } catch {
        // Non-blocking background DB log
    }
}

watch(
    isPedestrianDetected,
    (active) => {
        if (!isCctvActive.value) {
            syncArduinoWarning(active);
        }
        if (active) {
            const dets = isCctvActive.value
                ? cctvRecentVehicles.value.map((v) => ({
                      type: "vehicle",
                      track_id: v.track_id,
                      class: v.class,
                      confidence: (v.confidence ?? 0) / 100,
                  }))
                : (currentFrameState.value?.detections ?? []);
            void logLiveEventToDatabase(true, dets);
        }
    },
    { immediate: true },
);

const pageDetails = computed(() => {
    const pages = {
        live: {
            title: "Live monitoring",
            description:
                "Real-time crosswalk detection, vehicle tracking, and upstream LED relay control.",
            badge: isCctvActive.value
                ? "LIVE CCTV RTSP  /  CAM 01"
                : "REAL-TIME VIDEO FEED  /  CAM 01",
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

function toManilaDateKey(value) {
    if (!value) {
        return "";
    }
    const parts = new Intl.DateTimeFormat("en-CA", {
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        timeZone: "Asia/Manila",
    }).format(new Date(value));
    return parts;
}

const filteredEvents = computed(() =>
    eventRecords.value.filter((event) => {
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
        const matchesDate =
            !selectedLogDate.value ||
            toManilaDateKey(event.occurred_at) === selectedLogDate.value;
        const matchesPeriod =
            activePeriod.value === "all" ||
            (activePeriod.value === "daytime" && hour >= 6 && hour < 18) ||
            (activePeriod.value === "evening" && (hour >= 18 || hour < 6));
        const matchesSearch =
            !query ||
            `${event.event_id} ${event.zone_location} ${event.pedestrian_count}`
                .toLowerCase()
                .includes(query);

        return matchesDate && matchesPeriod && matchesSearch;
    }),
);

const filteredVehicles = computed(() =>
    vehicleRecords.value.filter((vehicle) => {
        const query = logSearch.value.trim().toLowerCase();
        const matchesDate =
            !selectedLogDate.value ||
            toManilaDateKey(vehicle.last_seen_at) === selectedLogDate.value;
        const matchesSearch =
            !query ||
            `${vehicle.vehicle_id} ${vehicle.vehicle_type} ${vehicle.status}`
                .toLowerCase()
                .includes(query);

        return matchesDate && matchesSearch;
    }),
);

const filteredWarnings = computed(() =>
    warningRecords.value.filter((warning) => {
        const query = logSearch.value.trim().toLowerCase();
        const matchesDate =
            !selectedLogDate.value ||
            toManilaDateKey(warning.occurred_at) === selectedLogDate.value;
        const matchesSearch =
            !query ||
            `${warning.trigger_id} ${warning.event_id} ${warning.vehicle_id} ${warning.trigger_status}`
                .toLowerCase()
                .includes(query);

        return matchesDate && matchesSearch;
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

function stopCanvasRenderLoop() {
    if (renderAnimationFrameId !== null) {
        window.cancelAnimationFrame(renderAnimationFrameId);
        renderAnimationFrameId = null;
    }
}

function startCanvasRenderLoop() {
    stopCanvasRenderLoop();
    const tick = () => {
        const video = previewVideo.value;
        if (video) {
            videoPlaybackTime.value = video.currentTime;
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
}

async function startCctvFeed() {
    if (isCctvActive.value) {
        await stopCctvFeed();
        return;
    }

    clearVideo();
    videoError.value = "";
    cctvFrameReady.value = false;
    isStartingCctv.value = true;

    const savedCctv = readSavedCalibration("cctv");
    if (savedCctv) {
        calibrationRoi.value = savedCctv.points;
        calibrationConfirmed.value = true;
    } else if (!calibrationRoi.value) {
        calibrationRoi.value = getDefaultCalibrationBox();
    }
    calibrationSource.value = "cctv";

    try {
        const res = await fetch("/cctv/ensure-server", {
            method: "POST",
            headers: {
                "X-CSRF-TOKEN":
                    document.querySelector('meta[name="csrf-token"]')
                        ?.content ?? "",
                Accept: "application/json",
            },
        });
        const data = await res.json();
        if (!res.ok || !data.ok) {
            throw new Error(
                data.message ?? "Hindi ma-start ang live YOLO server.",
            );
        }

        const roiPoints = calibrationRoi.value ?? getDefaultCalibrationBox();
        const flatRoi = roiPoints
            .flat()
            .map((v) => Number(v).toFixed(4))
            .join(",");
        const base = data.server_url || props.yoloServerUrl;
        cctvStreamUrl.value = `${base}/rtsp/stream?roi=${encodeURIComponent(flatRoi)}&confidence=${confidenceThreshold.value}&t=${Date.now()}`;
        isCctvActive.value = true;

        if (cctvPollTimer) {
            window.clearInterval(cctvPollTimer);
        }
        cctvPollTimer = window.setInterval(async () => {
            try {
                const statusRes = await fetch(`${base}/rtsp/status`);
                if (!statusRes.ok) {
                    return;
                }
                const st = await statusRes.json();
                if (st.connected) {
                    cctvFrameReady.value = true;
                }
                cctvWarningActive.value = Boolean(st.warning_active);
                cctvPedestrianCount.value = Number(
                    st.pedestrian_detections ?? 0,
                );
                cctvVehicleCount.value = Number(st.vehicle_detections ?? 0);
                cctvRecentVehicles.value = Array.isArray(st.recent_vehicles)
                    ? st.recent_vehicles
                    : [];
                if (st.error) {
                    videoError.value = st.error;
                    handleCctvStreamError();
                }
            } catch {
                // Ignore transient polling error
            }
        }, 700);
    } catch (err) {
        videoError.value =
            err.message ?? "Hindi maka-connect sa Live CCTV stream.";
        isCctvActive.value = false;
        cctvFrameReady.value = false;
    } finally {
        isStartingCctv.value = false;
    }
}

function handleCctvStreamError() {
    if (!isCctvActive.value) {
        return;
    }
    cctvFrameReady.value = false;
    isCctvActive.value = false;
    if (cctvPollTimer) {
        window.clearInterval(cctvPollTimer);
        cctvPollTimer = null;
    }
    if (!videoError.value) {
        videoError.value =
            "Hindi maka-connect sa CCTV stream. I-check ang CCTV_RTSP_URL o network.";
    }
}

async function stopCctvFeed() {
    if (cctvPollTimer) {
        window.clearInterval(cctvPollTimer);
        cctvPollTimer = null;
    }
    isCctvActive.value = false;
    cctvFrameReady.value = false;
    cctvStreamUrl.value = "";
    cctvWarningActive.value = false;
    cctvPedestrianCount.value = 0;
    cctvVehicleCount.value = 0;
    cctvRecentVehicles.value = [];

    try {
        await fetch(`${props.yoloServerUrl}/rtsp/stop`, { method: "POST" });
    } catch {
        // Ignore if server offline
    }
}

async function testLedRelay() {
    relayTested.value = true;
    relayTestStatus.value = "Sending 3-second test pulse…";
    const res = await syncArduinoWarning(true, true, 3000);
    if (res && res.ok) {
        relayTestStatus.value = res.esp32_connected
            ? `Test signal sent to ${upstreamDistance.value}m ESP32 relay (3s pulse).`
            : `Test command queued (ESP32 USB serial not currently connected).`;
    } else {
        relayTestStatus.value = `YOLO server offline — start a video or CCTV feed first to connect ESP32.`;
    }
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

    calibrationSource.value = "video";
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

async function loadCctvCalibrationFrame() {
    calibrationError.value = "";
    calibrationStatus.value = "detecting";
    calibrationSource.value = "cctv";
    isCalibrating.value = true;

    const savedCctv = readSavedCalibration("cctv");
    if (savedCctv) {
        calibrationRoi.value = savedCctv.points;
    } else if (!calibrationRoi.value) {
        calibrationRoi.value = getDefaultCalibrationBox();
    }

    try {
        const ensureRes = await fetch("/cctv/ensure-server", {
            method: "POST",
            headers: {
                "X-CSRF-TOKEN":
                    document.querySelector('meta[name="csrf-token"]')
                        ?.content ?? "",
                Accept: "application/json",
            },
        });
        const ensureData = await ensureRes.json();
        if (!ensureRes.ok || !ensureData.ok) {
            throw new Error(
                ensureData.message ?? "Hindi ma-start ang YOLO server.",
            );
        }

        const base = ensureData.server_url || props.yoloServerUrl;
        const snapRes = await fetch(`${base}/rtsp/snapshot`);
        const snapData = await snapRes.json();
        if (!snapRes.ok || !snapData.ok) {
            throw new Error(
                snapData.error ?? "Hindi makakuha ng snapshot sa CCTV camera.",
            );
        }

        calibrationFrameUrl.value = snapData.frame_data_url;
        calibrationDimensions.value = {
            width: snapData.width || 1920,
            height: snapData.height || 1080,
        };
        calibrationSampleTime.value = 0;
        calibrationStatus.value = calibrationConfirmed.value
            ? "confirmed"
            : "adjusting";
    } catch (err) {
        calibrationError.value =
            err.message ?? "Hindi ma-load ang CCTV calibration frame.";
        calibrationStatus.value = "adjusting";
    } finally {
        isCalibrating.value = false;
    }
}

function openPage(page) {
    activePage.value = page;
    if (page === "calibration") {
        if (selectedVideo.value) {
            calibrationSource.value = "video";
            if (!calibrationRoi.value) {
                calibrationRoi.value = getDefaultCalibrationBox();
            }
            if (!calibrationFrameUrl.value) {
                void loadInstantCalibrationFrame();
            }
        } else if (isCctvActive.value || props.cctvConfigured) {
            void loadCctvCalibrationFrame();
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
    isVideoPlaying.value = false;
    shouldAutoPlayVideo.value = false;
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

async function startNativePlaybackAndDetection() {
    await nextTick();
    shouldAutoPlayVideo.value = true;
    videoPlaybackTime.value = 0;

    if (previewVideo.value) {
        previewVideo.value.currentTime = 0;
        renderOverlayFrame();
    }

    void analyzeVideo();
    playPreviewVideoIfReady();
}

function playPreviewVideoIfReady() {
    const video = previewVideo.value;
    if (
        !shouldAutoPlayVideo.value ||
        !video ||
        video.readyState < 2 ||
        video.ended ||
        !video.paused
    ) {
        return;
    }

    video.play().catch((error) => {
        if (error.name !== "AbortError" && previewVideo.value === video) {
            shouldAutoPlayVideo.value = false;
            videoError.value =
                error.message ?? "Hindi ma-start ang video playback.";
        }
    });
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
    playPreviewVideoIfReady();
}

function handleVideoPlay() {
    isVideoPlaying.value = true;
    shouldAutoPlayVideo.value = true;
    startCanvasRenderLoop();
}

function handleVideoPause() {
    isVideoPlaying.value = false;
    if (previewVideo.value && !previewVideo.value.ended) {
        shouldAutoPlayVideo.value = false;
    }
    renderOverlayFrame();
}

function handleVideoEnded() {
    isVideoPlaying.value = false;
    shouldAutoPlayVideo.value = false;
    syncArduinoWarning(false, true);
    renderOverlayFrame();
}

function handleVideoLoadError(event) {
    if (event.currentTarget !== previewVideo.value) {
        return;
    }

    videoError.value =
        "Hindi ma-load ang video stream. Tingnan kung available pa ang napiling video.";
}

function triggerVideoUpload() {
    uploadedFileInput.value?.click();
}

function chooseUploadedVideo(event) {
    const file = event.target.files?.[0] ?? null;
    if (!file) {
        return;
    }

    if (isCctvActive.value) {
        void stopCctvFeed();
    }

    resetVideoSessionState();
    revokeActiveObjectUrl();
    activeObjectUrl = URL.createObjectURL(file);

    calibrationSource.value = "video";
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

function chooseLibraryVideo(event) {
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

    if (isCctvActive.value) {
        void stopCctvFeed();
    }

    resetVideoSessionState();
    revokeActiveObjectUrl();
    uploadedFile.value = null;
    if (uploadedFileInput.value) {
        uploadedFileInput.value.value = "";
    }

    calibrationSource.value = "video";
    selectedVideo.value = { name: video.name, isUpload: false };
    sourceVideoUrl.value = video.url;

    const savedCalibration = readSavedCalibration(video.name);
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
    if (!hasCalibrationTarget.value) {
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

async function confirmCalibration() {
    if (!isValidCalibrationPolygon(calibrationRoi.value)) {
        calibrationError.value =
            "I-click o i-drag ang apat na corner para makabuo ng sarado at hindi nagkakrus na zone.";
        return;
    }

    const storageKey =
        calibrationSource.value === "cctv"
            ? "pcss-crosswalk-roi:cctv"
            : `pcss-crosswalk-roi:${selectedVideo.value.name}`;

    calibrationConfirmed.value = true;
    calibrationStatus.value = "confirmed";
    calibrationError.value = "";
    try {
        window.localStorage.setItem(
            storageKey,
            JSON.stringify({
                points: calibrationRoi.value,
                dimensions: calibrationDimensions.value,
            }),
        );
    } catch {
        // Ignore storage quota errors
    }

    activePage.value = "live";

    if (calibrationSource.value === "cctv") {
        if (isCctvActive.value) {
            await fetch(`${props.yoloServerUrl}/rtsp/roi`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ roi: calibrationRoi.value }),
            }).catch(() => null);
        } else {
            void startCctvFeed();
        }
        return;
    }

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
    formData.append("confidence", String(confidenceThreshold.value));
    formData.append("sync_serial", "0");

    isAnalyzingVideo.value = true;
    videoAnalysisProgress.value = 0;
    analysisTimeSeconds.value = 0;
    analysisDetectionCount.value = 0;
    analysisVehicleCount.value = 0;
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
                detectionTimeline.value.push({
                    time_seconds: event.time_seconds,
                    width: event.width,
                    height: event.height,
                    warning_active: Boolean(event.warning_active),
                    detections: event.detections ?? [],
                });
                renderOverlayFrame();
            } else if (event.type === "complete") {
                analysisStage.value = "complete";
                videoAnalysisProgress.value = 100;
                completedResult = event;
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
    if (cctvPollTimer) {
        window.clearInterval(cctvPollTimer);
    }
    if (isCctvActive.value) {
        void stopCctvFeed();
    }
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
            class="sidebar relative !z-20 overflow-hidden !border-r !border-white/[0.18] !bg-[#0b0f19] !shadow-[inset_-1px_0_0_0_rgba(255,255,255,0.12),10px_0_30px_-8px_rgba(0,0,0,0.75)]"
            aria-label="Main navigation"
        >
            <div
                class="pointer-events-none absolute inset-0 z-0 overflow-hidden"
                aria-hidden="true"
            >
                <div
                    class="absolute top-[50%] left-1/2 flex -translate-x-1/2 -translate-y-1/2 flex-col items-center"
                >
                    <div
                        class="h-56 w-56 rounded-full bg-blue-600/25 blur-[70px]"
                    ></div>
                    <div
                        class="-mt-20 h-56 w-56 rounded-full bg-fuchsia-700/25 blur-[70px]"
                    ></div>
                </div>
            </div>

            <div
                class="brand-mark group relative z-10 !rounded-2xl !border !border-sky-400/30 !bg-gradient-to-br !from-sky-400/20 !via-[#19223a]/95 !to-blue-600/25 !shadow-[inset_0_1px_0_0_rgba(255,255,255,0.22),0_8px_22px_-6px_rgba(56,189,248,0.45)] transition-all duration-300 hover:!border-sky-300/50 hover:!shadow-[inset_0_1px_0_0_rgba(255,255,255,0.3),0_8px_26px_-4px_rgba(56,189,248,0.65)]"
                aria-label="Goa Safe Cross"
            >
                <svg
                    xmlns="http://www.w3.org/2000/svg"
                    width="24"
                    height="24"
                    viewBox="0 0 24 24"
                    fill="none"
                    class="transition-transform duration-300 group-hover:scale-105"
                    aria-hidden="true"
                >
                    <defs>
                        <linearGradient
                            id="goaCrossGrad"
                            x1="4"
                            y1="3"
                            x2="20"
                            y2="21"
                            gradientUnits="userSpaceOnUse"
                        >
                            <stop offset="0%" stop-color="#7dd3fc" />
                            <stop offset="55%" stop-color="#38bdf8" />
                            <stop offset="100%" stop-color="#818cf8" />
                        </linearGradient>
                    </defs>
                    <circle cx="12" cy="3.5" r="1.5" fill="#7dd3fc" />
                    <path
                        d="M5.5 6.5V19.5M18.5 6.5V19.5"
                        stroke="url(#goaCrossGrad)"
                        stroke-width="2.2"
                        stroke-linecap="round"
                    />
                    <path
                        d="M9 8.5H15M9 12H15M9 15.5H15M9 19H15"
                        stroke="#e0f2fe"
                        stroke-width="2"
                        stroke-linecap="round"
                    />
                </svg>
            </div>
            <span
                class="brand-caption relative z-10 !bg-gradient-to-r !from-sky-300 !via-white !to-indigo-300 !bg-clip-text !font-extrabold !tracking-[0.22em] !text-transparent"
                >GOA</span
            >
            <nav class="side-nav relative z-10">
                <button
                    type="button"
                    class="group !rounded-2xl !border !transition-all !duration-200"
                    :class="
                        activePage === 'live'
                            ? 'is-active !border-blue-400/40 !bg-gradient-to-br !from-blue-600/30 !via-[#19223a]/95 !to-fuchsia-600/30 !text-white !shadow-[inset_3px_0_0_0_#60a5fa,inset_0_1px_0_0_rgba(255,255,255,0.16),0_0_20px_-4px_rgba(99,102,241,0.5)]'
                            : '!border-transparent !bg-transparent !text-slate-400 hover:!border-white/[0.14] hover:!bg-gradient-to-br hover:!from-[#19223a]/95 hover:!via-blue-950/45 hover:!to-fuchsia-950/45 hover:!text-white hover:!shadow-[inset_0_1px_0_0_rgba(255,255,255,0.1),0_6px_18px_-6px_rgba(99,102,241,0.35)]'
                    "
                    :aria-current="activePage === 'live' ? 'page' : undefined"
                    @click="openPage('live')"
                >
                    <img
                        :src="'/images/dashboard/live.svg'"
                        width="24"
                        height="24"
                        alt=""
                        class="transition-transform duration-200 group-hover:scale-110"
                    />
                    <span>DASHBOARD</span>
                </button>
                <button
                    type="button"
                    class="group !rounded-2xl !border !transition-all !duration-200"
                    :class="
                        activePage === 'calibration'
                            ? 'is-active !border-blue-400/40 !bg-gradient-to-br !from-blue-600/30 !via-[#19223a]/95 !to-fuchsia-600/30 !text-white !shadow-[inset_3px_0_0_0_#60a5fa,inset_0_1px_0_0_rgba(255,255,255,0.16),0_0_20px_-4px_rgba(99,102,241,0.5)]'
                            : '!border-transparent !bg-transparent !text-slate-400 hover:!border-white/[0.14] hover:!bg-gradient-to-br hover:!from-[#19223a]/95 hover:!via-blue-950/45 hover:!to-fuchsia-950/45 hover:!text-white hover:!shadow-[inset_0_1px_0_0_rgba(255,255,255,0.1),0_6px_18px_-6px_rgba(99,102,241,0.35)]'
                    "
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
                        class="transition-transform duration-200 group-hover:scale-110"
                    />
                    <span>CV</span>
                </button>
                <button
                    type="button"
                    class="group !rounded-2xl !border !transition-all !duration-200"
                    :class="
                        activePage === 'logs'
                            ? 'is-active !border-blue-400/40 !bg-gradient-to-br !from-blue-600/30 !via-[#19223a]/95 !to-fuchsia-600/30 !text-white !shadow-[inset_3px_0_0_0_#60a5fa,inset_0_1px_0_0_rgba(255,255,255,0.16),0_0_20px_-4px_rgba(99,102,241,0.5)]'
                            : '!border-transparent !bg-transparent !text-slate-400 hover:!border-white/[0.14] hover:!bg-gradient-to-br hover:!from-[#19223a]/95 hover:!via-blue-950/45 hover:!to-fuchsia-950/45 hover:!text-white hover:!shadow-[inset_0_1px_0_0_rgba(255,255,255,0.1),0_6px_18px_-6px_rgba(99,102,241,0.35)]'
                    "
                    :aria-current="activePage === 'logs' ? 'page' : undefined"
                    @click="openPage('logs')"
                >
                    <img
                        :src="'/images/dashboard/log.svg'"
                        width="24"
                        height="24"
                        alt=""
                        class="transition-transform duration-200 group-hover:scale-110"
                    />
                    <span>LOG</span>
                </button>
            </nav>

            <div class="sidebar-bottom relative z-10">
                <span class="region-tag">PH</span>
                <span>v1.0.4</span>
            </div>
        </aside>

        <div class="workspace relative z-10 !bg-transparent">
            <header
                class="topbar mx-4 mt-4 flex flex-wrap items-center justify-between gap-4 !rounded-2xl !border !border-white/[0.08] !bg-gradient-to-br !from-[#19223a]/95 !via-[#131a2e]/95 !to-[#0f1525]/95 !px-7 !py-[18px] !shadow-[inset_0_1px_0_0_rgba(255,255,255,0.07),0_10px_28px_-10px_rgba(0,0,0,0.55)] backdrop-blur-md"
            >
                <div>
                    <h1
                        class="brand-heading !text-[15px] !font-semibold !tracking-[0.15em] !text-slate-100 sm:!text-base"
                    >
                        PEDESTRIAN CROSSING SAFETY SYSTEM
                    </h1>
                </div>
                <div class="header-statuses flex flex-wrap items-center gap-2.5">
                    <span
                        class="status-pill online inline-flex items-center gap-2 !rounded-full !border !border-emerald-500/20 !bg-emerald-500/[0.08] !px-3.5 !py-1.5 !text-[11px] !font-semibold !tracking-[0.1em] !text-emerald-300"
                    >
                        <span
                            class="h-1.5 w-1.5 rounded-full bg-emerald-400"
                            aria-hidden="true"
                        ></span>
                        SYSTEM ONLINE
                    </span>
                    <span
                        class="status-pill privacy inline-flex items-center gap-2 !rounded-full !border !border-white/[0.09] !bg-white/[0.04] !px-3.5 !py-1.5 !text-[11px] !font-semibold !tracking-[0.1em] !text-slate-300"
                    >
                        <span class="text-sky-400" aria-hidden="true">◇</span>
                        NO FACIAL STORAGE
                    </span>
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
                        ><span class="dot">● </span>{{ pageDetails.badge }}</span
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
                                    !hasActiveFeed
                                        ? 'text-slate-400'
                                        : isPedestrianDetected
                                          ? 'amber'
                                          : 'green',
                                ]"
                            >
                                {{
                                    !hasActiveFeed
                                        ? "STANDBY"
                                        : isPedestrianDetected
                                          ? "DETECTED"
                                          : "CLEAR"
                                }}
                            </div>
                            <div class="kpi-note">
                                {{
                                    !hasActiveFeed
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
                                    isCctvActive
                                        ? cctvVehicleCount
                                        : selectedVideo
                                          ? (uploadedResult?.summary
                                                .vehicle_detections ??
                                            analysisVehicleCount)
                                          : "—"
                                }}
                            </div>
                            <div class="kpi-note">
                                {{
                                    hasActiveFeed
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
                                    hasActiveFeed
                                        ? "Vehicle speed is not estimated from this feed"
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
                                    isCctvActive
                                        ? cctvPedestrianCount
                                        : selectedVideo
                                          ? (uploadedResult?.summary
                                                .pedestrian_detections ??
                                            analysisDetectionCount)
                                          : "0"
                                }}
                            </div>
                            <div class="kpi-note">
                                {{
                                    hasActiveFeed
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
                                    isCctvActive
                                        ? "Live CCTV detection feed"
                                        : selectedVideo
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
                                            { live: hasActiveFeed },
                                        ]"
                                        >{{
                                            isCctvActive
                                                ? "CCTV · LIVE"
                                                : selectedVideo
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
                                    <button
                                        class="camera-upload-button secondary"
                                        type="button"
                                        :disabled="
                                            isAnalyzingVideo || isStartingCctv
                                        "
                                        @click="triggerVideoUpload"
                                    >
                                        UPLOAD
                                    </button>
                                    <button
                                        v-if="cctvConfigured"
                                        :class="[
                                            'camera-upload-button',
                                            isCctvActive
                                                ? 'secondary cancel'
                                                : 'secondary',
                                        ]"
                                        type="button"
                                        :disabled="
                                            isAnalyzingVideo || isStartingCctv
                                        "
                                        @click="startCctvFeed"
                                    >
                                        {{
                                            isStartingCctv
                                                ? "CONNECTING…"
                                                : isCctvActive
                                                  ? "STOP CCTV"
                                                  : "LIVE CCTV"
                                        }}
                                    </button>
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
                                            isStartingCctv ||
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
                                        v-if="isAnalyzingVideo"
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
                                        :disabled="isAnalyzingVideo"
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
                                                    : "STOP"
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
                                    hasActiveFeed
                                        ? 'Real-time YOLO video feed'
                                        : 'Camera standby'
                                "
                            >
                                <template v-if="isCctvActive && cctvStreamUrl">
                                    <div
                                        v-if="!cctvFrameReady"
                                        class="flex min-h-[340px] w-full flex-col items-center justify-center bg-[#0a0e18] px-6 py-12 text-center"
                                    >
                                        <p
                                            class="font-mono text-xs font-semibold tracking-[0.2em] text-sky-300 uppercase"
                                        >
                                            CONNECTING TO CCTV & WARMING YOLO MODELS…
                                        </p>
                                        <p class="mt-2 text-xs text-slate-400">
                                            First connection takes 10–20s while OpenVINO loads.
                                        </p>
                                    </div>
                                    <img
                                        v-show="cctvFrameReady"
                                        :src="cctvStreamUrl"
                                        alt="Live CCTV YOLO detection feed"
                                        class="scene-video"
                                        @load="cctvFrameReady = true"
                                        @error="handleCctvStreamError"
                                    />
                                </template>
                                <template v-else-if="selectedVideo">
                                    <video
                                        v-if="sourceVideoUrl"
                                        :key="sourceVideoUrl"
                                        ref="previewVideo"
                                        class="scene-video"
                                        :src="sourceVideoUrl"
                                        preload="metadata"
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
                                        @ended="handleVideoEnded"
                                        @error="handleVideoLoadError"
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
                            </div>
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
                                                hasActiveFeed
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
                                            isCctvActive
                                                ? "Live CCTV RTSP + YOLO"
                                                : selectedVideo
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
                                            v-for="vehicle in displayedVehicles"
                                            :key="
                                                vehicle.id ?? vehicle.vehicle_id
                                            "
                                        >
                                            <td>
                                                {{ vehicle.vehicle_type }} #{{
                                                    String(
                                                        vehicle.vehicle_id,
                                                    ).slice(1)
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
                                                    vehicle.estimated_speed_kmh ===
                                                    "—"
                                                        ? "—"
                                                        : `${vehicle.estimated_speed_kmh} km/h`
                                                }}
                                            </td>
                                            <td class="green-text">
                                                <span class="status-dot"></span
                                                >{{ vehicle.status }}
                                            </td>
                                            <td class="table-muted">
                                                {{ vehicle.last_seen_label }}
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
                                <span class="speed-value">{{
                                    vehicleRecords[0]?.estimated_speed_kmh ?? 38
                                }}</span>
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
                                <span
                                    >●
                                    {{
                                        vehicleRecords[0]?.vehicle_type ??
                                        "Jeepney"
                                    }}
                                    {{
                                        vehicleRecords[0]?.vehicle_id ?? "V0186"
                                    }}</span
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
                                    calibrationTargetLabel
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
                                    v-if="
                                        hasCalibrationTarget &&
                                        calibrationFrameUrl
                                    "
                                    class="calibration-frame"
                                    draggable="false"
                                    :src="calibrationFrameUrl"
                                    :alt="`Calibration frame for ${calibrationTargetLabel}`"
                                />
                                <div
                                    v-else-if="hasCalibrationTarget"
                                    class="calibration-empty"
                                >
                                    <strong
                                        >Preparing a calibration frame…</strong
                                    >
                                    <span
                                        >Loading a frame from the camera or
                                        selected video.</span
                                    >
                                </div>
                                <div v-else class="calibration-empty">
                                    <strong
                                        >Choose a video or connect CCTV
                                        first</strong
                                    >
                                    <span
                                        >Select a video or start Live CCTV from
                                        the dashboard, then return here to mark
                                        its crosswalk zone.</span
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
                                    v-if="
                                        hasCalibrationTarget &&
                                        calibrationFrameUrl
                                    "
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
                                    v-if="
                                        hasCalibrationTarget &&
                                        calibrationFrameUrl
                                    "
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
                                    v-if="cctvConfigured"
                                    class="primary-action secondary-action"
                                    type="button"
                                    :disabled="isCalibrating"
                                    @click="loadCctvCalibrationFrame"
                                >
                                    {{
                                        isCalibrating &&
                                        calibrationSource === "cctv"
                                            ? "CAPTURING…"
                                            : "CAPTURE CCTV FRAME"
                                    }}
                                </button>
                                <button
                                    class="primary-action"
                                    type="button"
                                    :disabled="!hasCalibrationTarget"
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
                                    :disabled="!hasCalibrationTarget"
                                    @click="useManualCalibration"
                                >
                                    STARTER BOX
                                </button>
                                <button
                                    class="primary-action secondary-action"
                                    type="button"
                                    :disabled="
                                        !selectedVideo ||
                                        calibrationSource === 'cctv' ||
                                        isCalibrating
                                    "
                                    @click="
                                        autoCalibrateVideo(
                                            selectedVideo?.name,
                                            false,
                                            true,
                                        )
                                    "
                                >
                                    {{
                                        isCalibrating &&
                                        calibrationSource === "video"
                                            ? "DETECTING…"
                                            : "AUTO-DETECT"
                                    }}
                                </button>
                                <button
                                    class="primary-action confirm-action"
                                    type="button"
                                    :disabled="
                                        !hasCalibrationTarget ||
                                        !calibrationRoi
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
                                            ? "Loading calibration frame…"
                                            : calibrationStatus === "adjusting"
                                              ? "Zone ready · drag corners or inside box to adjust"
                                              : calibrationStatus === "manual"
                                                ? `Click the 4 corners of the crosswalk (${draftCalibrationPoints.length}/4)`
                                                : "Choose a video or capture a CCTV frame to begin"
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
                                        min="0.25"
                                        max="0.9"
                                        step="0.01"
                                    />
                                    <span class="field-help field-scale"
                                        ><span>0.25</span
                                        ><span>0.90</span></span
                                    >
                                </div>
                                <button
                                    class="primary-action"
                                    type="button"
                                    @click="testLedRelay"
                                >
                                    ↗ TEST {{ upstreamDistance }}M LED RELAY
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
                                        relayTestStatus ||
                                        "Click test to energize the warning relay."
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
                            v-model="selectedLogDate"
                            aria-label="Log date"
                            type="date"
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
                            ◑ Early evening
                        </button>
                        <input
                            v-model="logSearch"
                            class="search-input"
                            type="search"
                            placeholder="⌕ Search vehicle / Jeepney"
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
                                        :key="event.id ?? event.event_id"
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
                                        :key="vehicle.id ?? vehicle.vehicle_id"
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
                                        :key="warning.id ?? warning.trigger_id"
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