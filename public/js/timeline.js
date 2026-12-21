/**
 * Interactive dual-handle range trim timeline with pointer capture, ARIA keyboard support,
 * real numpy waveform canvas rendering, stitched filmstrip background, and hover scrub preview.
 */

import { formatShortTime, formatTimestamp, el } from './utils.js';

export class TrimTimeline {
    constructor({
        shell,
        ruler,
        track,
        filmstrip,
        waveformFallback,
        waveformCanvas,
        hoverTip,
        hoverFrame,
        hoverTime,
        maskLeft,
        maskRight,
        selection,
        durationBadge,
        playhead,
        handleStart,
        handleEnd,
        onChange,
        onSeek,
    }) {
        this.shell = shell;
        this.ruler = ruler;
        this.track = track;
        this.filmstrip = filmstrip || null;
        this.waveformFallback = waveformFallback || null;
        this.waveformCanvas = waveformCanvas || null;
        this.hoverTip = hoverTip || null;
        this.hoverFrame = hoverFrame || null;
        this.hoverTime = hoverTime || null;
        this.maskLeft = maskLeft;
        this.maskRight = maskRight;
        this.selection = selection;
        this.durationBadge = durationBadge || null;
        this.playhead = playhead;
        this.handleStart = handleStart;
        this.handleEnd = handleEnd;
        this.onChange = onChange;
        this.onSeek = onSeek;

        this.duration = 0;
        this.start = 0;
        this.end = 0;
        this.currentTime = 0;
        this.enabled = false;
        this.dragging = null;

        this.waveformPeaks = [];
        this.filmstripMeta = null;

        this._bindEvents();
        this.render();
    }

    setDuration(seconds) {
        const clean = Number.isFinite(seconds) && seconds > 0 ? seconds : 0;
        this.duration = clean;
        this.start = 0;
        this.end = clean;
        this.currentTime = 0;
        this.setEnabled(clean > 0);
        this._buildRuler();
        this.clearPreviewAssets();
        this.render();
    }

    setPreviewAssets({ waveform, filmstripUrl, frameCount, frameWidth, frameHeight }) {
        if (Array.isArray(waveform) && waveform.length > 0) {
            this.waveformPeaks = waveform;
            if (this.waveformFallback) this.waveformFallback.classList.add('hidden');
            if (this.waveformCanvas) this.waveformCanvas.classList.remove('hidden');
        }
        if (filmstripUrl && frameCount > 0) {
            this.filmstripMeta = {
                url: filmstripUrl,
                frameCount,
                frameWidth: frameWidth || 160,
                frameHeight: frameHeight || 90,
            };
            if (this.filmstrip) {
                this.filmstrip.style.backgroundImage = `url("${filmstripUrl}")`;
                this.filmstrip.classList.remove('hidden');
            }
        }
        this._drawWaveform();
    }

    clearPreviewAssets() {
        this.waveformPeaks = [];
        this.filmstripMeta = null;
        if (this.waveformFallback) this.waveformFallback.classList.remove('hidden');
        if (this.waveformCanvas) this.waveformCanvas.classList.add('hidden');
        if (this.filmstrip) {
            this.filmstrip.style.backgroundImage = '';
            this.filmstrip.classList.add('hidden');
        }
        if (this.hoverTip) this.hoverTip.classList.add('hidden');
    }

    setEnabled(enabled) {
        this.enabled = Boolean(enabled && this.duration > 0);
        this.shell.classList.toggle('is-disabled', !this.enabled);
        this.handleStart.disabled = !this.enabled;
        this.handleEnd.disabled = !this.enabled;
    }

    setRange(startSeconds, endSeconds) {
        if (this.duration <= 0) return;
        const minGap = Math.min(1, this.duration * 0.1);
        const clampedStart = Math.max(0, Math.min(startSeconds, this.duration - minGap));
        const clampedEnd = Math.min(this.duration, Math.max(endSeconds, clampedStart + minGap));
        this.start = Math.round(clampedStart * 1000) / 1000;
        this.end = Math.round(clampedEnd * 1000) / 1000;
        this.render();
    }

    setPlayhead(seconds) {
        if (this.duration <= 0) {
            this.currentTime = 0;
        } else {
            this.currentTime = Math.max(0, Math.min(seconds, this.duration));
        }
        const pct = this.duration > 0 ? (this.currentTime / this.duration) * 100 : 0;
        this.playhead.style.left = `${pct}%`;
    }

