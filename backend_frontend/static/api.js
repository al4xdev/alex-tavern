/* ══════════════════════════════════════════════════════════════════════
   api.js — thin fetch wrappers around the backend.
   Every wrapper throws on non-2xx so callers can show a friendly toast.
   ══════════════════════════════════════════════════════════════════════ */
// The APK loads index.html from file://, where a relative fetch has no origin
// to resolve against, so requests are addressed to the in-process server
// explicitly. Every other deployment is served by that same server and uses
// relative URLs.
const BASE_URL = window.location.protocol === 'file:' ? 'http://127.0.0.1:8889' : '';

// Access token (Task 19): fetched once from /bootstrap and returned on every
// state-changing request. A cross-origin page cannot read /bootstrap, so it
// cannot forge these headers. Safe (GET) requests need no token.
const UNSAFE_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);
let _accessTokenPromise = null;
function ensureAccessToken() {
    if (!_accessTokenPromise) {
        const pending = fetch(`${BASE_URL}/bootstrap`)
            .then((r) => (r.ok ? r.json() : null))
            .then((d) => (d && d.access_token) || null)
            .catch(() => null)
            .then((token) => {
                // Only a real token may be cached. Caching a failure would
                // pin every later unsafe request to an empty header and a
                // permanent 403 — which is what a page load racing the server
                // start (Android boot, /plugins/restart) would otherwise do.
                if (!token && _accessTokenPromise === pending) _accessTokenPromise = null;
                return token;
            });
        _accessTokenPromise = pending;
    }
    return _accessTokenPromise;
}
async function withAccessToken(options = {}) {
    const method = (options.method || 'GET').toUpperCase();
    if (!UNSAFE_METHODS.has(method)) return options;
    const token = await ensureAccessToken();
    return { ...options, headers: { ...(options.headers || {}), 'X-Tavern-Token': token || '' } };
}

export async function apiFetch(url, options = {}) {
    // Never attach the control-plane token to an arbitrary origin or redirect.
    if (typeof url !== 'string' || !url.startsWith('/') || url.startsWith('//')
        || /[\\\\\s\x00-\x1f\x7f]/.test(url)) {
        throw new Error('API requests require a local absolute path');
    }
    const fullUrl = `${BASE_URL}${url}`;
    options = { ...options, redirect: 'error' };
    const prepared = await withAccessToken(options);
    let res = await fetch(fullUrl, prepared);
    if (res.status === 403 && UNSAFE_METHODS.has((options.method || 'GET').toUpperCase())) {
        // The server process may have restarted (e.g. /plugins/restart), which
        // rotates the per-process token. Refresh it once and retry.
        _accessTokenPromise = null;
        const retried = await withAccessToken(options);
        res = await fetch(fullUrl, retried);
    }
    let data = null;
    try {
        data = await res.json();
    } catch {
        data = null;
    }
    if (!res.ok) {
        const detail = (data && (data.detail || data.error || data.reason)) || `HTTP ${res.status}`;
        const err = new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
        err.status = res.status;
        err.code = data?.error;
        err.phase = data?.phase;
        err.operation = data?.operation;
        err.operationId = data?.operation_id;
        err.committed = data?.committed === true;
        throw err;
    }
    return data;
}

// Failed suggestion presentation retains the generator's result on the server.
// Clicking the same action again reads that result rather than generating another.
const pendingSuggestions = new Map();
async function presentedSuggestion(sessionId, operation, generate) {
    const key = `${sessionId}/${operation}`;
    const pending = pendingSuggestions.get(key);
    try {
        const result = pending
            ? await apiFetch(`/session/${sessionId}/presentation/${operation}?operation_id=${encodeURIComponent(pending)}`)
            : await generate();
        pendingSuggestions.delete(key);
        return result;
    } catch (error) {
        if (error.phase === 'output' && error.operationId) {
            pendingSuggestions.set(key, error.operationId);
        } else if (error.code === 'presentation_unavailable') {
            pendingSuggestions.delete(key);
        }
        throw error;
    }
}

