/**
 * API client wrapper for the RP Cut / Universal Downloader backend.
 */

async function readJsonResponse(response) {
    let payload = {};
    try {
        payload = await response.json();
    } catch {
        payload = {};
    }
    if (!response.ok) {
        const message = payload.error || `Request failed (HTTP ${response.status})`;
        const error = new Error(message);
        error.status = response.status;
        throw error;
    }
    return payload;
}

export async function fetchHealth() {
    const response = await fetch('/api/health', { cache: 'no-store' });
    return readJsonResponse(response);
}

export async function fetchMediaInfo(url) {
    const response = await fetch('/api/info', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url }),
    });
    return readJsonResponse(response);
}

export async function createDownloadJob(payload) {
    const response = await fetch('/api/download_job', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
    });
    return readJsonResponse(response);
}

export async function fetchJobStatus(jobId) {
    const response = await fetch(`/api/status/${encodeURIComponent(jobId)}`, {
        cache: 'no-store',
    });
    return readJsonResponse(response);
}

export function getDownloadUrl(jobId) {
    return `/api/file/${encodeURIComponent(jobId)}`;
}

export async function fetchTranscript({ url, lang, auto }) {
    const body = { url, lang };
    if (typeof auto === 'boolean') body.auto = auto;
    const response = await fetch('/api/subtitles/transcript', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
    });
    return readJsonResponse(response);
}

export async function downloadSubtitleBlob({ url, lang, format, auto }) {
    const body = { url, lang, format };
    if (typeof auto === 'boolean') body.auto = auto;
    const response = await fetch('/api/subtitles/download', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
    });
    if (!response.ok) {
        await readJsonResponse(response);
    }
    const blob = await response.blob();
    const disposition = response.headers.get('Content-Disposition') || '';
    const match = disposition.match(/filename\*=UTF-8''([^;]+)/i) || disposition.match(/filename="([^"]+)"/i);
    const filename = match ? decodeURIComponent(match[1]) : `subtitles_${lang}.${format}`;
    return { blob, filename };
}

export async function fetchTimelinePreview(url) {
    const response = await fetch('/api/timeline_preview', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url }),
    });
    return readJsonResponse(response);
}
