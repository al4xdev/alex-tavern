/* ══════════════════════════════════════════════════════════════════════
   composer.js — the player's input surface and the turn it produces.

   Everything the player touches to act: the three fields, whisper and force
   speaker, the suggestion strip, the narrator-hint popup, the action popup,
   the mobile swipe gestures, and the three entry points that reach the
   backend — send, skip and undo.

   It owns no session state of its own; `state` is the app's, passed in at
   init. The two turn paths (send and skip) differ only in their payload and
   in whether an echo bubble exists, so what happens to a turn RESULT lives in
   one place: applyTurnResult.
   ══════════════════════════════════════════════════════════════════════ */

import { el } from './dom.js';
import { api, explicitDecisionId } from './api.js';
import * as Compaction from './compaction-ui.js';
import * as DebugDrawer from './debug-drawer.js';
import { PluginRuntime } from './plugin-runtime.js';
import { SlashCommands } from './slash-commands.js';
import {
    addMessage,
    buildPlayerEcho,
    scrollToBottom,
} from './transcript.js';
import { bindTranslation, t, translateDocument } from './i18n.js';

const inputArea = el('input-area');
const inputExpandBtn = el('input-expand-btn');
const inputSpeech = el('input-speech');
const inputThought = el('input-thought');
const inputAction = el('input-action');
const inputFieldsContainer = el('input-fields-container');
const optionsPanel = el('options-panel');
const sendBtn = el('send-btn');
const stopBtn = el('stop-btn');
const retryBanner = el('retry-banner');
const retryBannerBtn = el('retry-banner-btn');
const actionPopup = el('action-popup');
const actionPopupSecondary = el('action-popup-secondary');
const actionUndoBtn = el('action-undo-btn');
const actionRetryBtn = el('action-retry-btn');
const actionSkipBtn = el('action-skip-btn');
const actionExpandMoreBtn = el('action-expand-more-btn');
const actionSuggestBtn = el('action-suggest-btn');
const actionHintBtn = el('action-hint-btn');
const forceSpeakerSelect = el('force-speaker-select');
const pendingQuestionPanel = el('pending-question-panel');
const pendingQuestionSelect = el('pending-question-select');
const pendingQuestionSources = el('pending-question-sources');
const whisperBtn = el('action-whisper-btn');
const whisperPopup = el('whisper-popup');
const hintOverlay = el('hint-overlay');
const hintTextarea = el('hint-textarea');
const hintSendBtn = el('hint-send-btn');
const hintCloseBtn = el('hint-close-btn');

const LONG_PRESS_MS = 600;
const SWIPE_AXIS_LOCK_PX = 10;
const SWIPE_VERTICAL_PX = 30;
const SWIPE_DAMPEN = 0.4;
const SWIPE_RESET_MS = 300;

let state = null;
let deps = null;
let isCompactLayout = () => false;
let longPressTimer = null;
let autoSkipOnHintClose = false;
let touchStartX = 0;
let touchStartY = 0;
let isSwipingX = false;
let isSwipingY = false;

/**
 * @param {object} options
 * @param {object} options.state the shared app state
 * @param {() => boolean} options.isCompactLayout
 * @param {(message: string, type?: string, ms?: number) => void} options.notify
 * @param {(on: boolean, opts?: object) => void} options.setLoading
 * @param {(gameState: object) => void} options.ingestState
 * @param {(scene: object, changedKeys?: string[]) => void} options.renderScene
 */
export function init(options) {
    state = options.state;
    deps = options;
    isCompactLayout = options.isCompactLayout;
    wireEvents();
}

export function expandMobileInput({ focus = true } = {}) {
    if (!state.sessionId) return;
    inputArea.classList.remove('collapsed');
    scrollToBottom(true);
    // Opening the bar while a suggestion load is still in flight: tell the
    // player the suggestions are on their way, not lost.
    if (state.suggestionsLoading) deps.notify(t('suggestion.stillLoading'), 'info', 2500);
    if (focus && isCompactLayout()) {
        requestAnimationFrame(() => inputSpeech.focus({ preventScroll: true }));
    }
}