async function compactStream(sessionId, onProgress = () => {}, signal = null) {
    const token = await ensureAccessToken();
    const res = await fetch(`${BASE_URL}/session/${sessionId}/compact`, {
        method: 'POST',
        headers: { Accept: 'text/event-stream', 'X-Tavern-Token': token || '' },
        signal,
    });
    if (!res.ok) {
        let detail = `HTTP ${res.status}`;
        try {
            const data = await res.json();
            detail = data.detail || data.error || detail;
        } catch { /* preserve the status detail */ }
        throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
    }
    if (!res.body) throw new Error('Compaction progress stream is unavailable');

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    let lastSequence = 0;
    let terminal = null;
    let terminalCount = 0;

    function consume(frame) {
        if (!frame.trim() || frame.trimStart().startsWith(':')) return;
        const dataLines = frame
            .split('\n')
            .filter((line) => line.startsWith('data:'))
            .map((line) => line.slice(5).trimStart());
        if (!dataLines.length) return;
        const event = JSON.parse(dataLines.join('\n'));
        if (!Number.isInteger(event.sequence) || event.sequence <= lastSequence) {
            throw new Error('Compaction progress sequence is invalid');
        }
        lastSequence = event.sequence;
        onProgress(event);
        if (['completed', 'skipped', 'failed'].includes(event.stage)) {
            terminalCount += 1;
            if (terminalCount > 1) {
                throw new Error('Compaction stream has multiple terminal events');
            }
            terminal = event;
        }
    }

    while (true) {
        const { value, done } = await reader.read();
        buffer += decoder.decode(value || new Uint8Array(), { stream: !done });
        const frames = buffer.split(/\r?\n\r?\n/);
        buffer = frames.pop() || '';
        frames.forEach(consume);
        if (done) break;
    }
    if (buffer.trim()) consume(buffer);
    if (!terminal) throw new Error('Compaction stream ended without a terminal event');
    if (terminal.stage === 'failed') {
        throw new Error(terminal.error_type || 'Compaction failed');
    }
    return terminal.result;
}

function readerFields(value, keys, path) {
    if (!value || typeof value !== 'object' || Array.isArray(value)
        || Object.keys(value).length !== keys.length
        || keys.some((key) => !Object.hasOwn(value, key))) {
        throw new Error(`Invalid reader DTO: ${path}`);
    }
}

function readerText(value, path, { nullable = false, nonblank = false } = {}) {
    if (nullable && value === null) return;
    if (typeof value !== 'string' || (nonblank && !value.trim())) {
        throw new Error(`Invalid reader DTO: ${path}`);
    }
}

function readerList(value, path) {
    if (!Array.isArray(value)) throw new Error(`Invalid reader DTO: ${path}`);
}

