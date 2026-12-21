/**
 * Pure utility helpers for URL detection, timecodes, formatting, and safe DOM creation.
 */

const PLATFORM_HOSTS = {
    youtube: new Set([
        'youtube.com',
        'www.youtube.com',
        'm.youtube.com',
        'music.youtube.com',
        'youtu.be',
        'www.youtu.be',
        'youtube-nocookie.com',
        'www.youtube-nocookie.com',
    ]),
    instagram: new Set(['instagram.com', 'www.instagram.com']),
    facebook: new Set([
        'facebook.com',
        'www.facebook.com',
        'm.facebook.com',
        'web.facebook.com',
        'fb.watch',
        'www.fb.watch',
    ]),
    spotify: new Set([
        'open.spotify.com',
        'spotify.com',
        'www.spotify.com',
        'spotify.link',
    ]),
};

const YOUTUBE_ID_RE = /^[A-Za-z0-9_-]{11}$/;
const TIMESTAMP_RE = /^(?:(\d{1,3}):)?(\d{1,2}):(\d{1,2})(?:\.(\d{1,3}))?$/;

export function isSafeHttpUrl(raw) {
    if (typeof raw !== 'string' || !raw.trim()) return false;
    try {
        const parsed = new URL(raw.trim());
        return parsed.protocol === 'https:' || parsed.protocol === 'http:';
    } catch {
        return false;
    }
}

export function detectPlatform(rawUrl) {
    if (!isSafeHttpUrl(rawUrl)) return null;
    try {
        const host = new URL(rawUrl.trim()).hostname.toLowerCase().replace(/\.$/, '');
        for (const [platform, hosts] of Object.entries(PLATFORM_HOSTS)) {
            if (hosts.has(host)) return platform;
        }
    } catch {
        return null;
    }
    return null;
}

export function extractYouTubeId(rawUrl) {
    if (!isSafeHttpUrl(rawUrl)) return null;
    try {
        const parsed = new URL(rawUrl.trim());
        const host = parsed.hostname.toLowerCase().replace(/\.$/, '');
        const parts = parsed.pathname.split('/').filter(Boolean);
        let candidate = null;

        if ((host === 'youtu.be' || host === 'www.youtu.be') && parts.length >= 1) {
            candidate = parts[0];
        } else if (PLATFORM_HOSTS.youtube.has(host)) {
            if (parsed.pathname === '/watch') {
                candidate = parsed.searchParams.get('v');
            } else if (parts.length >= 2 && ['shorts', 'embed', 'live', 'v'].includes(parts[0])) {
                candidate = parts[1];
            }
        }
        return candidate && YOUTUBE_ID_RE.test(candidate) ? candidate : null;
    } catch {
        return null;
    }
}

export function parseTimestamp(raw) {
    if (raw === null || raw === undefined) return null;
    const text = String(raw).trim();
    if (!text) return null;

    if (/^\d+(?:\.\d+)?$/.test(text)) {
        const numeric = Number(text);
        if (!Number.isFinite(numeric) || numeric < 0 || numeric > 86400 * 7) {
            throw new Error('Timestamp is out of valid range.');
        }
        return Math.round(numeric * 1000) / 1000;
    }

    const match = text.match(TIMESTAMP_RE);
    if (!match) {
        throw new Error(`Invalid timecode "${text}". Use HH:MM:SS or MM:SS.`);
    }

    const hours = Number(match[1] || 0);
    const minutes = Number(match[2]);
    const seconds = Number(match[3]);
    const frac = match[4] ? Number(`0.${match[4]}`) : 0;

    if (minutes >= 60 || seconds >= 60) {
        throw new Error('Minutes and seconds must be under 60.');
    }

    return Math.round((hours * 3600 + minutes * 60 + seconds + frac) * 1000) / 1000;
}