/* ── Action popup (undo / retry / force-speaker / suggest) ────────────── */
export function updateActionPopup() {
    if (actionUndoBtn) actionUndoBtn.style.display = state.canUndo ? '' : 'none';
    if (actionRetryBtn) actionRetryBtn.style.display = state.lastTurnFailed ? '' : 'none';
    const hasSession = !!state.sessionId;
    if (actionSkipBtn) actionSkipBtn.style.display = hasSession ? '' : 'none';
    if (forceSpeakerSelect) forceSpeakerSelect.style.display = hasSession ? '' : 'none';
    if (whisperBtn) whisperBtn.style.display = hasSession ? '' : 'none';
    if (actionSuggestBtn) actionSuggestBtn.style.display = hasSession ? '' : 'none';
    if (actionHintBtn) actionHintBtn.style.display = hasSession ? '' : 'none';
    Compaction.setAvailable(hasSession, state.compactionDepth > 0);
    // Hide the popup entirely when there's nothing to show — prevents
    // an empty bordered box (tiny black dot) from appearing on hover/long-press.
    if (actionPopup) {
        actionPopup.style.display = (state.canUndo || state.lastTurnFailed || hasSession) ? '' : 'none';
    }
    // Persistent, visible retry affordance mirrors the same failure flag as
    // the hidden popup entry, so it appears and clears together with it.
    if (retryBanner) retryBanner.hidden = !state.lastTurnFailed;
    updateExpandPill();
}

export function hideActionPopup() {
    if (actionPopup) actionPopup.classList.remove('visible');
    if (actionPopupSecondary) actionPopupSecondary.classList.remove('open');
    if (actionExpandMoreBtn) actionExpandMoreBtn.classList.remove('active');
}

export function updateSpeechPlaceholder() {
    inputSpeech.placeholder = t(
        state.sessionId && !state.playerHasSpoken
            ? 'input.speechObserver'
            : 'input.speech'
    );
}

/* ── Move suggestions ─────────────────────────────────────────────────── */
/* The pill doubles as a status line for everything folded inside the
   collapsed bar, by priority: a failed turn, ready suggestions, a suggestion
   load still in flight, or the plain write invitation. */
export function updateExpandPill() {
    const label = inputExpandBtn && inputExpandBtn.querySelector('.input-expand-label');
    if (!label) return;
    let key = 'input.expand';
    if (retryBanner && !retryBanner.hidden) key = 'input.expandRetry';
    else if (optionsPanel.classList.contains('active')) key = 'input.expandSuggestions';
    else if (state.suggestionsLoading) key = 'input.expandSuggestionsLoading';
    bindTranslation(label, key);
}

export function setSuggestionsLoading(on) {
    state.suggestionsLoading = !!on;
    updateExpandPill();
}

export function clearSuggestions() {
    optionsPanel.innerHTML = '';
    optionsPanel.classList.remove('active');
    updateExpandPill();
}

export function renderSuggestions(suggestions) {
    optionsPanel.innerHTML = '';
    if (!suggestions || suggestions.length === 0) {
        optionsPanel.classList.remove('active');
        updateExpandPill();
        return;
    }
    optionsPanel.classList.add('active');
    updateExpandPill();

    suggestions.forEach((s, i) => {
        const btn = document.createElement('button');
        btn.className = 'option-btn';
        btn.style.animationDelay = `${i * 0.06}s`;

        const label = document.createElement('span');
        label.className = 'opt-label';
        if (s.speech) label.textContent = s.speech;
        else bindTranslation(label, 'suggestion.fallback', { number: i + 1 });
        btn.appendChild(label);

        if (s.thought) {
            const thought = document.createElement('span');
            thought.className = 'opt-desc';
            thought.textContent = `💭 ${s.thought}`;
            btn.appendChild(thought);
        }

        if (s.action) {
            const desc = document.createElement('span');
            desc.className = 'opt-desc';
            desc.textContent = `🎬 ${s.action}`;
            btn.appendChild(desc);
        }
        // Fills all three boxes — does not send on its own, the player confirms on Send.
        btn.addEventListener('click', () => {
            inputSpeech.value = s.speech || '';
            inputThought.value = s.thought || '';
            inputAction.value = s.action || '';
            clearSuggestions();
            if (!isCompactLayout()) inputSpeech.focus();
            else expandMobileInput({ focus: false }); // the filled fields must be visible
        });
        optionsPanel.appendChild(btn);
    });
}

