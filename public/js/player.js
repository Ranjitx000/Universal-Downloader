/**
 * YouTube IFrame Player API controller with selection preview looping and playhead updates.
 */

let ytApiPromise = null;

function loadYouTubeIframeApi() {
    if (window.YT && typeof window.YT.Player === 'function') {
        return Promise.resolve(window.YT);
    }
    if (ytApiPromise) return ytApiPromise;

    ytApiPromise = new Promise((resolve, reject) => {
        const timeoutId = window.setTimeout(() => {
            reject(new Error('YouTube player API timed out.'));
        }, 12000);

        const prevCallback = window.onYouTubeIframeAPIReady;
        window.onYouTubeIframeAPIReady = () => {
            window.clearTimeout(timeoutId);
            if (typeof prevCallback === 'function') prevCallback();
            resolve(window.YT);
        };

        const script = document.createElement('script');
        script.src = 'https://www.youtube.com/iframe_api';
        script.async = true;
        script.onerror = () => {
            window.clearTimeout(timeoutId);
            ytApiPromise = null;
            reject(new Error('Could not load YouTube preview player.'));
        };
        document.head.appendChild(script);
    });

    return ytApiPromise;
}

export class YouTubePreviewController {
    constructor({ mountId, onReady, onTimeUpdate, onPreviewStateChange, onPlayStateChange, onError }) {
        this.mountId = mountId;
        this.onReady = onReady;
        this.onTimeUpdate = onTimeUpdate;
        this.onPreviewStateChange = onPreviewStateChange;
        this.onPlayStateChange = onPlayStateChange;
        this.onError = onError;

        this.player = null;
        this.ready = false;
        this.currentVideoId = null;
        this.tickTimer = null;
        this.previewStart = 0;
        this.previewEnd = null;
        this.isPreviewing = false;
        this.isPlaying = false;
        this.loopSelection = false;
        this.playbackRate = 1;
    }

    async loadVideo(videoId) {
        this.stopPreview();
        this.currentVideoId = videoId;

        let YT;
        try {
            YT = await loadYouTubeIframeApi();
        } catch (err) {
            if (this.onError) this.onError(err.message);
            return;
        }

        if (this.player && this.ready) {
            this.player.cueVideoById(videoId);
            this._startPlayheadLoop();
            if (this.onReady) this.onReady(this.getDuration());
            return;
        }

        this.destroy();
        const container = document.getElementById(this.mountId);
        if (!container) return;
        const inner = document.createElement('div');
        inner.id = `${this.mountId}-frame`;
        container.replaceChildren(inner);

        this.player = new YT.Player(inner.id, {
            host: 'https://www.youtube.com',
            videoId,
            width: '100%',
            height: '100%',
            playerVars: {
                enablejsapi: 1,
                rel: 0,
                modestbranding: 1,
                playsinline: 1,
                origin: window.location.origin,
            },
            events: {
                onReady: () => {
                    this.ready = true;
                    if (typeof this.player.setPlaybackRate === 'function') {
                        this.player.setPlaybackRate(this.playbackRate);
                    }
                    this._startPlayheadLoop();
                    if (this.onReady) this.onReady(this.getDuration());
                },
                onStateChange: (event) => {
                    const playing = event.data === YT.PlayerState.PLAYING;
                    this._setPlaying(playing);
                    if (event.data === YT.PlayerState.ENDED && this.isPreviewing) {
                        if (this.loopSelection) {
                            this.seekTo(this.previewStart);
                            this.player.playVideo();
                        } else {
                            this.stopPreview();
                        }
                    }
                    if (event.data === YT.PlayerState.PAUSED && this.isPreviewing) {
                        this._setPreviewing(false);
                    }
                },
                onError: (event) => {
                    const code = event.data;
                    const msg =
                        code === 101 || code === 150
                            ? 'Embedded playback is disabled by the video owner. You can still trim and download using timestamps.'
                            : 'Embedded preview unavailable for this video. You can still trim and download using timestamps.';
                    if (this.onError) this.onError(msg);
                },
            },
        });
    }

    getCurrentTime() {
        if (!this.player || !this.ready || typeof this.player.getCurrentTime !== 'function') {
            return 0;
        }
        return Number(this.player.getCurrentTime()) || 0;
    }

    getDuration() {
        if (!this.player || !this.ready || typeof this.player.getDuration !== 'function') {
            return 0;
        }
        return Number(this.player.getDuration()) || 0;
    }

