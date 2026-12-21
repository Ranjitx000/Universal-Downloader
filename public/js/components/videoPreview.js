/**
 * VideoPreviewCard component: header metadata, viewport states, playback controls bar, and CropOverlay.
 */

import { isSafeHttpUrl } from '../utils.js';

export class VideoPreviewCard {
    constructor(refs, cropOverlay, handlers) {
        this.refs = refs;
        this.cropOverlay = cropOverlay;
        this.handlers = handlers;
        this._bindEvents();
    }

    setHeader({ iconSrc, title, metaText }) {
        if (iconSrc) {
            this.refs.platformIcon.src = iconSrc;
            this.refs.platformIcon.classList.remove('hidden');
        }
        this.refs.title.textContent = title;
        if (metaText) {
            this.refs.meta.textContent = metaText;
            this.refs.meta.classList.remove('hidden');
        } else {
            this.refs.meta.textContent = '';
            this.refs.meta.classList.add('hidden');
        }
    }

    setLoading(loading) {
        this.refs.loadingOverlay.classList.toggle('hidden', !loading);
    }

    showEmpty() {
        this.refs.emptyStage.classList.remove('hidden');
        this.refs.ytHost.classList.add('hidden');
        this.refs.staticPreview.classList.add('hidden');
        this.setControlsEnabled(false);
    }

    showYouTube() {
        this.refs.emptyStage.classList.add('hidden');
        this.refs.staticPreview.classList.add('hidden');
        this.refs.ytHost.classList.remove('hidden');
    }

    showStatic(thumbUrl, label, note = '') {
        this.refs.staticLabel.textContent = label;
        this.refs.staticNote.textContent = note;
        if (isSafeHttpUrl(thumbUrl)) {
            this.refs.staticThumb.src = thumbUrl;
            this.refs.staticThumb.classList.remove('hidden');
        } else {
            this.refs.staticThumb.removeAttribute('src');
            this.refs.staticThumb.classList.add('hidden');
        }
        this.refs.emptyStage.classList.add('hidden');
        this.refs.ytHost.classList.add('hidden');
        this.refs.staticPreview.classList.remove('hidden');
    }

    setControlsEnabled(enabled) {
        const disabled = !enabled;
        this.refs.playSelectionBtn.disabled = disabled;
        this.refs.loopBtn.disabled = disabled;
        this.refs.muteBtn.disabled = disabled;
        this.refs.volumeSlider.disabled = disabled;
        this.refs.speedSelect.disabled = disabled;
    }

    setPreviewing(active) {
        this.refs.playSelectionBtn.classList.toggle('is-active', active);
        this.refs.playSelectionLabel.textContent = active ? 'Stop Preview' : 'Play Selection';
    }

    setLoopActive(active) {
        this.refs.loopBtn.classList.toggle('is-active', active);
        this.refs.loopBtn.setAttribute('aria-pressed', String(active));
    }

    setMuted(muted, volumeValue) {
        this.refs.muteBtn.classList.toggle('is-muted', muted);
        this.refs.muteBtn.setAttribute('aria-pressed', String(muted));
        this.refs.muteBtn.setAttribute('aria-label', muted ? 'Unmute preview' : 'Mute preview');
        if (typeof volumeValue === 'number') {
            this.refs.volumeSlider.value = String(volumeValue);
        }
    }

    updateCropOverlay({ hasVideo, isVideoOrGif, aspectRatio, aspectMode }) {
        this.cropOverlay.update({
            visible: Boolean(hasVideo && isVideoOrGif),
            aspectRatio,
            aspectMode,
        });
    }

    _bindEvents() {
        this.refs.changeVideoBtn.addEventListener('click', () => this.handlers.onChangeVideo());
        this.refs.playSelectionBtn.addEventListener('click', () => this.handlers.onPlaySelection());
        this.refs.loopBtn.addEventListener('click', () => this.handlers.onToggleLoop());
        this.refs.muteBtn.addEventListener('click', () => this.handlers.onToggleMute());
        this.refs.volumeSlider.addEventListener('input', () => {
            this.handlers.onVolumeChange(Number(this.refs.volumeSlider.value));
        });
        this.refs.speedSelect.addEventListener('change', () => {
            this.handlers.onSpeedChange(Number(this.refs.speedSelect.value));
        });
    }
}