export async function suggestForMe() {
    if (!state.sessionId) return;
    hideActionPopup();
    deps.setLoading(true);
    setSuggestionsLoading(true);
    try {
        const data = await api.suggest(state.sessionId);
        setSuggestionsLoading(false);
        renderSuggestions(data.suggestions);
        deps.notify(t('suggestion.ready'), 'success', 2500);
        // The player asked for these — make sure the bar shows them.
        if (isCompactLayout()) expandMobileInput({ focus: false });
    } catch (err) {
        deps.notify(t('suggestion.error', { error: err.message }), 'error');
    } finally {
        setSuggestionsLoading(false);
        deps.setLoading(false);
    }
}

/* ── Narrator hint popup ──────────────────────────────────────────────── */
export function openHintPopup() {
    hideActionPopup();
    hintOverlay.classList.add('active');
    hintTextarea.value = state.storyEvent || '';
    hintTextarea.focus();
    refreshHintSendLabel();
}

// Opened by the swipe gesture, this button also runs a continuation — several
// beats of story, not just a queued event. It has to say so, or the gesture
// silently starts a burst the player never asked for.
function refreshHintSendLabel() {
    if (!hintSendBtn) return;
    bindTranslation(hintSendBtn, autoSkipOnHintClose ? 'hint.sendAndContinue' : 'hint.send');
}

function closeHintPopup() {
    hintOverlay.classList.remove('active');
    autoSkipOnHintClose = false; // Reset if closed via X or click outside
    refreshHintSendLabel();
}

function sendHint() {
    const text = hintTextarea.value.trim();
    state.storyEvent = text;
    
    const shouldSkip = autoSkipOnHintClose;
    closeHintPopup(); // This resets the flag, so we checked it first

    if (text) {
        deps.notify(t('hint.queued'), 'info', 2500);
    }
    
    if (shouldSkip && state.sessionId) {
        skipTurn();
    }
}

/* ── Routing and whisper controls ─────────────────────────────────────── */
export function populateForceSpeakerOptions() {
    if (!forceSpeakerSelect) return;
    const current = forceSpeakerSelect.value;
    forceSpeakerSelect.innerHTML = '<option value="" data-i18n="action.automatic"></option>';
    translateDocument(forceSpeakerSelect);
    for (const cid of state.order) {
        const ch = state.actors[cid];
        if (!ch) continue;
        const opt = document.createElement('option');
        opt.value = cid;
        opt.textContent = ch.label;
        forceSpeakerSelect.appendChild(opt);
    }
    const narratorOpt = document.createElement('option');
    narratorOpt.value = 'Narrator';
    narratorOpt.textContent = `🎭 ${t('input.narrator')}`;
    forceSpeakerSelect.appendChild(narratorOpt);
    if ([...forceSpeakerSelect.options].some((o) => o.value === current)) {
        forceSpeakerSelect.value = current;
    }
    populateWhisperOptions();
}

/* ── Whisper (audience) control — Task 30 ─────────────────────────────── */

function populateWhisperOptions() {
    if (!whisperPopup) return;
    const previous = new Set(getWhisperAudience());
    whisperPopup.innerHTML = '';
    const title = bindTranslation(document.createElement('div'), 'action.whisperHeading');
    title.className = 'whisper-popup-title';
    whisperPopup.appendChild(title);
    for (const cid of state.order) {
        if (cid === state.controlledId) continue;
        const ch = state.actors[cid];
        if (!ch) continue;
        const label = document.createElement('label');
        label.className = 'whisper-option';
        const box = document.createElement('input');
        box.type = 'checkbox';
        box.value = cid;
        box.checked = previous.has(cid);
        box.addEventListener('change', updateWhisperButton);
        label.appendChild(box);
        label.appendChild(document.createTextNode(` ${ch.label}`));
        whisperPopup.appendChild(label);
    }
    updateWhisperButton();
}

function getWhisperAudience() {
    if (!whisperPopup) return [];
    return [...whisperPopup.querySelectorAll('input:checked')].map((box) => box.value);
}

function clearWhisperSelection() {
    if (!whisperPopup) return;
    for (const box of whisperPopup.querySelectorAll('input:checked')) box.checked = false;
    whisperPopup.hidden = true;
    updateWhisperButton();
}

function updateWhisperButton() {
    if (!whisperBtn) return;
    const count = getWhisperAudience().length;
    whisperBtn.classList.toggle('whisper-active', count > 0);
    whisperBtn.textContent = count > 0 ? `🤫${count}` : '🤫';
}

