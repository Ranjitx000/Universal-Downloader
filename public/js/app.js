/**
 * RP Cut — Modular application orchestrator.
 * Preserves 100% of existing API endpoints, payload keys, YouTube iframe bindings, and XSS-safe DOM rendering.
 */

import {
    createDownloadJob,
    downloadSubtitleBlob,
    fetchHealth,
    fetchJobStatus,
    fetchMediaInfo,
    fetchTimelinePreview,
    fetchTranscript,
    getDownloadUrl,
} from './api.js';
import { CropOverlay } from './components/cropOverlay.js';
import {
    AdvancedSettingsAccordion,
    AspectRatioGrid,
    DownloadActionButton,
    ExportSidebar,
} from './components/exportSidebar.js';
import { Navbar } from './components/navbar.js';
import { TrimTimelineCard } from './components/trimTimelineCard.js';
import { VideoPreviewCard } from './components/videoPreview.js';
import { YouTubePreviewController } from './player.js';
import { TrimTimeline } from './timeline.js';
import {
    detectPlatform,
    el,
    extractYouTubeId,
    formatBytes,
    formatCompactDuration,
    formatShortTime,
    formatTimestamp,
    isSafeHttpUrl,
    parseTimestamp,
    parseYouTubeTimeParam,
} from './utils.js';

const HISTORY_KEY = 'rpCutHistoryV2';
const MAX_HISTORY_ITEMS = 10;
const VIDEO_MODES = new Set(['video', 'mkv', 'webm']);
const AUDIO_MODES = new Set(['mp3', 'm4a', 'wav', 'flac']);

const MODE_LABELS = {
    video: 'MP4',
    mkv: 'MKV',
    webm: 'WEBM',
    gif: 'GIF',
    mp3: 'MP3',
    m4a: 'M4A',
    wav: 'WAV',
    flac: 'FLAC',
};

const RESOLUTION_META = {
    best: { short: 'Best', helper: 'Highest quality available from the source' },
    '2160': { short: '4K', helper: 'Ultra HD quality, slowest processing' },
    '1440': { short: '2K', helper: 'Sharp detail, larger file size' },
    '1080': { short: '1080p HD', helper: 'Best for big screens & YouTube' },
    '720': { short: '720p HD', helper: 'Standard HD, fast processing' },
    '480': { short: '480p SD', helper: 'Smaller file, quick downloads' },
    '360': { short: '360p', helper: 'Lightweight for slow connections' },
};

const ASPECT_SUMMARY_LABELS = {
    original: 'Original (16:9)',
    '9:16': '9:16 Shorts',
    '1:1': '1:1 Square',
    '4:5': '4:5 Portrait',
};

const PLATFORM_CONFIG = {
    youtube: {
        label: 'YouTube',
        icon: 'icons/youtube.png',
        placeholder: 'https://youtube.com/watch?v=...',
    },
    instagram: {
        label: 'Instagram',
        icon: 'icons/instagram.png',
        placeholder: 'https://instagram.com/reel/...',
    },
    facebook: {
        label: 'Facebook',
        icon: 'icons/facebook.png',
        placeholder: 'https://facebook.com/watch/?v=...',
    },
    spotify: {
        label: 'Spotify',
        icon: 'icons/spotify.png',
        placeholder: 'https://open.spotify.com/track/...',
    },
};

const state = {
    activePlatform: 'youtube',
    mediaType: 'video', // 'video' | 'audio' | 'gif'
    mode: 'video',
    lastVideoMode: 'video',
    lastAudioMode: 'mp3',
    quality: '720',
    cutMode: 'accurate',
    gifFps: 12,
    gifWidth: 480,
    aspectRatio: 'original',
    aspectMode: 'crop',
    smartCrop: false,
    burnCaptions: false,
    captionLang: 'en',
    captionAuto: null,
    captionStyle: 'bold',
    exportSpeed: 1,
    fadeInSeconds: 0,
    fadeOutSeconds: 0,
    normalizeAudio: false,
    loopSelection: false,
    ffmpegReady: true,
    maxClipDurationSeconds: 600,
    maxGifDurationSeconds: 30,
    fileTtlSeconds: 900,
    loadedMedia: null,
    chapters: [],
    subtitleTracks: [],
    transcriptCues: [],
    pollTimer: null,
    pollErrorCount: 0,
    pollCleanup: null,
    busyDownloading: false,
    previewRequestSeq: 0,
};

// Shared DOM refs
const errorBanner = document.getElementById('error-banner');
const urlModal = document.getElementById('url-modal');
const urlInput = document.getElementById('url-input');
const modalError = document.getElementById('modal-error');
const detectedIconImg = document.getElementById('detected-icon-img');
const modalTabs = Array.from(document.querySelectorAll('.modal-platforms .tab-btn'));
const pasteBtn = document.getElementById('paste-btn');
const loadBtn = document.getElementById('load-btn');
const closeModalBtn = document.getElementById('close-url-modal-btn');
const cancelModalBtn = document.getElementById('cancel-url-modal-btn');
const emptyPasteBtn = document.getElementById('empty-paste-btn');
const heroUrlForm = document.getElementById('hero-url-form');
const heroUrlInput = document.getElementById('hero-url-input');
const heroPlatformIcon = document.getElementById('hero-platform-icon');
const heroPasteBtn = document.getElementById('hero-paste-btn');
const heroLoadBtn = document.getElementById('hero-load-btn');
const heroUrlError = document.getElementById('hero-url-error');
const playheadReadout = document.getElementById('playhead-readout');
const timelinePreviewStatus = document.getElementById('timeline-preview-status');

const chaptersPanel = document.getElementById('chapters-panel');
const chaptersCount = document.getElementById('chapters-count');
const chaptersList = document.getElementById('chapters-list');

const captionsPanel = document.getElementById('captions-panel');
const transcriptCount = document.getElementById('transcript-count');
const subtitleLangSelect = document.getElementById('subtitle-lang-select');
const loadTranscriptBtn = document.getElementById('load-transcript-btn');
const dlSrtBtn = document.getElementById('dl-srt-btn');
const dlVttBtn = document.getElementById('dl-vtt-btn');
const transcriptSearchWrap = document.getElementById('transcript-search-wrap');
const transcriptSearchInput = document.getElementById('transcript-search-input');
const transcriptList = document.getElementById('transcript-list');
const burnCaptionsCheck = document.getElementById('burn-captions-check');
const burnCaptionsOptions = document.getElementById('burn-captions-options');
const burnLangSelect = document.getElementById('burn-lang-select');
const burnStyleSelect = document.getElementById('burn-style-select');
const burnCaptionsHint = document.getElementById('burn-captions-hint');

const resultCard = document.getElementById('result-card');
const resultModeChip = document.getElementById('result-mode-chip');
const resultTitle = document.getElementById('result-title');
const healthContainer = document.getElementById('health-container');
const healthVideo = document.getElementById('health-video');
const healthAudio = document.getElementById('health-audio');
const healthDuration = document.getElementById('health-duration');
const healthSize = document.getElementById('health-size');
const healthCutMode = document.getElementById('health-cut-mode');
const saveFileLink = document.getElementById('save-file-link');
const expiryNote = document.getElementById('expiry-note');

const historyCard = document.getElementById('history-card');
const historyList = document.getElementById('history-list');
const clearHistoryBtn = document.getElementById('clear-history-btn');

// --- Instantiate Modular Components ---
const navbar = new Navbar({
    siteNav: document.getElementById('site-nav'),
    menuToggle: document.getElementById('menu-toggle'),
    navLinks: Array.from(document.querySelectorAll('.nav-link')),
    statusPill: document.getElementById('server-status'),
    statusDot: document.getElementById('server-dot'),
    statusLabel: document.getElementById('server-label'),
    pasteModalBtn: document.getElementById('open-url-modal-btn'),
    onOpenUrlModal: openUrlModal,
});