export function formatTimestamp(seconds, includeMs = false) {
    const safe = Number.isFinite(seconds) ? Math.max(0, seconds) : 0;
    const totalMs = Math.round(safe * 1000);
    const hours = Math.floor(totalMs / 3600000);
    const minutes = Math.floor((totalMs % 3600000) / 60000);
    const secs = Math.floor((totalMs % 60000) / 1000);
    const ms = totalMs % 1000;
    const base = `${String(hours).padStart(2, '0')}:${String(minutes).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
    if (includeMs && ms > 0) {
        return `${base}.${String(ms).padStart(3, '0')}`;
    }
    return base;
}

export function formatShortTime(seconds) {
    const total = Math.max(0, Math.round(Number(seconds) || 0));
    const hours = Math.floor(total / 3600);
    const minutes = Math.floor((total % 3600) / 60);
    const secs = total % 60;
    if (hours > 0) {
        return `${hours}:${String(minutes).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
    }
    return `${minutes}:${String(secs).padStart(2, '0')}`;
}

export function formatCompactDuration(seconds) {
    if (!Number.isFinite(seconds) || seconds < 0) return '--';
    const rounded = Math.round(seconds);
    const hours = Math.floor(rounded / 3600);
    const minutes = Math.floor((rounded % 3600) / 60);
    const secs = rounded % 60;
    if (hours > 0) return `${hours}h ${minutes}m ${secs}s`;
    if (minutes > 0) return `${minutes}m ${secs}s`;
    return `${secs}s`;
}

export function formatBytes(bytes) {
    if (!Number.isFinite(bytes) || bytes <= 0) return '--';
    const units = ['B', 'KB', 'MB', 'GB'];
    let value = bytes;
    let idx = 0;
    while (value >= 1024 && idx < units.length - 1) {
        value /= 1024;
        idx += 1;
    }
    return `${value.toFixed(value >= 10 || idx === 0 ? 0 : 1)} ${units[idx]}`;
}

export function el(tag, className = '', text = '') {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== '') node.textContent = text;
    return node;
}

/**
 * Create a safe inline SVG element from trusted static path markup definitions.
 */
export function svgIcon(paths, { size = 16, className = '', viewBox = '0 0 24 24', fill = 'none' } = {}) {
    const svgNS = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(svgNS, 'svg');
    svg.setAttribute('width', String(size));
    svg.setAttribute('height', String(size));
    svg.setAttribute('viewBox', viewBox);
    svg.setAttribute('fill', fill);
    svg.setAttribute('aria-hidden', 'true');
    if (className) svg.setAttribute('class', className);
    paths.forEach(({ tag = 'path', attrs }) => {
        const shape = document.createElementNS(svgNS, tag);
        Object.entries(attrs).forEach(([k, v]) => shape.setAttribute(k, String(v)));
        svg.appendChild(shape);
    });
    return svg;
}

/**
 * Parse YouTube timestamp query params like ?t=90, ?t=1m30s, ?t=1h2m3s, ?start=30&end=75.
 */
export function parseYouTubeTimeParam(rawUrl) {
    if (!isSafeHttpUrl(rawUrl)) return { start: null, end: null };
    try {
        const parsed = new URL(rawUrl.trim());
        const parsePart = (raw) => {
            if (!raw) return null;
            if (/^\d+(?:\.\d+)?$/.test(raw)) return Math.round(Number(raw) * 1000) / 1000;
            const match = raw.match(/^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?$/i);
            if (!match || (!match[1] && !match[2] && !match[3])) return null;
            const h = Number(match[1] || 0);
            const m = Number(match[2] || 0);
            const s = Number(match[3] || 0);
            return h * 3600 + m * 60 + s;
        };
        const startRaw = parsed.searchParams.get('t') || parsed.searchParams.get('start');
        const endRaw = parsed.searchParams.get('end');
        return {
            start: parsePart(startRaw),
            end: parsePart(endRaw),
        };
    } catch {
        return { start: null, end: null };
    }
}