export function whisperNamesFor(ids) {
    return (ids || [])
        .map((cid) => state.actors[cid]?.label)
        .filter((label) => typeof label === 'string')
        .join(', ');
}

if (whisperBtn) {
    whisperBtn.addEventListener('click', () => {
        whisperPopup.hidden = !whisperPopup.hidden;
    });
}


export async function applyTurnResult(data, { echo = true } = {}) {
    // A successful POST is already committed. A failed reader refresh must only
    // retry presentation, never execute the move a second time.
    state.selectedRespondingTo = '';
    try {
        if (!await Compaction.reconcileAutomatic(data)) await deps.reloadView();
    } catch (error) {
        error.phase = 'output';
        error.committed = true;
        throw error;
    }
    state.lastEchoMessage = null;
    if (state.debug) DebugDrawer.refreshDebugLog();

    if (echo) {
        inputSpeech.value = '';
        inputThought.value = '';
        inputAction.value = '';
        clearWhisperSelection();
        if (!isCompactLayout()) inputSpeech.focus();
    }
    state.storyEvent = '';
    state.presentationRetry = null;
    state.lastTurnFailed = false;
    updateActionPopup();
}

export function renderPendingDecisions({ preserveSelection = false } = {}) {
    const selected = preserveSelection ? state.selectedRespondingTo : '';
    pendingQuestionSelect.innerHTML = '';
    const empty = document.createElement('option');
    empty.value = '';
    bindTranslation(empty, 'reader.unrelatedInput');
    pendingQuestionSelect.appendChild(empty);
    for (const question of state.pendingDecisions) {
        const option = document.createElement('option');
        option.value = question.respondingTo;
        option.textContent = question.question;
        pendingQuestionSelect.appendChild(option);
    }
    state.selectedRespondingTo = state.pendingDecisions.some((question) => question.respondingTo === selected)
        ? selected : '';
    pendingQuestionSelect.value = state.selectedRespondingTo;
    pendingQuestionPanel.hidden = state.pendingDecisions.length === 0;
    updatePendingQuestionSources();
}

function updatePendingQuestionSources() {
    const question = state.pendingDecisions.find((item) => item.respondingTo === state.selectedRespondingTo);
    pendingQuestionSources.textContent = question?.sourceRefs.length
        ? `${t('reader.sources')}: ${question.sourceRefs.join(' · ')}` : '';
}

pendingQuestionSelect.addEventListener('change', () => {
    state.selectedRespondingTo = pendingQuestionSelect.value;
    updatePendingQuestionSources();
});

export async function skipTurn() {
    if (!state.sessionId) return;
    if (presentationPending()) return retryTurn();
    state.lastInputs = { skip: true, storyEvent: state.storyEvent || '',
        forceSpeaker: forceSpeakerSelect.value, respondingTo: '' };
    hideActionPopup();
    deps.setLoading(true, { multiStep: true });  // only a continuation runs several beats
    clearSuggestions();
    state.lastTurnFailed = false;
    updateActionPopup();

    if (isCompactLayout()) {
        inputArea.classList.add('collapsed');
        const activeEl = document.activeElement;
        if (activeEl === inputSpeech || activeEl === inputThought || activeEl === inputAction) {
            activeEl.blur();
        }
    }

    const ac = new AbortController();
    state.abortController = ac;

    try {
        let payload = {
            speech: '',
            thought: '',
            action: '',
            skip: true,
            event: state.storyEvent || undefined,
            // Single source of truth is the select control; a dead
            // state.forceSpeaker read here silently dropped the force on
            // every skip turn (Task 28 regression).
            force_speaker: (forceSpeakerSelect ? forceSpeakerSelect.value : '') || undefined,
        };
        payload = await PluginRuntime.runHook('turn.input', payload, { state });
        let data = await api.turn(state.sessionId, payload, ac.signal);
        data = await PluginRuntime.runHook('turn.output', data, { state });

        await applyTurnResult(data, { echo: false });
    } catch (err) {
        rememberPresentationFailure(err, false);
        if (err.name === 'AbortError') {
            deps.notify(t('turn.stopped'), 'info', 2500);
            state.lastTurnFailed = false;
        } else {
            state.lastTurnFailed = true;
            const message = presentationPending()
                ? t('turn.presentationFailed', { error: err.message })
                : t('turn.failed', { error: err.message });
            deps.notify(message, 'error', 6000);
        }
        updateActionPopup();
    } finally {
        state.abortController = null;
        deps.setLoading(false);
    }
}