const cropOverlay = new CropOverlay({
    root: document.getElementById('crop-overlay'),
    maskLeft: document.getElementById('crop-mask-left'),
    maskRight: document.getElementById('crop-mask-right'),
    guideBox: document.getElementById('crop-guide'),
    labelEl: document.getElementById('crop-label'),
});

const videoPreview = new VideoPreviewCard(
    {
        platformIcon: document.getElementById('player-platform-icon'),
        title: document.getElementById('media-title'),
        meta: document.getElementById('media-meta'),
        changeVideoBtn: document.getElementById('change-video-btn'),
        emptyStage: document.getElementById('empty-stage'),
        ytHost: document.getElementById('yt-player-host'),
        staticPreview: document.getElementById('static-preview'),
        staticThumb: document.getElementById('static-thumb'),
        staticLabel: document.getElementById('static-platform-label'),
        staticNote: document.getElementById('static-note'),
        loadingOverlay: document.getElementById('viewport-loading'),
        playSelectionBtn: document.getElementById('play-selection-btn'),
        playSelectionLabel: document.getElementById('play-selection-label'),
        loopBtn: document.getElementById('loop-btn'),
        muteBtn: document.getElementById('mute-btn'),
        volumeSlider: document.getElementById('volume-slider'),
        speedSelect: document.getElementById('playback-speed-select'),
    },
    cropOverlay,
    {
        onChangeVideo: openUrlModal,
        onPlaySelection: togglePreviewSelection,
        onToggleLoop: () => {
            state.loopSelection = !state.loopSelection;
            player.setLoopSelection(state.loopSelection);
            videoPreview.setLoopActive(state.loopSelection);
        },
        onToggleMute: () => {
            const muted = player.toggleMute();
            videoPreview.setMuted(muted, muted ? 0 : Math.max(10, player.getVolume() || 100));
        },
        onVolumeChange: (val) => {
            player.setVolume(val);
            videoPreview.setMuted(val === 0);
        },
        onSpeedChange: (rate) => {
            player.setPlaybackRate(rate);
        },
    }
);

const trimCard = new TrimTimelineCard(
    {
        card: document.getElementById('trimmer-card'),
        instruction: document.getElementById('trimmer-instruction'),
        startInput: document.getElementById('start-input'),
        endInput: document.getElementById('end-input'),
        setStartBtn: document.getElementById('set-start-btn'),
        setEndBtn: document.getElementById('set-end-btn'),
        previewCutBtn: document.getElementById('preview-cut-btn'),
        resetTrimBtn: document.getElementById('reset-trim-btn'),
        copyLinkBtn: document.getElementById('copy-link-btn'),
        validationMsg: document.getElementById('trim-validation-msg'),
    },
    {
        onInputChange: () => updateTrimSummary({ syncTimeline: true }),
        onSetStart: () => {
            const now = Math.floor(player.getCurrentTime());
            trimCard.refs.startInput.value = formatTimestamp(now);
            updateTrimSummary();
        },
        onSetEnd: () => {
            const now = Math.floor(player.getCurrentTime());
            trimCard.refs.endInput.value = formatTimestamp(now);
            updateTrimSummary();
        },
        onPreviewCut: togglePreviewSelection,
        onResetTrim: () => {
            const total = state.loadedMedia?.duration || 0;
            if (total > 0) {
                trimCard.refs.startInput.value = formatTimestamp(0);
                trimCard.refs.endInput.value = formatTimestamp(total);
                timeline.setRange(0, total);
            } else {
                trimCard.refs.startInput.value = '';
                trimCard.refs.endInput.value = '';
            }
            updateTrimSummary();
        },
        onCopyLink: handleCopyClipLink,
    }
);

const timeline = new TrimTimeline({
    shell: document.getElementById('timeline-shell'),
    ruler: document.getElementById('timeline-ruler'),
    track: document.getElementById('timeline-track'),
    filmstrip: document.getElementById('timeline-filmstrip'),
    waveformFallback: document.getElementById('timeline-waveform-fallback'),
    waveformCanvas: document.getElementById('timeline-waveform-canvas'),
    hoverTip: document.getElementById('timeline-hover-tip'),
    hoverFrame: document.getElementById('timeline-hover-frame'),
    hoverTime: document.getElementById('timeline-hover-time'),
    maskLeft: document.getElementById('mask-left'),
    maskRight: document.getElementById('mask-right'),
    selection: document.getElementById('timeline-selection'),
    durationBadge: document.getElementById('selection-duration-pill'),
    playhead: document.getElementById('timeline-playhead'),
    handleStart: document.getElementById('handle-start'),
    handleEnd: document.getElementById('handle-end'),
    onChange: (startSec, endSec, which) => {
        trimCard.refs.startInput.value = formatTimestamp(startSec);
        trimCard.refs.endInput.value = formatTimestamp(endSec);
        if (which === 'start' && player.ready) player.seekTo(startSec);
        updateTrimSummary({ syncTimeline: false });
    },
    onSeek: (targetSec) => {
        if (player.ready) player.seekTo(targetSec);
        playheadReadout.textContent = formatTimestamp(targetSec);
    },
});

const aspectGrid = new AspectRatioGrid({
    buttons: Array.from(document.querySelectorAll('.ar-card[data-aspect]')),
    framingBlock: document.getElementById('framing-block'),
    framingButtons: Array.from(document.querySelectorAll('.framing-btn[data-aspect-mode]')),
    smartCropRow: document.getElementById('smart-crop-row'),
    smartCropCheck: document.getElementById('smart-crop-check'),
    onSelectRatio: (ratio) => {
        state.aspectRatio = ratio;
        if (ratio === 'original') state.smartCrop = false;
        aspectGrid.setValue(state.aspectRatio, state.aspectMode, state.smartCrop);
        refreshCropAndSummary();
    },
    onSelectMode: (mode) => {
        state.aspectMode = mode;
        if (mode !== 'crop') state.smartCrop = false;
        aspectGrid.setValue(state.aspectRatio, state.aspectMode, state.smartCrop);
        refreshCropAndSummary();
    },
    onToggleSmartCrop: (enabled) => {
        state.smartCrop = Boolean(enabled);
        refreshCropAndSummary();
    },
});

const accordion = new AdvancedSettingsAccordion({
    details: document.getElementById('advanced-accordion'),
    speedSelect: document.getElementById('export-speed-select'),
    fadeInWrap: document.getElementById('fade-in-wrap'),
    fadeOutWrap: document.getElementById('fade-out-wrap'),
    normalizeWrap: document.getElementById('normalize-wrap'),
    fadeInInput: document.getElementById('fade-in-input'),
    fadeOutInput: document.getElementById('fade-out-input'),
    normalizeCheck: document.getElementById('normalize-audio-check'),
    onChange: (patch) => {
        Object.assign(state, patch);
        refreshCropAndSummary();
    },
});

const actionBtn = new DownloadActionButton({
    button: document.getElementById('download-btn'),
    progressFill: document.getElementById('cta-progress-fill'),
    label: document.getElementById('cta-label'),
    icon: document.getElementById('cta-icon'),
    onClick: handleStartDownload,
});