export function validateReaderState(dto) {
    // Canonical setup/debug state is a different transport, never a fallback.
    readerFields(dto, ['session_id', 'viewer', 'actors', 'pendingDecisions', 'revision',
        'scene', 'history', 'tags', 'events', 'canUndo', 'compactionDepth'], 'state');
    readerText(dto.session_id, 'session_id', { nonblank: true });
    readerFields(dto.viewer, ['routingId', 'label'], 'viewer');
    for (const key of ['routingId', 'label']) readerText(dto.viewer[key], `viewer.${key}`, { nonblank: true });
    if (!Number.isInteger(dto.revision) || dto.revision < 0 || typeof dto.canUndo !== 'boolean'
        || !Number.isInteger(dto.compactionDepth) || dto.compactionDepth < 0) {
        throw new Error('Invalid reader DTO: counters');
    }
    for (const key of ['actors', 'pendingDecisions', 'history', 'tags', 'events']) readerList(dto[key], key);
    const actorIds = new Set();
    for (const actor of dto.actors) {
        readerFields(actor, ['routingId', 'label'], 'actor');
        for (const key of ['routingId', 'label']) readerText(actor[key], `actor.${key}`, { nonblank: true });
        if (actorIds.has(actor.routingId)) throw new Error('Invalid reader DTO: duplicate actor');
        actorIds.add(actor.routingId);
    }
    readerFields(dto.scene, ['location', 'time_of_day', 'present_characters', 'positions', 'zones'], 'scene');
    readerText(dto.scene.location, 'location');
    readerText(dto.scene.time_of_day, 'time_of_day');
    readerList(dto.scene.present_characters, 'present_characters');
    for (const label of dto.scene.present_characters) readerText(label, 'present label');
    for (const key of ['positions', 'zones']) {
        if (!dto.scene[key] || typeof dto.scene[key] !== 'object' || Array.isArray(dto.scene[key])) {
            throw new Error(`Invalid reader DTO: scene.${key}`);
        }
    }
    for (const zone of Object.values(dto.scene.positions)) readerText(zone, 'position');
    for (const zones of Object.values(dto.scene.zones)) {
        readerList(zones, 'zones');
        for (const zone of zones) readerText(zone, 'zone');
    }
    const decisions = new Set();
    for (const question of dto.pendingDecisions) {
        readerFields(question, ['respondingTo', 'question', 'sourceRefs'], 'pending decision');
        readerText(question.respondingTo, 'respondingTo', { nonblank: true });
        readerText(question.question, 'question', { nonblank: true });
        if (decisions.has(question.respondingTo)) throw new Error('Invalid reader DTO: duplicate decision');
        decisions.add(question.respondingTo);
        readerList(question.sourceRefs, 'sourceRefs');
        for (const source of question.sourceRefs) readerText(source, 'sourceRef', { nonblank: true });
    }
    for (const record of dto.history) {
        readerFields(record, ['turn_number', 'speaker', 'speakerRoutingId', 'content', 'content_type',
            'audience', 'audience_origin', 'input_transformed'], 'history record');
        readerText(record.speaker, 'speaker', { nonblank: true });
        readerText(record.speakerRoutingId, 'speakerRoutingId', { nullable: true, nonblank: true });
        readerText(record.content, 'content');
        if (!['speech', 'thought', 'action', 'narration'].includes(record.content_type)
            || !Number.isInteger(record.turn_number) || record.turn_number < 0
            || typeof record.input_transformed !== 'boolean') throw new Error('Invalid reader DTO: history type');
        if (record.audience !== null) {
            readerList(record.audience, 'audience');
            for (const label of record.audience) readerText(label, 'audience label');
        }
        readerText(record.audience_origin, 'audience_origin', { nullable: true });
        if (record.speakerRoutingId === null && record.speaker !== 'Narrator') {
            throw new Error('Invalid reader DTO: narrator routing');
        }
    }
    for (const tag of dto.tags) {
        readerFields(tag, ['entityKey', 'dimension', 'value', 'knowledgeKind', 'sourceReference'], 'tag');
        for (const key of ['entityKey', 'dimension', 'value', 'sourceReference']) readerText(tag[key], `tag.${key}`, { nonblank: true });
        if (tag.knowledgeKind !== 'observation') throw new Error('Invalid reader DTO: tag knowledge');
    }
    for (const event of dto.events) {
        readerFields(event, ['occurrenceKey', 'sourceReference', 'sourceFront', 'eventKind', 'content', 'audienceNames', 'turn_number'], 'event');
        for (const key of ['occurrenceKey', 'sourceReference']) readerText(event[key], key, { nonblank: true });
        readerText(event.sourceFront, 'sourceFront', { nullable: true });
        readerText(event.content, 'event content');
        if (!['observation', 'audible_speech', 'identity_claim', 'physical_outcome', 'scene_change'].includes(event.eventKind)
            || !Number.isInteger(event.turn_number) || event.turn_number < 0) throw new Error('Invalid reader DTO: event type');
        readerList(event.audienceNames, 'audienceNames');
        for (const label of event.audienceNames) readerText(label, 'audience name');
    }
    return dto;
}