export async function undoLastTurn() {
    if (!state.sessionId || !state.canUndo) return;
    hideActionPopup();
    deps.setLoading(true);
    try {
        const data = await api.undo(state.sessionId);
        if (!data.undone) { deps.notify(t('turn.noneToUndo'), 'info', 2500); deps.setLoading(false); return; }

        await deps.reloadView();
        state.lastTurnFailed = false;
        state.presentationRetry = null;
        updateActionPopup();

        // Restore last player inputs so they can edit and resend
        if (state.lastInputs) {
            inputSpeech.value = state.lastInputs.speech || '';
            inputThought.value = state.lastInputs.thought || '';
            inputAction.value = state.lastInputs.action || '';
            if (forceSpeakerSelect) forceSpeakerSelect.value = state.lastInputs.forceSpeaker || '';
            state.storyEvent = state.lastInputs.storyEvent || '';
            if (!isCompactLayout()) inputSpeech.focus();
        }

        deps.notify(t('turn.undone'), 'success', 2000);
    } catch (err) {
        deps.notify(t('turn.undoError', { error: err.message }), 'error');
    } finally {
        deps.setLoading(false);
    }
}

function presentationPending() {
    return state.presentationRetry?.sessionId === state.sessionId;
}

function rememberPresentationFailure(error, echo = true) {
    if (error.phase === 'output' && error.committed) {
        state.presentationRetry = {
            sessionId: state.sessionId,
            operationId: error.operationId,
            echo,
        };
        state.canUndo = true;
    }
}

export async function retryTurn() {
    hideActionPopup();
    if (presentationPending()) {
        deps.setLoading(true);
        try {
            const pending = state.presentationRetry;
            if (pending.operationId) {
                let data = await api.retryPresentation(state.sessionId, 'turn', pending.operationId);
                data = await PluginRuntime.runHook('turn.output', data, { state });
                await applyTurnResult(data, { echo: pending.echo });
            } else {
                // Recovery payload was superseded or could not be written.
                // Reload only; this branch must never submit the old move again.
                await deps.reloadView();
                state.lastEchoMessage = null;
                state.presentationRetry = null;
                state.lastTurnFailed = false;
                state.storyEvent = '';
            }
        } catch (error) {
            if (error.code === 'presentation_unavailable') {
                // Undo/edit superseded the response: retry only the current view.
                state.presentationRetry.operationId = null;
            }
            state.lastTurnFailed = true;
            deps.notify(t('turn.presentationFailed', { error: error.message }), 'error', 6000);
        } finally {
            updateActionPopup();
            deps.setLoading(false);
        }
        return;
    }
    if (!state.lastInputs) return;
    inputSpeech.value = state.lastInputs.speech || '';
    inputThought.value = state.lastInputs.thought || '';
    inputAction.value = state.lastInputs.action || '';
    if (forceSpeakerSelect) forceSpeakerSelect.value = state.lastInputs.forceSpeaker || '';
    state.storyEvent = state.lastInputs.storyEvent || '';
    state.selectedRespondingTo = state.lastInputs.respondingTo || '';
    renderPendingDecisions({ preserveSelection: true });
    for (const box of whisperPopup.querySelectorAll('input')) {
        box.checked = (state.lastInputs.whisperAudience || []).includes(box.value);
    }
    updateWhisperButton();
    if (state.lastInputs.skip) await skipTurn();
    else await sendTurn(true);
}

