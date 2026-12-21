/**
 * Navbar component: active pill highlight, mobile drawer, URL modal trigger, and live status pill.
 */

export class Navbar {
    constructor({ siteNav, menuToggle, navLinks, statusPill, statusDot, statusLabel, pasteModalBtn, onOpenUrlModal }) {
        this.siteNav = siteNav;
        this.menuToggle = menuToggle;
        this.navLinks = navLinks;
        this.statusPill = statusPill;
        this.statusDot = statusDot;
        this.statusLabel = statusLabel;
        this.pasteModalBtn = pasteModalBtn;
        this.onOpenUrlModal = onOpenUrlModal;

        this.idleState = { tone: 'ok', text: '' };
        this._bindEvents();
    }

    setIdleStatus(tone, text) {
        this.idleState = { tone, text };
        this._applyStatus(tone, text);
    }

    setBusyStatus(text) {
        this._applyStatus('busy', text);
    }

    restoreIdleStatus() {
        this._applyStatus(this.idleState.tone, this.idleState.text);
    }

    _applyStatus(tone, text) {
        this.statusLabel.textContent = text;
        this.statusPill.dataset.tone = tone;
        this.statusDot.className = `status-dot ${tone}`;
        this.statusPill.classList.toggle('hidden', !text);
    }

    closeMenu() {
        if (!this.siteNav || !this.menuToggle) return;
        this.siteNav.classList.remove('is-open');
        this.menuToggle.setAttribute('aria-expanded', 'false');
    }

    _bindEvents() {
        if (this.pasteModalBtn && this.onOpenUrlModal) {
            this.pasteModalBtn.addEventListener('click', () => {
                this.closeMenu();
                this.onOpenUrlModal();
            });
        }

        if (this.menuToggle && this.siteNav) {
            this.menuToggle.addEventListener('click', (event) => {
                event.stopPropagation();
                const isOpen = this.siteNav.classList.toggle('is-open');
                this.menuToggle.setAttribute('aria-expanded', String(isOpen));
            });

            document.addEventListener('click', (event) => {
                if (!this.siteNav.classList.contains('is-open')) return;
                if (!this.siteNav.contains(event.target) && !this.menuToggle.contains(event.target)) {
                    this.closeMenu();
                }
            });

            document.addEventListener('keydown', (event) => {
                if (event.key === 'Escape' && this.siteNav.classList.contains('is-open')) {
                    this.closeMenu();
                    this.menuToggle.focus();
                }
            });
        }

        this.navLinks.forEach((link) => {
            link.addEventListener('click', () => {
                this.navLinks.forEach((item) => item.classList.toggle('active', item === link));
                this.closeMenu();
            });
        });

        if ('IntersectionObserver' in window && this.navLinks.length > 0) {
            const sectionIds = ['cutter', 'how-it-works', 'formats', 'faq'];
            const observer = new IntersectionObserver(
                (entries) => {
                    const visible = entries
                        .filter((e) => e.isIntersecting)
                        .sort((a, b) => b.intersectionRatio - a.intersectionRatio);
                    if (!visible.length) return;
                    const activeHref = `#${visible[0].target.id}`;
                    this.navLinks.forEach((link) => {
                        link.classList.toggle('active', link.getAttribute('href') === activeHref);
                    });
                },
                { rootMargin: '-25% 0px -60% 0px', threshold: [0.05, 0.25] }
            );
            sectionIds.forEach((id) => {
                const section = document.getElementById(id);
                if (section) observer.observe(section);
            });
        }
    }
}
