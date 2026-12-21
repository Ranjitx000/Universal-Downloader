/**
 * Modular ExportSidebar subcomponents:
 * - AspectRatioGrid (2x2 visual cards with Selected pill + checkmark)
 * - AdvancedSettingsAccordion (collapsed by default)
 * - DownloadActionButton (CTA with integrated progress bar)
 * - ExportSidebar (Media Type tabs, conditional controls, Summary box)
 */

export class AspectRatioGrid {
    constructor({ buttons, framingBlock, framingButtons, smartCropRow, smartCropCheck, onSelectRatio, onSelectMode, onToggleSmartCrop }) {
        this.buttons = buttons;
        this.framingBlock = framingBlock;
        this.framingButtons = framingButtons;
        this.smartCropRow = smartCropRow || null;
        this.smartCropCheck = smartCropCheck || null;
        this.onSelectRatio = onSelectRatio;
        this.onSelectMode = onSelectMode;
        this.onToggleSmartCrop = onToggleSmartCrop;
        this._bindEvents();
    }

    setVisible(visible) {
        this.buttons.forEach((btn) => {
            btn.closest('.aspect-section')?.classList.toggle('hidden', !visible);
        });
    }

    setValue(ratio, mode, smartCrop = false) {
        this.buttons.forEach((btn) => {
            const active = btn.dataset.aspect === ratio;
            btn.classList.toggle('active', active);
            btn.setAttribute('aria-checked', String(active));
        });
        this.framingBlock.classList.toggle('hidden', ratio === 'original');
        this.framingButtons.forEach((btn) => {
            const active = btn.dataset.aspectMode === mode;
            btn.classList.toggle('active', active);
            btn.setAttribute('aria-checked', String(active));
        });
        if (this.smartCropRow) {
            this.smartCropRow.classList.toggle('hidden', ratio === 'original' || mode !== 'crop');
        }
        if (this.smartCropCheck) {
            this.smartCropCheck.checked = Boolean(smartCrop);
        }
    }

    _bindEvents() {
        this.buttons.forEach((btn) => {
            btn.addEventListener('click', () => this.onSelectRatio(btn.dataset.aspect));
        });
        this.framingButtons.forEach((btn) => {
            btn.addEventListener('click', () => this.onSelectMode(btn.dataset.aspectMode));
        });
        if (this.smartCropCheck && this.onToggleSmartCrop) {
            this.smartCropCheck.addEventListener('change', () => {
                this.onToggleSmartCrop(this.smartCropCheck.checked);
            });
        }
    }
}

export class AdvancedSettingsAccordion {
    constructor({ details, speedSelect, fadeInWrap, fadeOutWrap, normalizeWrap, fadeInInput, fadeOutInput, normalizeCheck, onChange }) {
        this.details = details;
        this.speedSelect = speedSelect;
        this.fadeInWrap = fadeInWrap;
        this.fadeOutWrap = fadeOutWrap;
        this.normalizeWrap = normalizeWrap;
        this.fadeInInput = fadeInInput;
        this.fadeOutInput = fadeOutInput;
        this.normalizeCheck = normalizeCheck;
        this.onChange = onChange;
        this._bindEvents();
    }

    setAudioOptionsVisible(visible) {
        this.fadeInWrap.classList.toggle('hidden', !visible);
        this.fadeOutWrap.classList.toggle('hidden', !visible);
        this.normalizeWrap.classList.toggle('hidden', !visible);
    }

    syncValues({ exportSpeed, fadeInSeconds, fadeOutSeconds, normalizeAudio }) {
        this.speedSelect.value = String(exportSpeed);
        this.fadeInInput.value = String(fadeInSeconds);
        this.fadeOutInput.value = String(fadeOutSeconds);
        this.normalizeCheck.checked = Boolean(normalizeAudio);
    }

    _bindEvents() {
        this.speedSelect.addEventListener('change', () => {
            this.onChange({ exportSpeed: Number(this.speedSelect.value) || 1 });
        });
        this.fadeInInput.addEventListener('input', () => {
            const val = Math.max(0, Math.min(10, Number(this.fadeInInput.value) || 0));
            this.onChange({ fadeInSeconds: val });
        });
        this.fadeOutInput.addEventListener('input', () => {
            const val = Math.max(0, Math.min(10, Number(this.fadeOutInput.value) || 0));
            this.onChange({ fadeOutSeconds: val });
        });
        this.normalizeCheck.addEventListener('change', () => {
            this.onChange({ normalizeAudio: this.normalizeCheck.checked });
        });
    }
}