    render() {
        const startPct = this.duration > 0 ? (this.start / this.duration) * 100 : 0;
        const endPct = this.duration > 0 ? (this.end / this.duration) * 100 : 100;

        this.maskLeft.style.width = `${startPct}%`;
        this.maskRight.style.width = `${Math.max(0, 100 - endPct)}%`;

        this.selection.style.left = `${startPct}%`;
        this.selection.style.width = `${Math.max(0, endPct - startPct)}%`;

        if (this.durationBadge) {
            const centerPct = Math.max(8, Math.min(92, (startPct + endPct) / 2));
            this.durationBadge.style.left = `${centerPct}%`;
            if (this.duration > 0) {
                const len = Math.max(0, this.end - this.start);
                const total = Math.round(len);
                const mins = Math.floor(total / 60);
                const secs = total % 60;
                const label = mins > 0 ? `${mins}m ${secs}s Selected` : `${secs}s Selected`;
                this.durationBadge.textContent = label;
                this.durationBadge.classList.remove('hidden');
            } else {
                this.durationBadge.classList.add('hidden');
            }
        }

        this.handleStart.style.left = `${startPct}%`;
        this.handleEnd.style.left = `${endPct}%`;

        const maxVal = Math.max(1, Math.round(this.duration));
        this.handleStart.setAttribute('aria-valuemax', String(maxVal));
        this.handleStart.setAttribute('aria-valuenow', String(Math.round(this.start)));
        this.handleStart.setAttribute('aria-valuetext', formatTimestamp(this.start));

        this.handleEnd.setAttribute('aria-valuemax', String(maxVal));
        this.handleEnd.setAttribute('aria-valuenow', String(Math.round(this.end)));
        this.handleEnd.setAttribute('aria-valuetext', formatTimestamp(this.end));

        this.setPlayhead(this.currentTime);
        this._drawWaveform();
    }

    _drawWaveform() {
        const canvas = this.waveformCanvas;
        if (!canvas || !this.waveformPeaks.length) return;
        const rect = this.track.getBoundingClientRect();
        const width = Math.max(1, Math.floor(rect.width));
        const height = Math.max(1, Math.floor(rect.height));
        const dpr = Math.min(2, window.devicePixelRatio || 1);

        if (canvas.width !== width * dpr || canvas.height !== height * dpr) {
            canvas.width = width * dpr;
            canvas.height = height * dpr;
        }
        const ctx = canvas.getContext('2d');
        if (!ctx) return;
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.clearRect(0, 0, width, height);

        const count = this.waveformPeaks.length;
        const step = width / count;
        const barWidth = Math.max(1.5, step * 0.62);
        const startRatio = this.duration > 0 ? this.start / this.duration : 0;
        const endRatio = this.duration > 0 ? this.end / this.duration : 1;
        const maxBarHeight = height * 0.78;
        const midY = height / 2;

        const isLight = document.documentElement.dataset.theme === 'light';
        for (let i = 0; i < count; i += 1) {
            const peak = this.waveformPeaks[i];
            const ratio = i / count;
            const inRange = ratio >= startRatio && ratio <= endRatio;
            ctx.fillStyle = inRange
                ? (isLight ? 'rgba(15, 15, 15, 0.88)' : 'rgba(255, 255, 255, 0.92)')
                : (isLight ? 'rgba(15, 15, 15, 0.20)' : 'rgba(255, 255, 255, 0.24)');
            const barH = Math.max(3, peak * maxBarHeight);
            const x = i * step + (step - barWidth) / 2;
            ctx.fillRect(x, midY - barH / 2, barWidth, barH);
        }
    }

    _updateHoverPreview(clientX) {
        if (!this.enabled || !this.hoverTip || !this.hoverTime || !this.hoverFrame || !this.filmstripMeta) {
            if (this.hoverTip) this.hoverTip.classList.add('hidden');
            return;
        }
        const rect = this.track.getBoundingClientRect();
        if (rect.width <= 0) return;
        const ratio = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
        const sec = ratio * this.duration;

        const { url, frameCount, frameWidth, frameHeight } = this.filmstripMeta;
        const frameIdx = Math.min(frameCount - 1, Math.floor(ratio * frameCount));
        this.hoverFrame.style.backgroundImage = `url("${url}")`;
        this.hoverFrame.style.backgroundSize = `${frameCount * frameWidth}px ${frameHeight}px`;
        this.hoverFrame.style.backgroundPosition = `-${frameIdx * frameWidth}px 0px`;

        this.hoverTime.textContent = formatTimestamp(sec);
        const minPct = Math.min(45, (90 / rect.width) * 100);
        const clampedPct = Math.max(minPct, Math.min(100 - minPct, ratio * 100));
        this.hoverTip.style.left = `${clampedPct}%`;
        this.hoverTip.classList.remove('hidden');
    }