const exportSidebar = new ExportSidebar(
    {
        typeTabs: Array.from(document.querySelectorAll('.type-tab[data-media-type]')),
        videoFormatBlock: document.getElementById('video-format-block'),
        audioFormatBlock: document.getElementById('audio-format-block'),
        resolutionBlock: document.getElementById('resolution-block'),
        resolutionSelect: document.getElementById('resolution-select'),
        resolutionHelper: document.getElementById('resolution-helper'),
        gifOptionsBlock: document.getElementById('gif-options-block'),
        gifFpsSelect: document.getElementById('gif-fps-select'),
        gifWidthSelect: document.getElementById('gif-width-select'),
        aspectSection: document.getElementById('aspect-section'),
        captionsBurnBlock: document.getElementById('captions-burn-block'),
        formatButtons: Array.from(document.querySelectorAll('.fmt-btn[data-mode]')),
        cutModeBlock: document.getElementById('cut-mode-block'),
        cutModeRadios: Array.from(document.querySelectorAll('input[name="cut-mode"]')),
        summaryText: document.getElementById('summary-text'),
    },
    { aspectGrid, accordion, actionBtn },
    {
        onMediaTypeChange: (mediaType) => setMediaType(mediaType),
        onModeChange: (mode) => setOutputMode(mode),
        onQualityChange: (quality) => {
            state.quality = quality;
            exportSidebar.setResolutionHelper(RESOLUTION_META[quality]?.helper || '');
            refreshCropAndSummary();
        },
        onGifChange: (patch) => {
            Object.assign(state, patch);
            refreshCropAndSummary();
        },
        onCutModeChange: (cutMode) => {
            state.cutMode = cutMode;
        },
    }
);

const player = new YouTubePreviewController({
    mountId: 'yt-player',
    onReady: (playerDuration) => {
        videoPreview.setControlsEnabled(true);
        trimCard.setSetCurrentEnabled(true);
        if (playerDuration > 0 && state.loadedMedia && !state.loadedMedia.duration) {
            state.loadedMedia.duration = playerDuration;
            timeline.setDuration(playerDuration);
            trimCard.refs.startInput.value = formatTimestamp(0);
            trimCard.refs.endInput.value = formatTimestamp(Math.min(playerDuration, state.maxClipDurationSeconds));
            updatePlayerMeta(state.loadedMedia);
            updateTrimSummary();
        }
        refreshCropAndSummary();
    },
    onTimeUpdate: (seconds) => {
        playheadReadout.textContent = formatTimestamp(seconds);
        timeline.setPlayhead(seconds);
    },
    onPreviewStateChange: (playing) => {
        videoPreview.setPreviewing(playing);
        trimCard.setPreviewing(playing);
    },
    onError: (msg) => {
        videoPreview.setControlsEnabled(false);
        trimCard.setSetCurrentEnabled(false);
        videoPreview.showStatic(state.loadedMedia?.thumbnail || '', 'YOUTUBE', msg);
        cropOverlay.update({ visible: false, aspectRatio: state.aspectRatio, aspectMode: state.aspectMode });
    },
});

// --- UI Helpers ---
function showError(message) {
    errorBanner.textContent = message;
    errorBanner.classList.remove('hidden');
}

function clearError() {
    errorBanner.textContent = '';
    errorBanner.classList.add('hidden');
}

function updatePlayerMeta(info) {
    const parts = [];
    if (info.uploader) parts.push(info.uploader);
    if (info.is_live) parts.push('LIVE');
    else if (info.duration && info.duration > 0) parts.push(formatShortTime(info.duration));
    else if (info.duration_string) parts.push(info.duration_string);
    videoPreview.setHeader({
        iconSrc: PLATFORM_CONFIG[info.platform]?.icon || 'icons/youtube.png',
        title: info.title || 'Untitled Video',
        metaText: parts.join(' • '),
    });
}

function openUrlModal() {
    modalError.classList.add('hidden');
    modalError.textContent = '';
    urlModal.classList.remove('hidden');
    window.setTimeout(() => urlInput.focus(), 20);
}

function closeUrlModal() {
    urlModal.classList.add('hidden');
}

function setPlatformContext(platform) {
    const safePlatform = PLATFORM_CONFIG[platform] ? platform : 'youtube';
    state.activePlatform = safePlatform;
    const cfg = PLATFORM_CONFIG[safePlatform];

    modalTabs.forEach((btn) => {
        const active = btn.dataset.platform === safePlatform;
        btn.classList.toggle('active', active);
        btn.setAttribute('aria-selected', String(active));
    });
    detectedIconImg.src = cfg.icon;
    if (heroPlatformIcon) heroPlatformIcon.src = cfg.icon;
    urlInput.placeholder = cfg.placeholder;

    const isSpotify = safePlatform === 'spotify';
    trimCard.setVisible(!isSpotify);

    if (isSpotify && state.mediaType !== 'audio') {
        setMediaType('audio');
    } else {
        exportSidebar.updateMediaType(state.mediaType, { isSpotify });
        refreshCropAndSummary();
    }
}

function setMediaType(mediaType) {
    state.mediaType = mediaType;
    const isSpotify = state.activePlatform === 'spotify';

    if (mediaType === 'video') {
        state.mode = state.lastVideoMode;
    } else if (mediaType === 'audio') {
        state.mode = state.lastAudioMode;
    } else {
        state.mode = 'gif';
    }

    exportSidebar.updateMediaType(mediaType, { isSpotify });
    exportSidebar.setFormatButtons(state.mode);
    updateTrimSummary({ syncTimeline: false });
}

function setOutputMode(mode) {
    if (VIDEO_MODES.has(mode)) {
        state.mediaType = 'video';
        state.lastVideoMode = mode;
    } else if (AUDIO_MODES.has(mode)) {
        state.mediaType = 'audio';
        state.lastAudioMode = mode;
    } else if (mode === 'gif') {
        state.mediaType = 'gif';
    }
    state.mode = mode;
    exportSidebar.updateMediaType(state.mediaType, { isSpotify: state.activePlatform === 'spotify' });
    exportSidebar.setFormatButtons(mode);
    updateTrimSummary({ syncTimeline: false });
}

function readTrimValues() {
    trimCard.setValidationError(null, '');

    if (state.activePlatform === 'spotify') {
        return { start: null, end: null, isTrimmed: false, valid: true };
    }

    let start = null;
    let end = null;
    try {
        start = parseTimestamp(trimCard.refs.startInput.value);
    } catch (err) {
        trimCard.setValidationError('start', err.message);
        return { start: null, end: null, isTrimmed: false, valid: false, error: err.message };
    }
    try {
        end = parseTimestamp(trimCard.refs.endInput.value);
    } catch (err) {
        trimCard.setValidationError('end', err.message);
        return { start: null, end: null, isTrimmed: false, valid: false, error: err.message };
    }

    const total = state.loadedMedia?.duration || 0;
    if (start === null && end === null) {
        return { start: null, end: null, isTrimmed: false, valid: true };
    }

    if (total > 0 && (start === null || start <= 0.1) && end !== null && Math.abs(end - total) <= 0.5) {
        return { start: null, end: null, isTrimmed: false, valid: true };
    }

    const effStart = start === null ? 0 : start;
    if (total > 0 && effStart >= total) {
        const msg = 'Start Time must be before the end of the video.';
        trimCard.setValidationError('start', msg);
        return { start, end, isTrimmed: true, valid: false, error: msg };
    }
    if (end !== null) {
        if (end <= effStart) {
            const msg = 'End Time must be later than Start Time.';
            trimCard.setValidationError('end', msg);
            return { start, end, isTrimmed: true, valid: false, error: msg };
        }
        if (total > 0 && end > total + 1) {
            const msg = 'End Time exceeds the video duration.';
            trimCard.setValidationError('end', msg);
            return { start, end, isTrimmed: true, valid: false, error: msg };
        }
        const clipLen = end - effStart;
        const limit = state.mode === 'gif' ? state.maxGifDurationSeconds : state.maxClipDurationSeconds;
        if (clipLen > limit) {
            const msg =
                state.mode === 'gif'
                    ? `GIF clips are limited to ${formatCompactDuration(limit)}. Shorten your range.`
                    : `Clip length (${formatCompactDuration(clipLen)}) exceeds ${formatCompactDuration(limit)} limit.`;
            trimCard.setValidationError('end', msg);
            return { start, end, isTrimmed: true, valid: false, error: msg };
        }
    }

    return { start, end, isTrimmed: true, valid: true };
}