export async function sendTurn(isRetry = false) {
    if (!state.sessionId) return;
    if (presentationPending()) return retryTurn();
    if (!isRetry && await SlashCommands.interceptSend()) return;
    const speech = inputSpeech.value.trim();
    const thought = inputThought.value.trim();
    const action = inputAction.value.trim();
    const forceSpeaker = forceSpeakerSelect ? forceSpeakerSelect.value : '';
    const whisperAudience = getWhisperAudience();
    if (!speech && !thought && !action && !state.storyEvent) {
        deps.notify(t('action.inputRequired'), 'info', 2500);
        return;
    }
    if (whisperAudience.length && !speech && !action) {
        deps.notify(t('action.whisperNeedsContent'), 'info', 3000);
        return;
    }

    // Save inputs for potential retry
    state.lastInputs = { speech, thought, action, forceSpeaker, storyEvent: state.storyEvent,
        respondingTo: explicitDecisionId(state.pendingDecisions, state.selectedRespondingTo),
        whisperAudience: [...whisperAudience] };

    if (isCompactLayout()) {
        inputArea.classList.add('collapsed');
        // Blur inputs to close the mobile keyboard
        const activeEl = document.activeElement;
        if (activeEl === inputSpeech || activeEl === inputThought || activeEl === inputAction) {
            activeEl.blur();
        }
    }

    // Echo the player's own input as a bubble (skip on retry to avoid duplicates)
    if (!isRetry) {
        state.lastEchoMessage = addMessage(
            'Player', buildPlayerEcho(speech, thought, action), 'response',
            { whisperNames: whisperAudience.length ? whisperNamesFor(whisperAudience) : '' }
        );
    }

    deps.setLoading(true);
    clearSuggestions();
    state.lastTurnFailed = false;
    updateActionPopup();

    // Create AbortController for stop button
    const ac = new AbortController();
    state.abortController = ac;

    try {
        let payload = {
            speech: speech || '',
            thought: thought || '',
            action: action || '',
            force_speaker: forceSpeaker || undefined,
            event: state.storyEvent || undefined,
            audience: whisperAudience.length ? whisperAudience : undefined,
            responding_to: state.lastInputs.respondingTo,
        };
        payload = await PluginRuntime.runHook('turn.input', payload, { state });
        let data = await api.turn(state.sessionId, payload, ac.signal);
        data = await PluginRuntime.runHook('turn.output', data, { state });

        await applyTurnResult(data);
    } catch (err) {
        rememberPresentationFailure(err);
        if (!presentationPending()) {
            try {
                await deps.reloadView();
                state.selectedRespondingTo = state.lastInputs.respondingTo || '';
                renderPendingDecisions({ preserveSelection: true });
            } catch { /* best-effort reconciliation after an ambiguous turn failure */ }
        }
        if (err.name === 'AbortError') {
            // User pressed stop — don't treat as failure, keep inputs
            deps.notify(t('turn.stopped'), 'info', 2500);
            state.lastTurnFailed = false;
        } else {
            state.lastTurnFailed = true;
            // Keep inputs in fields so user can edit and retry
            const message = presentationPending()
                ? t('turn.presentationFailed', { error: err.message })
                : t('turn.failed', { error: err.message });
            deps.notify(message, 'error', 6000);
        }
        updateActionPopup();
    } finally {
        state.abortController = null;
        deps.setLoading(false);
    }
}

function wireEvents() {
/* ── Event wiring ─────────────────────────────────────────────────────── */
sendBtn.addEventListener('click', (e) => {
    // If popup was opened via long-press, close it instead of sending
    if (actionPopup && actionPopup.classList.contains('visible')) {
        hideActionPopup();
        return;
    }
    sendTurn();
});

// Long-press / hover for action popup
let longPressTimer = null;
const LONG_PRESS_MS = 600;

function showActionPopup() {
    if (!state.canUndo && !state.lastTurnFailed && !state.sessionId) return;
    if (actionPopup) actionPopup.classList.add('visible');
}
function cancelLongPress() {
    if (longPressTimer) { clearTimeout(longPressTimer); longPressTimer = null; }
}

sendBtn.addEventListener('pointerdown', () => {
    cancelLongPress();
    longPressTimer = setTimeout(() => showActionPopup(), LONG_PRESS_MS);
});
sendBtn.addEventListener('pointerup', cancelLongPress);
sendBtn.addEventListener('pointerleave', cancelLongPress);
sendBtn.addEventListener('pointercancel', cancelLongPress);
// Prevent text selection context menu on long-press for ALL icon/action buttons
document.addEventListener('contextmenu', (e) => {
    if (e.target.closest('button')) e.preventDefault();
});

// Hide popup when clicking outside
document.addEventListener('click', (e) => {
    if (actionPopup && !actionPopup.contains(e.target) && e.target !== sendBtn) {
        hideActionPopup();
    }
});

// Undo / retry button clicks
if (actionUndoBtn) actionUndoBtn.addEventListener('click', undoLastTurn);
if (actionRetryBtn) actionRetryBtn.addEventListener('click', retryTurn);
if (retryBannerBtn) retryBannerBtn.addEventListener('click', retryTurn);
if (actionSkipBtn) actionSkipBtn.addEventListener('click', skipTurn);
if (actionExpandMoreBtn && actionPopupSecondary) {
    actionExpandMoreBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        actionPopupSecondary.classList.toggle('open');
        actionExpandMoreBtn.classList.toggle('active');
    });
}
if (actionSuggestBtn) actionSuggestBtn.addEventListener('click', suggestForMe);
if (actionHintBtn) actionHintBtn.addEventListener('click', openHintPopup);