export function readerActorIndex(dto) {
    validateReaderState(dto);
    return Object.fromEntries(dto.actors.map((actor) => [actor.routingId, { ...actor }]));
}

export function explicitDecisionId(questions, selectedId) {
    if (!selectedId) return undefined;
    if (!questions.some((question) => question.respondingTo === selectedId)) {
        throw new Error('The selected question is no longer pending');
    }
    return selectedId;
}

export const api = {
    getConfig() {
        return apiFetch('/config');
    },

    saveConfig(config) {
        return apiFetch('/config', {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(config),
        });
    },

    getBuiltinScenario(name = '') {
        const url = name ? `/scenario-defaults?name=${encodeURIComponent(name)}` : '/scenario-defaults';
        return apiFetch(url);
    },

    startSession(config) {
        return apiFetch('/session/start', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(config),
        });
    },

    turn(sessionId, payload, signal = null) {
        const opts = {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        };
        if (signal) opts.signal = signal;
        return apiFetch(`/session/${sessionId}/turn`, opts);
    },

    getCommands() {
        return apiFetch('/commands');
    },

    executeCommand(sessionId, command, payload) {
        return apiFetch(`/session/${sessionId}/commands/${encodeURIComponent(command)}`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
    },

    listPresets() {
        return apiFetch('/presets');
    },

    getPreset(name) {
        return apiFetch(`/presets/${encodeURIComponent(name)}`);
    },

    savePreset(name, value) {
        return apiFetch(`/presets/${encodeURIComponent(name)}`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(value),
        });
    },

    deletePreset(name, revision) {
        return apiFetch(`/presets/${encodeURIComponent(name)}?expected_revision=${revision}`, {
            method: 'DELETE',
        });
    },

    async getState(sessionId) {
        return validateReaderState(await apiFetch(`/session/${sessionId}/state`));
    },

    async getReaderAvatars(sessionId) {
        const data = await apiFetch(`/session/${sessionId}/avatars`);
        readerFields(data, ['avatars'], 'avatars');
        readerList(data.avatars, 'avatars');
        for (const avatar of data.avatars) {
            readerFields(avatar, ['routingId', 'url'], 'avatar');
            readerText(avatar.routingId, 'avatar routingId', { nonblank: true });
            readerText(avatar.url, 'avatar url', { nonblank: true });
            if (avatar.url !== `/session/${sessionId}/avatars/${encodeURIComponent(avatar.routingId)}`) {
                throw new Error('Invalid reader avatar URL');
            }
        }
        return data.avatars;
    },

    getSetupState(sessionId) {
        return apiFetch(`/session/${sessionId}/setup`);
    },

    updateSessionSetup(sessionId, payload) {
        return apiFetch(`/session/${sessionId}/setup`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
    },

    undo(sessionId) {
        return apiFetch(`/session/${sessionId}/undo`, { method: 'POST' });
    },

    suggest(sessionId) {
        return presentedSuggestion(sessionId, 'suggestions',
            () => apiFetch(`/session/${sessionId}/suggest`, { method: 'POST' }));
    },

    suggestOpenings(sessionId) {
        return presentedSuggestion(sessionId, 'opening-suggestions',
            () => apiFetch(`/session/${sessionId}/opening-suggestions`, { method: 'POST' }));
    },
    retryPresentation(sessionId, operation, operationId) {
        return apiFetch(`/session/${sessionId}/presentation/${operation}?operation_id=${encodeURIComponent(operationId)}`);
    },

    compact(sessionId, onProgress = () => {}, signal = null) {
        return compactStream(sessionId, onProgress, signal);
    },

    restoreCompaction(sessionId) {
        return apiFetch(`/session/${sessionId}/restore_compaction`, { method: 'POST' });
    },

    setPresence(sessionId, presentCharacters, expectedRevision) {
        return apiFetch(`/session/${sessionId}/presence`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                present_characters: presentCharacters,
                expected_revision: expectedRevision,
            }),
        });
    },

    undoPresence(sessionId) {
        return apiFetch(`/session/${sessionId}/presence/undo`, { method: 'POST' });
    },

    getDebugLog(sessionId) {
        return apiFetch(`/session/${sessionId}/debug_log`);
    },

    listSessions() {
        return apiFetch('/sessions');
    },

    forkSession(sessionId) {
        return apiFetch(`/session/${sessionId}/fork`, { method: 'POST' });
    },

    deleteSession(sessionId) {
        return apiFetch(`/session/${sessionId}`, { method: 'DELETE' });
    },

    listScenarios() {
        return apiFetch('/scenarios');
    },

    getScenario(name) {
        return apiFetch(`/scenarios/${name}`);
    },

    saveScenario(name, cfg) {
        return apiFetch(`/scenarios/${name}`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(cfg),
        });
    },

    deleteScenario(name) {
        return apiFetch(`/scenarios/${name}`, { method: 'DELETE' });
    },

    getVersion() {
        return apiFetch('/version');
    },

    getPlugins() {
        return apiFetch('/plugins');
    },

    getPluginCatalog() {
        return apiFetch('/plugins/catalog');
    },

    installPlugin(zipPath) {
        return apiFetch('/plugins/install', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ zip_path: zipPath }),
        });
    },

    installPluginFile(file) {
        return apiFetch('/plugins/install-upload', {
            method: 'POST',
            headers: { 'Content-Type': 'application/zip' },
            body: file,
        });
    },

    inspectPluginFile(file) {
        return apiFetch('/plugins/inspect-upload', {
            method: 'POST',
            headers: { 'Content-Type': 'application/zip' },
            body: file,
        });
    },

    installCuratedPlugin(pluginId, version = null) {
        const query = version ? `?version=${encodeURIComponent(version)}` : '';
        return apiFetch(`/plugins/catalog/${encodeURIComponent(pluginId)}/install${query}`, {
            method: 'POST',
        });
    },

    updateCuratedPlugin(pluginId, version, sha256) {
        return apiFetch(`/plugins/catalog/${encodeURIComponent(pluginId)}/update`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ version, sha256 }),
        });
    },

    activatePlugin(pluginId, selection = {}) {
        return apiFetch(`/plugins/${encodeURIComponent(pluginId)}/activate`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(selection),
        });
    },

    deactivatePlugin(pluginId) {
        return apiFetch(`/plugins/${encodeURIComponent(pluginId)}/deactivate`, { method: 'POST' });
    },

    restartPlugins() {
        return apiFetch('/plugins/restart', { method: 'POST' });
    },

    uninstallPlugin(pluginId, version, sha256) {
        const id = encodeURIComponent(pluginId);
        const selectedVersion = encodeURIComponent(version);
        const selectedHash = encodeURIComponent(sha256);
        return apiFetch(`/plugins/${id}/installations/${selectedVersion}/${selectedHash}`, {
            method: 'DELETE',
        });
    },

    getPluginEvents() {
        return apiFetch('/plugins/events');
    },

    getPluginConfig(pluginId) {
        return apiFetch(`/plugins/${encodeURIComponent(pluginId)}/config`);
    },

    putPluginConfig(pluginId, config) {
        return apiFetch(`/plugins/${encodeURIComponent(pluginId)}/config`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(config),
        });
    },

    listExperiences() {
        return apiFetch('/experiences');
    },

    activateExperience(experienceId) {
        return apiFetch(`/experiences/${encodeURIComponent(experienceId)}/activate`, {
            method: 'POST',
        });
    },
};