function updateTrimSummary({ syncTimeline = true } = {}) {
    const activeLimit = state.mode === 'gif' ? state.maxGifDurationSeconds : state.maxClipDurationSeconds;
    const limitLabel =
        activeLimit >= 60 ? `${Math.round(activeLimit / 60)} min` : `${activeLimit}s`;
    trimCard.setInstruction(
        state.mode === 'gif'
            ? `Drag handles to trim GIF (Max ${limitLabel})`
            : `Drag handles to trim video (Max ${limitLabel})`
    );

    const trim = readTrimValues();
    if (trim.valid && syncTimeline && state.loadedMedia?.duration > 0) {
        timeline.setRange(trim.start ?? 0, trim.end ?? state.loadedMedia.duration);
    }

    refreshCropAndSummary(trim);
}

function hasActiveExportFilters() {
    return (
        ((VIDEO_MODES.has(state.mode) || state.mode === 'gif') && state.aspectRatio !== 'original') ||
        state.exportSpeed !== 1 ||
        state.smartCrop ||
        (VIDEO_MODES.has(state.mode) && state.burnCaptions) ||
        (state.mode !== 'gif' && (state.fadeInSeconds > 0 || state.fadeOutSeconds > 0 || state.normalizeAudio))
    );
}

function refreshCropAndSummary(trimCache = null) {
    const trim = trimCache || readTrimValues();
    const isVideo = VIDEO_MODES.has(state.mode);
    const isGif = state.mode === 'gif';
    const isYouTubeReady = Boolean(state.loadedMedia?.platform === 'youtube' && state.loadedMedia?.youtube_id);

    videoPreview.updateCropOverlay({
        hasVideo: isYouTubeReady && !state.loadedMedia?.is_live,
        isVideoOrGif: isVideo || isGif,
        aspectRatio: state.aspectRatio,
        aspectMode: state.aspectMode,
    });

    const fmt = MODE_LABELS[state.mode] || state.mode.toUpperCase();
    const parts = [fmt];

    if (isVideo) {
        parts.push(RESOLUTION_META[state.quality]?.short || `${state.quality}p`);
        parts.push(ASPECT_SUMMARY_LABELS[state.aspectRatio] || state.aspectRatio);
    } else if (isGif) {
        parts.push(`${state.gifWidth}px @ ${state.gifFps}fps`);
        if (state.aspectRatio !== 'original') {
            parts.push(ASPECT_SUMMARY_LABELS[state.aspectRatio]);
        }
    } else {
        parts.push(state.mode === 'wav' || state.mode === 'flac' ? 'Lossless' : '192 kbps');
    }

    if (state.exportSpeed !== 1) parts.push(`${state.exportSpeed}x`);
    if (state.smartCrop && (isVideo || isGif) && state.aspectRatio !== 'original' && state.aspectMode === 'crop') {
        parts.push('Face-Track');
    }
    if (isVideo && state.burnCaptions) {
        parts.push(`Captions (${state.captionLang})`);
    }
    if (!isGif && state.normalizeAudio) parts.push('Auto-volume');

    if (!trim.valid) {
        parts.push('Check timestamps');
    } else if (trim.isTrimmed) {
        const effStart = trim.start ?? 0;
        const total = state.loadedMedia?.duration || 0;
        const effEnd = trim.end ?? (total > 0 ? total : null);
        if (effEnd !== null) {
            const secs = Math.max(0, Math.round(effEnd - effStart));
            const durText = secs >= 60 ? formatCompactDuration(secs) : `${secs} seconds`;
            parts.push(`${durText} (${formatTimestamp(effStart)} - ${formatTimestamp(effEnd)})`);
        } else {
            parts.push(`From ${formatTimestamp(effStart)}`);
        }
    } else {
        parts.push(state.activePlatform === 'spotify' ? 'Full track' : 'Full video');
    }

    exportSidebar.setSummary(parts.join(' • '));

    const forceAccurate = isGif || hasActiveExportFilters();
    exportSidebar.setCutModeVisible(!forceAccurate && trim.isTrimmed && state.activePlatform !== 'spotify');

    if (!state.busyDownloading) {
        const verb = trim.isTrimmed || isGif ? 'Cut & Download' : 'Download';
        actionBtn.setIdle(`${verb} ${fmt}`);
    }
}

function togglePreviewSelection() {
    if (player.isPreviewing) {
        player.stopPreview();
        return;
    }
    const trim = readTrimValues();
    if (!trim.valid) {
        showError(trim.error);
        return;
    }
    clearError();
    const startSec = trim.start ?? 0;
    const endSec = trim.end ?? (state.loadedMedia?.duration || player.getDuration() || null);
    player.previewRange(startSec, endSec);
}

// --- Chapters & Captions ---
function renderChapters(chapters) {
    state.chapters = Array.isArray(chapters) ? chapters : [];
    chaptersList.replaceChildren();
    if (!state.chapters.length) {
        chaptersPanel.classList.add('hidden');
        return;
    }
    chaptersCount.textContent = String(state.chapters.length);
    chaptersPanel.classList.remove('hidden');

    state.chapters.forEach((ch) => {
        const pill = el('button', 'chapter-pill');
        pill.type = 'button';
        pill.appendChild(el('span', 'chapter-time', formatTimestamp(ch.start_time)));
        pill.appendChild(el('span', 'chapter-label', ch.title));
        pill.addEventListener('click', () => {
            trimCard.refs.startInput.value = formatTimestamp(ch.start_time);
            trimCard.refs.endInput.value = formatTimestamp(ch.end_time);
            updateTrimSummary();
            if (player.ready) player.seekTo(ch.start_time);
        });
        chaptersList.appendChild(pill);
    });
}

function populateSubtitleTracks(tracks) {
    state.subtitleTracks = Array.isArray(tracks) ? tracks : [];
    state.transcriptCues = [];
    transcriptSearchWrap.classList.add('hidden');
    transcriptSearchInput.value = '';
    transcriptList.replaceChildren();
    transcriptCount.classList.add('hidden');
    subtitleLangSelect.replaceChildren();

    if (!state.subtitleTracks.length || state.activePlatform === 'spotify') {
        captionsPanel.classList.add('hidden');
        return;
    }

    state.subtitleTracks.forEach((track) => {
        const opt = document.createElement('option');
        opt.value = `${track.lang}|${track.auto ? '1' : '0'}`;
        opt.textContent = track.auto ? `${track.name} (${track.lang} • auto)` : `${track.name} (${track.lang})`;
        subtitleLangSelect.appendChild(opt);
    });
    captionsPanel.classList.remove('hidden');

    // Sync burn-in caption language dropdown with available tracks
    burnLangSelect.replaceChildren();
    state.subtitleTracks.forEach((track) => {
        const opt = document.createElement('option');
        opt.value = `${track.lang}|${track.auto ? '1' : '0'}`;
        opt.textContent = track.auto ? `${track.name} (auto)` : track.name;
        burnLangSelect.appendChild(opt);
    });
    const firstTrack = state.subtitleTracks[0];
    state.captionLang = firstTrack.lang;
    state.captionAuto = Boolean(firstTrack.auto);
    burnCaptionsHint.classList.add('hidden');
}