// Hint popup events
if (hintCloseBtn) hintCloseBtn.addEventListener('click', closeHintPopup);
if (hintSendBtn) hintSendBtn.addEventListener('click', sendHint);
if (hintOverlay) hintOverlay.addEventListener('click', (e) => {
    if (e.target === hintOverlay) closeHintPopup();
});

// Stop button — abort current turn
if (stopBtn) stopBtn.addEventListener('click', () => {
    if (state.abortController) state.abortController.abort();
});

inputAction.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendTurn(); }
});
inputSpeech.addEventListener('keydown', (e) => {
    if (SlashCommands.handleKeydown(e)) return;
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); inputThought.focus(); }
});
inputThought.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); inputAction.focus(); }
});

if (inputExpandBtn) {
    inputExpandBtn.addEventListener('click', () => {
        expandMobileInput();
    });
}

let touchStartX = 0;
let touchStartY = 0;
let isSwipingX = false;
let isSwipingY = false;
const inputFieldsContainer = el('input-fields-container');

inputArea.addEventListener('touchstart', (e) => {
    if (!isCompactLayout()) return;
    touchStartX = e.touches[0].clientX;
    touchStartY = e.touches[0].clientY;
    isSwipingX = false;
    isSwipingY = false;
    inputFieldsContainer.style.transition = 'none';
    // Suggestions and the retry banner live inside the bar — drag them along.
    optionsPanel.style.transition = 'none';
    if (retryBanner) retryBanner.style.transition = 'none';
    if (inputExpandBtn) {
        inputExpandBtn.style.transition = 'none';
        const labelEl = inputExpandBtn.querySelector('.input-expand-label');
        const actionLeftEl = inputExpandBtn.querySelector('.input-expand-action-left');
        const actionRightEl = inputExpandBtn.querySelector('.input-expand-action-right');
        if (labelEl) labelEl.style.transition = 'none';
        if (actionLeftEl) actionLeftEl.style.transition = 'none';
        if (actionRightEl) actionRightEl.style.transition = 'none';
    }
}, { passive: true });

inputArea.addEventListener('touchmove', (e) => {
    if (!isCompactLayout() || !touchStartX || !touchStartY) return;
    const diffX = e.touches[0].clientX - touchStartX;
    const diffY = e.touches[0].clientY - touchStartY;

    if (!isSwipingX && !isSwipingY) {
        if (Math.abs(diffX) > Math.abs(diffY) && Math.abs(diffX) > 10) {
            isSwipingX = true;
        } else if (Math.abs(diffY) > 10) {
            isSwipingY = true;
        }
    }

    if (isSwipingX) {
        e.preventDefault();
        const threshold = window.innerWidth * 0.5;
        const dampen = 0.4;
        const moveX = diffX * dampen;
        
        inputFieldsContainer.style.transform = `translateX(${moveX}px)`;
        optionsPanel.style.transform = `translateX(${moveX}px)`;
        if (retryBanner) retryBanner.style.transform = `translateX(${moveX}px)`;
        if (inputExpandBtn) {
            inputExpandBtn.style.transform = `translateX(${moveX}px)`;
            
            // Crossfade label and action based on swipe distance
            const progress = Math.min(1, Math.abs(diffX) / (threshold * 0.6));
            const labelEl = inputExpandBtn.querySelector('.input-expand-label');
            const actionLeftEl = inputExpandBtn.querySelector('.input-expand-action-left');
            const actionRightEl = inputExpandBtn.querySelector('.input-expand-action-right');
            
            if (labelEl) {
                labelEl.style.opacity = 1 - progress;
            }
            if (diffX > 0) {
                // Swiping Right -> Undo
                if (actionRightEl) {
                    actionRightEl.style.opacity = progress;
                    actionRightEl.style.transform = `translateY(-50%) translateX(${15 * (1 - progress)}px)`;
                }
                if (actionLeftEl) {
                    actionLeftEl.style.opacity = 0;
                }
            } else {
                // Swiping Left -> Suggestion/Hint
                if (actionLeftEl) {
                    actionLeftEl.style.opacity = progress;
                    actionLeftEl.style.transform = `translateY(-50%) translateX(${-15 * (1 - progress)}px)`;
                }
                if (actionRightEl) {
                    actionRightEl.style.opacity = 0;
                }
            }
        }

        // Liquid gradient effect on the stationary parent
        const percent = Math.min(100, (Math.abs(diffX) / threshold) * 100);
        if (diffX > 0) {
            // Swiping Right -> Undo (Blue)
            inputArea.style.background = `linear-gradient(to right, rgba(0, 150, 255, 0.4) ${percent}%, transparent ${percent + 20}%)`;
        } else {
            // Swiping Left -> Suggestion (Orange)
            inputArea.style.background = `linear-gradient(to left, rgba(255, 150, 0, 0.4) ${percent}%, transparent ${percent + 20}%)`;
        }
    }
}, { passive: false });