    seekTo(seconds) {
        if (!this.player || !this.ready || typeof this.player.seekTo !== 'function') return;
        const duration = this.getDuration();
        const clamped = duration > 0 ? Math.max(0, Math.min(seconds, duration)) : Math.max(0, seconds);
        this.player.seekTo(clamped, true);
        if (this.onTimeUpdate) this.onTimeUpdate(clamped);
    }

    nudge(deltaSeconds) {
        if (!this.player || !this.ready) return;
        this.seekTo(this.getCurrentTime() + deltaSeconds);
    }

    togglePlayPause() {
        if (!this.player || !this.ready) return;
        if (this.isPlaying) {
            this.player.pauseVideo();
            if (this.isPreviewing) this._setPreviewing(false);
        } else {
            this.player.playVideo();
        }
    }

    setPlaybackRate(rate) {
        const numeric = Number(rate);
        if (!Number.isFinite(numeric) || numeric <= 0) return;
        this.playbackRate = numeric;
        if (this.player && this.ready && typeof this.player.setPlaybackRate === 'function') {
            this.player.setPlaybackRate(numeric);
        }
    }

    isMuted() {
        if (!this.player || !this.ready || typeof this.player.isMuted !== 'function') return false;
        return Boolean(this.player.isMuted());
    }

    getVolume() {
        if (!this.player || !this.ready || typeof this.player.getVolume !== 'function') return 100;
        return Number(this.player.getVolume());
    }

    setVolume(percent) {
        const clamped = Math.max(0, Math.min(100, Math.round(Number(percent) || 0)));
        if (!this.player || !this.ready || typeof this.player.setVolume !== 'function') return clamped;
        this.player.setVolume(clamped);
        if (clamped === 0) {
            this.player.mute();
        } else if (this.isMuted()) {
            this.player.unMute();
        }
        return clamped;
    }

    toggleMute() {
        if (!this.player || !this.ready) return false;
        if (this.isMuted()) {
            this.player.unMute();
            return false;
        }
        this.player.mute();
        return true;
    }

    setLoopSelection(enabled) {
        this.loopSelection = Boolean(enabled);
    }

    previewRange(startSeconds, endSeconds) {
        if (!this.player || !this.ready) return;
        this.previewStart = Math.max(0, startSeconds);
        this.previewEnd = Number.isFinite(endSeconds) && endSeconds > this.previewStart ? endSeconds : null;
        this.seekTo(this.previewStart);
        this.player.playVideo();
        this._setPreviewing(true);
    }

    stopPreview() {
        if (this.player && this.ready && typeof this.player.pauseVideo === 'function') {
            try {
                this.player.pauseVideo();
            } catch {
                // ignore player race
            }
        }
        this.previewEnd = null;
        this._setPreviewing(false);
    }

    destroy() {
        this._stopPlayheadLoop();
        this.ready = false;
        this.previewEnd = null;
        this._setPreviewing(false);
        this._setPlaying(false);
        if (this.player && typeof this.player.destroy === 'function') {
            try {
                this.player.destroy();
            } catch {
                // ignore
            }
        }
        this.player = null;
    }

    _setPlaying(active) {
        if (this.isPlaying === active) return;
        this.isPlaying = active;
        if (this.onPlayStateChange) this.onPlayStateChange(active);
    }

    _setPreviewing(active) {
        if (this.isPreviewing === active) return;
        this.isPreviewing = active;
        if (this.onPreviewStateChange) this.onPreviewStateChange(active);
    }

    _startPlayheadLoop() {
        this._stopPlayheadLoop();
        this.tickTimer = window.setInterval(() => {
            if (!this.player || !this.ready) return;
            const current = this.getCurrentTime();
            if (this.onTimeUpdate) this.onTimeUpdate(current);
            if (this.isPreviewing && this.previewEnd !== null && current >= this.previewEnd - 0.08) {
                if (this.loopSelection) {
                    this.seekTo(this.previewStart);
                    this.player.playVideo();
                } else {
                    this.stopPreview();
                    this.seekTo(this.previewEnd);
                }
            }
        }, 120);
    }

    _stopPlayheadLoop() {
        if (this.tickTimer !== null) {
            window.clearInterval(this.tickTimer);
            this.tickTimer = null;
        }
    }
}