function selectedSubtitleChoice() {
    const [lang, autoFlag] = (subtitleLangSelect.value || '').split('|');
    return { lang: lang || 'en', auto: autoFlag === '1' };
}

function renderTranscript() {
    const query = transcriptSearchInput.value.trim().toLowerCase();
    const filtered = query
        ? state.transcriptCues.filter((cue) => cue.text.toLowerCase().includes(query))
        : state.transcriptCues;

    transcriptList.replaceChildren();
    transcriptCount.textContent = `${filtered.length} line${filtered.length === 1 ? '' : 's'}`;
    transcriptCount.classList.remove('hidden');

    if (!filtered.length) {
        transcriptList.appendChild(el('li', 'transcript-empty', query ? 'No matching captions found.' : 'No captions available.'));
        return;
    }

    const duration = state.loadedMedia?.duration || 0;
    filtered.slice(0, 300).forEach((cue) => {
        const li = el('li', 'transcript-row');
        const jumpBtn = el('button', 'cue-jump', formatTimestamp(cue.start));
        jumpBtn.type = 'button';
        const textSpan = el('span', 'cue-text', cue.text);
        const clipBtn = el('button', 'cue-clip-btn', 'Clip 15s');
        clipBtn.type = 'button';

        const jump = () => {
            trimCard.refs.startInput.value = formatTimestamp(cue.start);
            if (player.ready) player.seekTo(cue.start);
            updateTrimSummary();
        };
        jumpBtn.addEventListener('click', jump);
        textSpan.addEventListener('click', jump);
        clipBtn.addEventListener('click', () => {
            const endTarget = duration > 0 ? Math.min(duration, cue.start + 15) : cue.start + 15;
            trimCard.refs.startInput.value = formatTimestamp(cue.start);
            trimCard.refs.endInput.value = formatTimestamp(endTarget);
            if (player.ready) player.seekTo(cue.start);
            updateTrimSummary();
        });

        li.appendChild(jumpBtn);
        li.appendChild(textSpan);
        li.appendChild(clipBtn);
        transcriptList.appendChild(li);
    });
}

async function handleLoadTranscript() {
    if (!state.loadedMedia?.url) return;
    clearError();
    const { lang, auto } = selectedSubtitleChoice();
    loadTranscriptBtn.disabled = true;
    loadTranscriptBtn.textContent = 'Loading...';
    try {
        const data = await fetchTranscript({ url: state.loadedMedia.url, lang, auto });
        state.transcriptCues = Array.isArray(data.cues) ? data.cues : [];
        transcriptSearchWrap.classList.remove('hidden');
        renderTranscript();
    } catch (err) {
        showError(err.message || 'Could not load transcript.');
    } finally {
        loadTranscriptBtn.disabled = false;
        loadTranscriptBtn.textContent = 'Load Transcript';
    }
}

async function handleDownloadSubtitle(format) {
    if (!state.loadedMedia?.url) return;
    clearError();
    const { lang, auto } = selectedSubtitleChoice();
    const btn = format === 'srt' ? dlSrtBtn : dlVttBtn;
    btn.disabled = true;
    try {
        const { blob, filename } = await downloadSubtitleBlob({
            url: state.loadedMedia.url,
            lang,
            format,
            auto,
        });
        const objectUrl = URL.createObjectURL(blob);
        const anchor = document.createElement('a');
        anchor.href = objectUrl;
        anchor.download = filename;
        document.body.appendChild(anchor);
        anchor.click();
        anchor.remove();
        window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1500);
    } catch (err) {
        showError(err.message || `Could not download .${format.toUpperCase()} subtitles.`);
    } finally {
        btn.disabled = false;
    }
}

async function handleCopyClipLink() {
    const rawUrl = state.loadedMedia?.url || urlInput.value.trim();
    if (!detectPlatform(rawUrl)) {
        showError('Load a supported video URL before copying a shareable link.');
        return;
    }
    const trim = readTrimValues();
    const shareUrl = new URL(window.location.href);
    shareUrl.search = '';
    shareUrl.searchParams.set('url', rawUrl);
    if (trim.valid && trim.isTrimmed) {
        if (trim.start !== null) shareUrl.searchParams.set('start', String(Math.round(trim.start * 10) / 10));
        if (trim.end !== null) shareUrl.searchParams.set('end', String(Math.round(trim.end * 10) / 10));
    }
    shareUrl.searchParams.set('mode', state.mode);
    shareUrl.searchParams.set('quality', state.quality);
    if (state.aspectRatio !== 'original') {
        shareUrl.searchParams.set('aspect', state.aspectRatio);
        shareUrl.searchParams.set('aspectMode', state.aspectMode);
    }
    if (state.exportSpeed !== 1) shareUrl.searchParams.set('speed', String(state.exportSpeed));
    if (state.fadeInSeconds > 0) shareUrl.searchParams.set('fadeIn', String(state.fadeInSeconds));
    if (state.fadeOutSeconds > 0) shareUrl.searchParams.set('fadeOut', String(state.fadeOutSeconds));
    if (state.normalizeAudio) shareUrl.searchParams.set('norm', '1');

    try {
        await navigator.clipboard.writeText(shareUrl.toString());
        trimCard.setCopyFeedback('Copied!');
        window.setTimeout(() => trimCard.setCopyFeedback('Copy Link'), 1600);
    } catch {
        showError(`Copy this preset link manually: ${shareUrl.toString()}`);
    }
}

// --- API / Media Lifecycle ---
async function loadServerHealth() {
    try {
        const health = await fetchHealth();
        if (health.limits?.max_clip_duration_seconds) {
            state.maxClipDurationSeconds = health.limits.max_clip_duration_seconds;
        }
        if (health.limits?.max_gif_duration_seconds) {
            state.maxGifDurationSeconds = health.limits.max_gif_duration_seconds;
        }
        if (health.limits?.file_ttl_seconds) {
            state.fileTtlSeconds = health.limits.file_ttl_seconds;
        }
        if (health.ffmpeg && health.ffprobe) {
            state.ffmpegReady = true;
            navbar.setIdleStatus('ok', '');
        } else {
            state.ffmpegReady = false;
            navbar.setIdleStatus('warn', 'FFmpeg Missing');
            showError('FFmpeg/FFprobe is missing on the server. Run `python install_ffmpeg.py` to enable downloads.');
        }
    } catch {
        navbar.setIdleStatus('err', 'Server Offline');
    }
}