inputArea.addEventListener('touchend', (e) => {
    if (!isCompactLayout() || !touchStartX || !touchStartY) return;
    const diffX = e.changedTouches[0].clientX - touchStartX;
    const diffY = e.changedTouches[0].clientY - touchStartY;

    inputFieldsContainer.style.transition = 'transform 0.3s ease';
    optionsPanel.style.transition = 'transform 0.3s ease';
    if (retryBanner) retryBanner.style.transition = 'transform 0.3s ease';
    if (inputExpandBtn) {
        inputExpandBtn.style.transition = 'transform 0.3s ease';
        const labelEl = inputExpandBtn.querySelector('.input-expand-label');
        const actionLeftEl = inputExpandBtn.querySelector('.input-expand-action-left');
        const actionRightEl = inputExpandBtn.querySelector('.input-expand-action-right');
        if (labelEl) {
            labelEl.style.transition = 'opacity 0.3s ease';
            labelEl.style.opacity = '';
        }
        if (actionLeftEl) {
            actionLeftEl.style.transition = 'opacity 0.3s ease, transform 0.3s ease';
            actionLeftEl.style.opacity = '';
            actionLeftEl.style.transform = '';
        }
        if (actionRightEl) {
            actionRightEl.style.transition = 'opacity 0.3s ease, transform 0.3s ease';
            actionRightEl.style.opacity = '';
            actionRightEl.style.transform = '';
        }
    }
    inputArea.style.transition = 'background 0.3s ease';
    
    inputFieldsContainer.style.transform = '';
    optionsPanel.style.transform = '';
    if (retryBanner) retryBanner.style.transform = '';
    if (inputExpandBtn) inputExpandBtn.style.transform = '';
    inputArea.style.background = '';

    setTimeout(() => {
        inputFieldsContainer.style.transition = '';
        optionsPanel.style.transition = '';
        if (retryBanner) retryBanner.style.transition = '';
        if (inputExpandBtn) {
            inputExpandBtn.style.transition = '';
            const labelEl = inputExpandBtn.querySelector('.input-expand-label');
            const actionLeftEl = inputExpandBtn.querySelector('.input-expand-action-left');
            const actionRightEl = inputExpandBtn.querySelector('.input-expand-action-right');
            if (labelEl) labelEl.style.transition = '';
            if (actionLeftEl) actionLeftEl.style.transition = '';
            if (actionRightEl) actionRightEl.style.transition = '';
        }
        inputArea.style.transition = '';
    }, 300);

    if (isSwipingX) {
        const threshold = window.innerWidth * 0.5;
        if (diffX > threshold) {
            if (state.canUndo) undoLastTurn();
            else deps.notify('Nothing to undo', 'info', 2000);
        } else if (diffX < -threshold) {
            if (state.sessionId) {
                autoSkipOnHintClose = true;
                openHintPopup();  // labels its button as a continuation
            }
        }
    } else if (isSwipingY || (!isSwipingX && Math.abs(diffY) > 30)) {
        if (diffY > 30) {
            const activeEl = document.activeElement;
            if (activeEl === inputSpeech || activeEl === inputThought || activeEl === inputAction) {
                activeEl.blur();
            }
            inputArea.classList.add('collapsed');
        } else if (diffY < -30) {
            expandMobileInput({ focus: false });
        }
    }
    
    touchStartX = 0;
    touchStartY = 0;
    isSwipingX = false;
    isSwipingY = false;
});

}
