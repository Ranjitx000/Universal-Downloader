/**
 * CropOverlay component: renders non-blocking live crop masks & dashed guide borders over 16:9 video.
 */

const CROP_PRESETS = {
    '9:16': { visibleWidthPct: (9 / 16) / (16 / 9) * 100, label: '9:16 Vertical Crop Area' },
    '1:1': { visibleWidthPct: 1 / (16 / 9) * 100, label: '1:1 Square Crop Area' },
    '4:5': { visibleWidthPct: (4 / 5) / (16 / 9) * 100, label: '4:5 Portrait Crop Area' },
};

export class CropOverlay {
    constructor({ root, maskLeft, maskRight, guideBox, labelEl }) {
        this.root = root;
        this.maskLeft = maskLeft;
        this.maskRight = maskRight;
        this.guideBox = guideBox;
        this.labelEl = labelEl;
    }

    update({ visible, aspectRatio, aspectMode }) {
        const preset = CROP_PRESETS[aspectRatio];
        if (!visible || aspectMode !== 'crop' || !preset) {
            this.root.classList.add('hidden');
            return;
        }

        const sidePct = Math.max(0, (100 - preset.visibleWidthPct) / 2);
        this.maskLeft.style.width = `${sidePct}%`;
        this.maskRight.style.width = `${sidePct}%`;
        this.guideBox.style.left = `${sidePct}%`;
        this.guideBox.style.width = `${preset.visibleWidthPct}%`;
        this.labelEl.textContent = preset.label;
        this.root.classList.remove('hidden');
    }
}