async function handleLoadMedia(presetOverride = null) {
    const preset =
        presetOverride && typeof presetOverride === 'object' && !(presetOverride instanceof Event)
            ? presetOverride
            : null;
    const rawUrl = urlInput.value.trim();
    const detected = detectPlatform(rawUrl);

    if (!detected) {
        modalError.textContent = 'Please paste a valid YouTube, Instagram, Facebook, or Spotify URL.';
        modalError.classList.remove('hidden');
        return;
    }

    modalError.classList.add('hidden');
    if (heroUrlError) heroUrlError.classList.add('hidden');
    clearError();
    closeUrlModal();
    setPlatformContext(detected);

    loadBtn.disabled = true;
    if (heroLoadBtn) heroLoadBtn.disabled = true;
    if (heroUrlInput && heroUrlInput.value.trim() !== rawUrl) heroUrlInput.value = rawUrl;
    videoPreview.setLoading(true);
    resultCard.classList.add('hidden');
    player.stopPreview();

    try {
        const info = await fetchMediaInfo(rawUrl);
        state.loadedMedia = { ...info, url: rawUrl };
        updatePlayerMeta(info);

        const urlTime = info.platform === 'youtube' ? parseYouTubeTimeParam(rawUrl) : { start: null, end: null };
        const initStart = preset?.start ?? urlTime.start;
        const initEnd = preset?.end ?? urlTime.end;

        if (info.duration && info.duration > 0 && !info.is_live) {
            timeline.setDuration(info.duration);
            const sVal = initStart !== null && initStart < info.duration ? initStart : 0;
            const eVal =
                initEnd !== null && initEnd > sVal && initEnd <= info.duration + 1
                    ? Math.min(initEnd, info.duration)
                    : info.duration;
            trimCard.refs.startInput.value = formatTimestamp(sVal);
            trimCard.refs.endInput.value = formatTimestamp(eVal);
        } else {
            timeline.setDuration(0);
            trimCard.refs.startInput.value = initStart !== null ? formatTimestamp(initStart) : '';
            trimCard.refs.endInput.value = initEnd !== null ? formatTimestamp(initEnd) : '';
        }

        renderChapters(info.chapters);
        populateSubtitleTracks(info.subtitle_tracks);

        const ytId = info.youtube_id || extractYouTubeId(rawUrl);
        if (info.platform === 'youtube' && ytId && !info.is_live) {
            videoPreview.showYouTube();
            await player.loadVideo(ytId);
        } else {
            player.destroy();
            videoPreview.setControlsEnabled(false);
            trimCard.setSetCurrentEnabled(false);
            const note =
                info.platform === 'spotify'
                    ? 'Spotify track matched — ready to export audio.'
                    : info.is_live
                        ? 'Live streams cannot be trimmed or downloaded.'
                        : 'Preview image loaded. Ready to download.';
            videoPreview.showStatic(info.thumbnail || '', info.platform.toUpperCase(), note);
        }

        updateTrimSummary();
        if (info.platform !== 'spotify' && !info.is_live && info.duration > 0) {
            loadTimelineAssetsAsync(rawUrl);
        } else {
            timelinePreviewStatus.classList.add('hidden');
        }
    } catch (err) {
        showError(err.message || 'Could not load video details.');
    } finally {
        videoPreview.setLoading(false);
        loadBtn.disabled = false;
        if (heroLoadBtn) heroLoadBtn.disabled = false;
    }
}

async function loadTimelineAssetsAsync(rawUrl) {
    state.previewRequestSeq += 1;
    const seq = state.previewRequestSeq;
    timelinePreviewStatus.textContent = 'Building waveform & thumbnails...';
    timelinePreviewStatus.classList.remove('hidden');

    try {
        const preview = await fetchTimelinePreview(rawUrl);
        if (seq !== state.previewRequestSeq) return;
        const hasWave = Array.isArray(preview.waveform) && preview.waveform.length > 0;
        const hasFilm = Boolean(preview.filmstrip_url && preview.frame_count > 0);
        if (hasWave || hasFilm) {
            timeline.setPreviewAssets({
                waveform: preview.waveform,
                filmstripUrl: preview.filmstrip_url,
                frameCount: preview.frame_count,
                frameWidth: preview.frame_width,
                frameHeight: preview.frame_height,
            });
        }
    } catch {
        // Non-fatal: decorative fallback stays visible cleanly.
    } finally {
        if (seq === state.previewRequestSeq) {
            timelinePreviewStatus.classList.add('hidden');
        }
    }
}

function stopPolling() {
    if (typeof state.pollCleanup === 'function') {
        state.pollCleanup();
        state.pollCleanup = null;
    }
    if (state.pollTimer !== null) {
        window.clearTimeout(state.pollTimer);
        state.pollTimer = null;
    }
}

function renderResult(job, jobId) {
    const modeLabel = MODE_LABELS[job.mode || 'video'] || String(job.mode || 'MP4').toUpperCase();
    resultModeChip.textContent = job.is_trimmed ? `${modeLabel} CLIP` : modeLabel;
    resultTitle.textContent = job.title || 'Downloaded Media';

    const health = job.health || {};
    healthContainer.textContent = String(health.container || modeLabel).toUpperCase();
    healthVideo.textContent = health.video_codec && health.video_codec !== 'none' ? String(health.video_codec).toUpperCase() : '—';
    healthAudio.textContent = health.audio_codec && health.audio_codec !== 'none' ? String(health.audio_codec).toUpperCase() : '—';
    healthDuration.textContent = health.duration ? formatTimestamp(health.duration) : '—';
    healthSize.textContent = health.size_bytes ? formatBytes(health.size_bytes) : '—';
    const tags = [];
    if (job.cut_mode_used) {
        tags.push(
            job.cut_mode_used === 'accurate_fallback'
                ? 'Exact (FB)'
                : job.cut_mode_used === 'fast'
                    ? 'Fast'
                    : 'Exact'
        );
    } else {
        tags.push('Full');
    }
    if (job.smart_crop_used && job.smart_crop_used !== 'center_fallback') tags.push('Face-Track');
    if (job.captions_burned) tags.push('Captions');
    healthCutMode.textContent = tags.join(' + ');

    saveFileLink.href = getDownloadUrl(jobId);
    expiryNote.textContent = `Available for ~${Math.max(1, Math.round(state.fileTtlSeconds / 60))} minutes`;
    resultCard.classList.remove('hidden');
}

function pollJob(jobId) {
    stopPolling();
    state.pollErrorCount = 0;

    const backoffSteps = [1200, 1500, 2000, 3000, 4000];
    let stepIndex = 0;
    let lastSignature = '';
    let cancelled = false;
    let inFlight = false;

    const jitteredDelay = (baseMs) => {
        const factor = 0.8 + Math.random() * 0.4;
        return Math.max(500, Math.round(baseMs * factor));
    };

    const scheduleNext = (delayMs) => {
        if (cancelled) return;
        if (state.pollTimer !== null) {
            window.clearTimeout(state.pollTimer);
        }
        state.pollTimer = window.setTimeout(runTick, delayMs);
    };

    const onVisibilityChange = () => {
        if (!cancelled && !document.hidden && !inFlight) {
            if (state.pollTimer !== null) {
                window.clearTimeout(state.pollTimer);
                state.pollTimer = null;
            }
            runTick();
        }
    };

    document.addEventListener('visibilitychange', onVisibilityChange);
    state.pollCleanup = () => {
        cancelled = true;
        document.removeEventListener('visibilitychange', onVisibilityChange);
    };

    const runTick = async () => {
        if (cancelled || inFlight) return;
        inFlight = true;
        let nextBase = backoffSteps[stepIndex];
        try {
            const job = await fetchJobStatus(jobId);
            if (cancelled) return;
            state.pollErrorCount = 0;
            const pct = Math.max(0, Math.min(100, Number(job.progress) || 0));
            const queuePos = Number(job.queue_position) || 0;
            const isQueuedBehind = job.status === 'pending' && queuePos > 1;
            const labelText = isQueuedBehind
                ? `Waiting in queue (#${queuePos})...`
                : (job.stage_message || 'Processing...');
            actionBtn.setProgress(labelText, pct);
            navbar.setBusyStatus(
                isQueuedBehind
                    ? `Queued #${queuePos}`
                    : (pct > 0 ? `Downloading ${Math.round(pct)}%` : 'Processing...')
            );

            if (job.status === 'completed') {
                stopPolling();
                state.busyDownloading = false;
                navbar.restoreIdleStatus();
                renderResult(job, jobId);
                saveHistoryEntry(job, jobId);
                refreshCropAndSummary();
                return;
            }
            if (job.status === 'error') {
                stopPolling();
                state.busyDownloading = false;
                navbar.restoreIdleStatus();
                refreshCropAndSummary();
                showError(job.error || 'Download failed. Please try again.');
                return;
            }

            const sig = `${job.status}|${Math.round(pct)}|${queuePos}|${labelText}`;
            if (sig !== lastSignature && !isQueuedBehind) {
                stepIndex = 0;
                lastSignature = sig;
            } else {
                stepIndex = Math.min(backoffSteps.length - 1, stepIndex + 1);
                lastSignature = sig;
            }
            nextBase = document.hidden ? 5000 : backoffSteps[stepIndex];
        } catch (err) {
            if (cancelled) return;
            state.pollErrorCount += 1;
            if (state.pollErrorCount >= 5 || err.status === 404) {
                stopPolling();
                state.busyDownloading = false;
                navbar.restoreIdleStatus();
                refreshCropAndSummary();
                showError(err.message || 'Lost connection while checking export status.');
                return;
            }
            actionBtn.setProgress(`Retrying (${state.pollErrorCount}/5)...`, 20);
            stepIndex = Math.min(backoffSteps.length - 1, stepIndex + 1);
            nextBase = document.hidden ? 5000 : backoffSteps[stepIndex];
        } finally {
            inFlight = false;
        }
        scheduleNext(jitteredDelay(nextBase));
    };

    scheduleNext(jitteredDelay(backoffSteps[0]));
}