    _buildRuler() {
        this.ruler.replaceChildren();
        if (this.duration <= 0) return;
        const ticks = 6;
        for (let i = 0; i <= ticks; i += 1) {
            const pct = (i / ticks) * 100;
            const timeSec = (this.duration * i) / ticks;
            const tick = el('span', 'ruler-tick', formatShortTime(timeSec));
            tick.style.left = `${pct}%`;
            if (i === 0) tick.style.transform = 'translateX(0%)';
            if (i === ticks) tick.style.transform = 'translateX(-100%)';
            this.ruler.appendChild(tick);
        }
    }

    _secondsFromClientX(clientX) {
        const rect = this.track.getBoundingClientRect();
        if (rect.width <= 0 || this.duration <= 0) return 0;
        const ratio = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
        return this.duration >= 5 ? Math.round(ratio * this.duration) : Math.round(ratio * this.duration * 10) / 10;
    }

    _emitChange(which) {
        if (this.onChange) this.onChange(this.start, this.end, which);
    }

    _bindEvents() {
        const startDrag = (which) => (event) => {
            if (!this.enabled) return;
            event.preventDefault();
            event.stopPropagation();
            this.dragging = which;
            if (this.hoverTip) this.hoverTip.classList.add('hidden');
            event.currentTarget.setPointerCapture(event.pointerId);
        };

        const moveDrag = (event) => {
            if (!this.dragging || !this.enabled) return;
            const targetSec = this._secondsFromClientX(event.clientX);
            const minGap = Math.min(1, this.duration * 0.1);
            if (this.dragging === 'start') {
                this.start = Math.max(0, Math.min(targetSec, this.end - minGap));
            } else {
                this.end = Math.min(this.duration, Math.max(targetSec, this.start + minGap));
            }
            this.render();
            this._emitChange(this.dragging);
        };

        const endDrag = () => {
            this.dragging = null;
        };

        this.handleStart.addEventListener('pointerdown', startDrag('start'));
        this.handleEnd.addEventListener('pointerdown', startDrag('end'));
        this.handleStart.addEventListener('pointermove', moveDrag);
        this.handleEnd.addEventListener('pointermove', moveDrag);
        this.handleStart.addEventListener('pointerup', endDrag);
        this.handleEnd.addEventListener('pointerup', endDrag);
        this.handleStart.addEventListener('pointercancel', endDrag);
        this.handleEnd.addEventListener('pointercancel', endDrag);

        this.track.addEventListener('pointermove', (event) => {
            if (this.dragging || event.pointerType === 'touch') return;
            this._updateHoverPreview(event.clientX);
        });
        this.track.addEventListener('pointerleave', () => {
            if (this.hoverTip) this.hoverTip.classList.add('hidden');
        });

        this.track.addEventListener('click', (event) => {
            if (!this.enabled || this.dragging) return;
            if (event.target === this.handleStart || event.target === this.handleEnd) return;
            const targetSec = this._secondsFromClientX(event.clientX);
            this.setPlayhead(targetSec);
            if (this.onSeek) this.onSeek(targetSec);
        });

        const handleKey = (which) => (event) => {
            if (!this.enabled) return;
            const step = event.shiftKey ? 10 : 1;
            const minGap = Math.min(1, this.duration * 0.1);
            let handled = true;

            if (which === 'start') {
                if (event.key === 'ArrowLeft') this.start = Math.max(0, this.start - step);
                else if (event.key === 'ArrowRight') this.start = Math.min(this.end - minGap, this.start + step);
                else if (event.key === 'Home') this.start = 0;
                else if (event.key === 'End') this.start = Math.max(0, this.end - minGap);
                else handled = false;
            } else {
                if (event.key === 'ArrowLeft') this.end = Math.max(this.start + minGap, this.end - step);
                else if (event.key === 'ArrowRight') this.end = Math.min(this.duration, this.end + step);
                else if (event.key === 'Home') this.end = Math.min(this.duration, this.start + minGap);
                else if (event.key === 'End') this.end = this.duration;
                else handled = false;
            }

            if (handled) {
                event.preventDefault();
                this.render();
                this._emitChange(which);
            }
        };

        this.handleStart.addEventListener('keydown', handleKey('start'));
        this.handleEnd.addEventListener('keydown', handleKey('end'));

        window.addEventListener('resize', () => this._drawWaveform());
        window.addEventListener('rpcut:themechange', () => this._drawWaveform());
    }
}
