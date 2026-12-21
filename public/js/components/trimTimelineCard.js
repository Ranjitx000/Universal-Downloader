/**
 * TrimTimelineCard component: visual timeline instructions, Start/End Time inputs, Set Current, and utility actions.
 */

export class TrimTimelineCard {
    constructor(refs, handlers) {
        this.refs = refs;
        this.handlers = handlers;
        this._bindEvents();
    }

    setVisible(visible) {
        this.refs.card.classList.toggle('hidden', !visible);
    }

    setInstruction(text) {
        this.refs.instruction.textContent = text;
    }

    setSetCurrentEnabled(enabled) {
        this.refs.setStartBtn.disabled = !enabled;
        this.refs.setEndBtn.disabled = !enabled;
        this.refs.previewCutBtn.disabled = !enabled;
    }

    setPreviewing(active) {
        this.refs.previewCutBtn.classList.toggle('is-active', active);
        this.refs.previewCutBtn.textContent = active ? 'Stop Preview' : 'Preview Cut';
    }

    setValidationError(target, message) {
        this.refs.startInput.classList.toggle('is-error', target === 'start' || target === 'both');
        this.refs.endInput.classList.toggle('is-error', target === 'end' || target === 'both');
        if (message) {
            this.refs.validationMsg.textContent = message;
            this.refs.validationMsg.classList.remove('hidden');
        } else {
            this.refs.validationMsg.textContent = '';
            this.refs.validationMsg.classList.add('hidden');
        }
    }

    setCopyFeedback(text) {
        this.refs.copyLinkBtn.textContent = text;
    }

    _bindEvents() {
        this.refs.startInput.addEventListener('input', () => this.handlers.onInputChange());
        this.refs.endInput.addEventListener('input', () => this.handlers.onInputChange());
        this.refs.setStartBtn.addEventListener('click', () => this.handlers.onSetStart());
        this.refs.setEndBtn.addEventListener('click', () => this.handlers.onSetEnd());
        this.refs.previewCutBtn.addEventListener('click', () => this.handlers.onPreviewCut());
        this.refs.resetTrimBtn.addEventListener('click', () => this.handlers.onResetTrim());
        this.refs.copyLinkBtn.addEventListener('click', () => this.handlers.onCopyLink());
    }
}