export class DownloadActionButton {
    constructor({ button, progressFill, label, icon, onClick }) {
        this.button = button;
        this.progressFill = progressFill;
        this.label = label;
        this.icon = icon;
        this.button.addEventListener('click', () => {
            if (!this.button.disabled) onClick();
        });
    }

    setIdle(text) {
        this.button.disabled = false;
        this.button.classList.remove('is-busy');
        this.button.removeAttribute('aria-busy');
        this.progressFill.style.width = '0%';
        this.label.textContent = text;
        if (this.icon) this.icon.classList.remove('hidden');
    }

    setProgress(text, percent) {
        const pct = Math.max(0, Math.min(100, Math.round(Number(percent) || 0)));
        this.button.disabled = true;
        this.button.classList.add('is-busy');
        this.button.setAttribute('aria-busy', 'true');
        this.progressFill.style.width = `${pct}%`;
        this.label.textContent = `${text} ${pct}%`;
        if (this.icon) this.icon.classList.add('hidden');
    }
}

export class ExportSidebar {
    constructor(refs, { aspectGrid, accordion, actionBtn }, handlers) {
        this.refs = refs;
        this.aspectGrid = aspectGrid;
        this.accordion = accordion;
        this.actionBtn = actionBtn;
        this.handlers = handlers;
        this._bindEvents();
    }

    updateMediaType(mediaType, { isSpotify }) {
        this.refs.typeTabs.forEach((btn) => {
            const type = btn.dataset.mediaType;
            const disabled = isSpotify && (type === 'video' || type === 'gif');
            btn.disabled = disabled;
            const active = type === mediaType;
            btn.classList.toggle('active', active);
            btn.setAttribute('aria-selected', String(active));
        });

        const isVideo = mediaType === 'video';
        const isAudio = mediaType === 'audio';
        const isGif = mediaType === 'gif';

        this.refs.videoFormatBlock.classList.toggle('hidden', !isVideo);
        this.refs.audioFormatBlock.classList.toggle('hidden', !isAudio);
        this.refs.resolutionBlock.classList.toggle('hidden', !isVideo);
        this.refs.gifOptionsBlock.classList.toggle('hidden', !isGif);
        this.refs.aspectSection.classList.toggle('hidden', isAudio);
        if (this.refs.captionsBurnBlock) {
            this.refs.captionsBurnBlock.classList.toggle('hidden', !isVideo);
        }
        this.accordion.setAudioOptionsVisible(!isGif);
    }

    setFormatButtons(mode) {
        this.refs.formatButtons.forEach((btn) => {
            const active = btn.dataset.mode === mode;
            btn.classList.toggle('active', active);
            btn.setAttribute('aria-checked', String(active));
        });
    }

    setResolutionHelper(text) {
        this.refs.resolutionHelper.textContent = text;
    }

    setSummary(text) {
        this.refs.summaryText.textContent = text;
    }

    setCutModeVisible(visible) {
        this.refs.cutModeBlock.classList.toggle('hidden', !visible);
    }

    _bindEvents() {
        this.refs.typeTabs.forEach((btn) => {
            btn.addEventListener('click', () => {
                if (!btn.disabled) this.handlers.onMediaTypeChange(btn.dataset.mediaType);
            });
        });

        this.refs.formatButtons.forEach((btn) => {
            btn.addEventListener('click', () => {
                if (!btn.disabled) this.handlers.onModeChange(btn.dataset.mode);
            });
        });

        this.refs.resolutionSelect.addEventListener('change', () => {
            this.handlers.onQualityChange(this.refs.resolutionSelect.value);
        });

        this.refs.gifFpsSelect.addEventListener('change', () => {
            this.handlers.onGifChange({ gifFps: Number(this.refs.gifFpsSelect.value) });
        });

        this.refs.gifWidthSelect.addEventListener('change', () => {
            this.handlers.onGifChange({ gifWidth: Number(this.refs.gifWidthSelect.value) });
        });

        this.refs.cutModeRadios.forEach((radio) => {
            radio.addEventListener('change', () => {
                if (radio.checked) this.handlers.onCutModeChange(radio.value);
            });
        });
    }
}