async function handleStartDownload() {
    clearError();
    const rawUrl = state.loadedMedia?.url || urlInput.value.trim();
    const detected = detectPlatform(rawUrl);

    if (!detected) {
        openUrlModal();
        modalError.textContent = 'Paste a supported video URL first.';
        modalError.classList.remove('hidden');
        return;
    }

    if (!state.ffmpegReady) {
        await loadServerHealth();
        if (!state.ffmpegReady) {
            showError('FFmpeg/FFprobe is missing on the server. Run `python install_ffmpeg.py` and refresh.');
            return;
        }
    }

    const trim = readTrimValues();
    if (!trim.valid) {
        showError(trim.error);
        return;
    }

    const payload = {
        url: rawUrl,
        mode: state.mode,
        quality: state.quality,
        cut_mode: state.cutMode,
        aspect_ratio: state.aspectRatio,
        aspect_mode: state.aspectMode,
        playback_speed: state.exportSpeed,
        fade_in_seconds: state.mode === 'gif' ? 0 : state.fadeInSeconds,
        fade_out_seconds: state.mode === 'gif' ? 0 : state.fadeOutSeconds,
        normalize_audio: state.mode === 'gif' ? false : state.normalizeAudio,
        smart_crop: Boolean(state.smartCrop && state.aspectRatio !== 'original' && state.aspectMode === 'crop'),
        burn_captions: Boolean(state.burnCaptions && VIDEO_MODES.has(state.mode)),
        caption_lang: state.captionLang,
        caption_auto: state.captionAuto,
        caption_style: state.captionStyle,
    };
    if (state.mode === 'gif') {
        payload.gif_fps = state.gifFps;
        payload.gif_width = state.gifWidth;
    }
    if (trim.isTrimmed) {
        if (trim.start !== null) payload.start_time = trim.start;
        if (trim.end !== null) payload.end_time = trim.end;
    }

    resultCard.classList.add('hidden');
    state.busyDownloading = true;
    actionBtn.setProgress('Starting...', 4);
    navbar.setBusyStatus('Processing...');

    try {
        const created = await createDownloadJob(payload);
        pollJob(created.job_id);
    } catch (err) {
        state.busyDownloading = false;
        navbar.restoreIdleStatus();
        refreshCropAndSummary();
        showError(err.message || 'Could not start export job.');
    }
}

// --- History (XSS-safe DOM creation) ---
function loadHistory() {
    try {
        const parsed = JSON.parse(localStorage.getItem(HISTORY_KEY) || '[]');
        return Array.isArray(parsed) ? parsed : [];
    } catch {
        return [];
    }
}

function saveHistoryEntry(job, jobId) {
    const entry = {
        id: jobId,
        title: String(job.title || 'Media'),
        url: isSafeHttpUrl(job.url) ? job.url : '',
        mode: String(job.mode || 'video'),
        is_trimmed: Boolean(job.is_trimmed),
        start_time: job.start_time ?? null,
        end_time: job.end_time ?? null,
        date: new Date().toLocaleDateString(),
    };
    const items = loadHistory().filter((item) => item.id !== jobId);
    items.unshift(entry);
    localStorage.setItem(HISTORY_KEY, JSON.stringify(items.slice(0, MAX_HISTORY_ITEMS)));
    renderHistory();
}

function renderHistory() {
    const items = loadHistory();
    historyList.replaceChildren();
    if (!items.length) {
        historyCard.classList.add('hidden');
        return;
    }
    historyCard.classList.remove('hidden');
    items.forEach((item) => {
        const li = el('li', 'history-item');
        const info = el('div', 'history-info');
        info.appendChild(el('div', 'history-title', String(item.title || 'Media')));
        const modeText = MODE_LABELS[item.mode] || String(item.mode || 'MP4').toUpperCase();
        const range =
            item.is_trimmed && item.end_time !== null
                ? ` • ${formatTimestamp(item.start_time || 0)} - ${formatTimestamp(item.end_time)}`
                : '';
        info.appendChild(el('div', 'history-meta', `${modeText}${range} • ${item.date || ''}`));
        li.appendChild(info);

        if (isSafeHttpUrl(item.url)) {
            const btn = el('button', 'history-reload', 'Open');
            btn.type = 'button';
            btn.addEventListener('click', () => {
                urlInput.value = item.url;
                handleLoadMedia();
            });
            li.appendChild(btn);
        }
        historyList.appendChild(li);
    });
}

// --- Modal, Shortcuts & Startup Preset ---
function bindGlobalEvents() {
    emptyPasteBtn.addEventListener('click', openUrlModal);
    closeModalBtn.addEventListener('click', closeUrlModal);
    cancelModalBtn.addEventListener('click', closeUrlModal);
    urlModal.addEventListener('click', (event) => {
        if (event.target === urlModal) closeUrlModal();
    });

    modalTabs.forEach((btn) => {
        btn.addEventListener('click', () => setPlatformContext(btn.dataset.platform));
    });

    urlInput.addEventListener('input', () => {
        const detected = detectPlatform(urlInput.value);
        if (detected) {
            setPlatformContext(detected);
            modalError.classList.add('hidden');
        }
    });

    urlInput.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') {
            event.preventDefault();
            handleLoadMedia();
        }
    });

    pasteBtn.addEventListener('click', async () => {
        try {
            const text = await navigator.clipboard.readText();
            if (text) {
                urlInput.value = text.trim();
                const detected = detectPlatform(urlInput.value);
                if (detected) setPlatformContext(detected);
            }
        } catch {
            urlInput.focus();
        }
    });

    loadBtn.addEventListener('click', () => handleLoadMedia());

    // Inline first-screen URL bar (syncs directly with modal urlInput)
    if (heroUrlInput && heroUrlForm) {
        heroUrlInput.addEventListener('input', () => {
            const val = heroUrlInput.value.trim();
            urlInput.value = heroUrlInput.value;
            if (heroUrlError) heroUrlError.classList.add('hidden');
            const detected = detectPlatform(val);
            if (detected) setPlatformContext(detected);
        });

        heroUrlForm.addEventListener('submit', (event) => {
            event.preventDefault();
            const raw = heroUrlInput.value.trim();
            const detected = detectPlatform(raw);
            if (!detected) {
                if (heroUrlError) {
                    heroUrlError.textContent = 'Paste a valid YouTube, Instagram, Facebook, or Spotify URL.';
                    heroUrlError.classList.remove('hidden');
                }
                heroUrlInput.focus();
                return;
            }
            urlInput.value = raw;
            if (heroUrlError) heroUrlError.classList.add('hidden');
            handleLoadMedia();
        });
    }

    if (heroPasteBtn && heroUrlInput) {
        heroPasteBtn.addEventListener('click', async () => {
            try {
                const text = await navigator.clipboard.readText();
                if (text && text.trim()) {
                    const clean = text.trim();
                    heroUrlInput.value = clean;
                    urlInput.value = clean;
                    if (heroUrlError) heroUrlError.classList.add('hidden');
                    const detected = detectPlatform(clean);
                    if (detected) {
                        setPlatformContext(detected);
                        handleLoadMedia();
                    }
                } else {
                    heroUrlInput.focus();
                }
            } catch {
                heroUrlInput.focus();
            }
        });
    }

    loadTranscriptBtn.addEventListener('click', handleLoadTranscript);
    transcriptSearchInput.addEventListener('input', renderTranscript);
    dlSrtBtn.addEventListener('click', () => handleDownloadSubtitle('srt'));
    dlVttBtn.addEventListener('click', () => handleDownloadSubtitle('vtt'));

    burnCaptionsCheck.addEventListener('change', () => {
        state.burnCaptions = burnCaptionsCheck.checked;
        burnCaptionsOptions.classList.toggle('hidden', !state.burnCaptions);
        if (state.burnCaptions && state.loadedMedia && !state.subtitleTracks.length) {
            burnCaptionsHint.textContent = 'No captions detected on this video yet.';
            burnCaptionsHint.classList.remove('hidden');
        } else {
            burnCaptionsHint.classList.add('hidden');
        }
        refreshCropAndSummary();
    });

    burnLangSelect.addEventListener('change', () => {
        const [lang, autoFlag] = (burnLangSelect.value || 'en|0').split('|');
        state.captionLang = lang || 'en';
        state.captionAuto = autoFlag === '1';
        refreshCropAndSummary();
    });

    burnStyleSelect.addEventListener('change', () => {
        state.captionStyle = burnStyleSelect.value || 'bold';
        refreshCropAndSummary();
    });

    clearHistoryBtn.addEventListener('click', () => {
        localStorage.removeItem(HISTORY_KEY);
        renderHistory();
    });

    document.addEventListener('keydown', (event) => {
        if (event.key === 'Escape' && !urlModal.classList.contains('hidden')) {
            closeUrlModal();
            return;
        }
        if (!urlModal.classList.contains('hidden')) return;
        if (!player.ready || state.activePlatform === 'spotify') return;
        if (event.ctrlKey || event.metaKey || event.altKey) return;

        const target = event.target;
        const tag = target?.tagName ? target.tagName.toUpperCase() : '';
        if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target?.isContentEditable) return;
        if (target?.classList?.contains('timeline-handle') && (event.key === 'ArrowLeft' || event.key === 'ArrowRight')) {
            return;
        }

        const key = event.key.toLowerCase();
        if (event.code === 'Space') {
            event.preventDefault();
            player.togglePlayPause();
        } else if (key === 'i') {
            event.preventDefault();
            trimCard.refs.setStartBtn.click();
        } else if (key === 'o') {
            event.preventDefault();
            trimCard.refs.setEndBtn.click();
        } else if (key === 'p') {
            event.preventDefault();
            togglePreviewSelection();
        } else if (key === 'l') {
            event.preventDefault();
            videoPreview.refs.loopBtn.click();
        } else if (key === 'm') {
            event.preventDefault();
            videoPreview.refs.muteBtn.click();
        } else if (event.key === 'ArrowLeft') {
            event.preventDefault();
            player.nudge(event.shiftKey ? -5 : -1);
        } else if (event.key === 'ArrowRight') {
            event.preventDefault();
            player.nudge(event.shiftKey ? 5 : 1);
        }
    });
}

function applyPresetFromLocation() {
    const params = new URLSearchParams(window.location.search);
    const presetUrl = params.get('url');
    if (!presetUrl || !detectPlatform(presetUrl)) return;

    urlInput.value = presetUrl;

    const mode = params.get('mode');
    if (mode && Object.prototype.hasOwnProperty.call(MODE_LABELS, mode)) {
        setOutputMode(mode);
    }

    const quality = params.get('quality');
    if (quality && Object.prototype.hasOwnProperty.call(RESOLUTION_META, quality)) {
        state.quality = quality;
        exportSidebar.refs.resolutionSelect.value = quality;
        exportSidebar.setResolutionHelper(RESOLUTION_META[quality].helper);
    }

    const aspect = params.get('aspect');
    if (aspect && ['original', '9:16', '1:1', '4:5'].includes(aspect)) {
        state.aspectRatio = aspect;
    }

    const aspectMode = params.get('aspectMode');
    if (aspectMode && ['crop', 'pad'].includes(aspectMode)) {
        state.aspectMode = aspectMode;
    }
    aspectGrid.setValue(state.aspectRatio, state.aspectMode);

    const speed = Number(params.get('speed'));
    if ([0.5, 0.75, 1, 1.25, 1.5, 2].includes(speed)) state.exportSpeed = speed;

    const fadeIn = Number(params.get('fadeIn'));
    if (Number.isFinite(fadeIn) && fadeIn >= 0 && fadeIn <= 10) state.fadeInSeconds = fadeIn;

    const fadeOut = Number(params.get('fadeOut'));
    if (Number.isFinite(fadeOut) && fadeOut >= 0 && fadeOut <= 10) state.fadeOutSeconds = fadeOut;

    if (params.get('norm') === '1') state.normalizeAudio = true;
    accordion.syncValues(state);

    const startParam = Number(params.get('start'));
    const endParam = Number(params.get('end'));
    handleLoadMedia({
        start: Number.isFinite(startParam) && startParam >= 0 ? startParam : null,
        end: Number.isFinite(endParam) && endParam > 0 ? endParam : null,
    });
}

function initThemeToggle() {
    const btn = document.getElementById('theme-toggle');
    if (!btn) return;
    const themeMeta = document.querySelector('meta[name="theme-color"]');

    const applyTheme = (theme) => {
        const next = theme === 'light' ? 'light' : 'dark';
        document.documentElement.dataset.theme = next;
        const isLight = next === 'light';
        btn.setAttribute('aria-pressed', String(isLight));
        const label = isLight ? 'Switch to dark mode' : 'Switch to light mode';
        btn.setAttribute('aria-label', label);
        btn.setAttribute('title', label);
        if (themeMeta) themeMeta.setAttribute('content', isLight ? '#F9F9F9' : '#0F0F0F');
        try {
            localStorage.setItem('rpCutTheme', next);
        } catch {
            // Ignore storage errors (private browsing)
        }
        window.dispatchEvent(new CustomEvent('rpcut:themechange', { detail: { theme: next } }));
    };

    const initial = document.documentElement.dataset.theme === 'light' ? 'light' : 'dark';
    applyTheme(initial);

    btn.addEventListener('click', () => {
        const current = document.documentElement.dataset.theme === 'light' ? 'light' : 'dark';
        applyTheme(current === 'light' ? 'dark' : 'light');
    });
}

// Initialize
initThemeToggle();
bindGlobalEvents();
setPlatformContext('youtube');
aspectGrid.setValue(state.aspectRatio, state.aspectMode);
exportSidebar.setFormatButtons(state.mode);
exportSidebar.setResolutionHelper(RESOLUTION_META[state.quality].helper);
accordion.syncValues(state);
refreshCropAndSummary();
renderHistory();
loadServerHealth();
applyPresetFromLocation();
