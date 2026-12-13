import { t } from '/i18n.js';

/* dev.alex-tavern.dynamic-character-presence frontend entry.
 *
 * `Scene.present_characters` (core state) is the only source of truth; this module keeps
 * no mirror list. The setup toggle lives on each character card
 * (`card.dataset.presentCharacter`) and is read back through the generic setup hooks.
 * The mid-session panel edits presence through the core presence routes.
 *
 * The reader state is a viewer projection (labels, no absent cast, no canonical ids), so
 * the panel reads the owner's setup view (`GET /session/{id}/setup`), the same canonical
 * source the setup editor uses, and only takes the session id from `session.state`. The
 * "(you)" mark is owner UI; nothing here reaches a model. */

function toggleLabel() {
    return t('character.inScene');
}

function buildToggle(className) {
    const label = document.createElement('label');
    label.className = className;
    const input = document.createElement('input');
    input.type = 'checkbox';
    input.checked = true; // new or unlisted characters start present
    input.setAttribute('aria-label', toggleLabel());
    const track = document.createElement('span');
    track.className = 'toggle-track';
    const thumb = document.createElement('span');
    thumb.className = 'toggle-thumb';
    track.append(thumb);
    const copy = document.createElement('span');
    copy.className = 'toggle-label';
    copy.textContent = toggleLabel();
    label.append(input, track, copy);
    return { label, input, copy };
}

/* ── Setup: per-card "in scene" toggle ─────────────────────────────────── */

function mountCardToggle(card) {
    if (card.querySelector('.char-presence-toggle')) return card; // already mounted
    const { label, input } = buildToggle('toggle char-presence-toggle');
    card.dataset.presentCharacter = 'true';
    input.addEventListener('change', () => {
        card.dataset.presentCharacter = input.checked ? 'true' : 'false';
    });
    const head = card.querySelector('.char-card-head');
    if (!head) return card;
    head.insertBefore(label, card.querySelector('.char-remove'));
    return card;
}

function collectPresentCharacters(defaultPresent, { cards }) {
    // The backend admits the list again (cast order, sentinel, controlled always present).
    const present = cards
        .filter((card) => card.querySelector('.char-presence-toggle input')?.checked !== false)
        .map((card) => card.dataset.cid);
    return [...present, 'Player'];
}

function restorePresence(presentCharacters, { cards }) {
    if (!Array.isArray(presentCharacters)) return presentCharacters;
    const presentSet = new Set(presentCharacters);
    cards.forEach((card) => {
        const input = card.querySelector('.char-presence-toggle input');
        if (!input) return;
        const isPresent = presentSet.has(card.dataset.cid);
        input.checked = isPresent;
        card.dataset.presentCharacter = isPresent ? 'true' : 'false';
    });
    return presentCharacters;
}

/* ── Session: compact roster panel ─────────────────────────────────────── */

function readSetup(setup) {
    const characters = setup && typeof setup.characters === 'object' && setup.characters ? setup.characters : {};
    const present = Array.isArray(setup?.scene?.present_characters) ? setup.scene.present_characters : [];
    return {
        order: Object.keys(characters),
        names: Object.fromEntries(
            Object.entries(characters).map(([cid, character]) => [cid, character?.mind?.name || cid]),
        ),
        controlledId: setup?.player?.controlled_character_id || null,
        present: present.filter((id) => id !== 'Player'),
        revision: setup?.revision,
    };
}

function buildPanel(sdk) {
    let sessionId = null;
    let roster = null; // readSetup(...) of the loaded session, or null until loaded
    let busy = false;

    const root = document.createElement('div');
    root.className = 'presence-panel';
    root.hidden = true; // nothing to show until a session is loaded

    const trigger = document.createElement('button');
    trigger.type = 'button';
    trigger.className = 'presence-trigger';
    trigger.textContent = t('presence.panelTitle');
    trigger.setAttribute('aria-expanded', 'false');

    const body = document.createElement('div');
    body.className = 'presence-body';
    body.hidden = true;

    const list = document.createElement('div');
    list.className = 'presence-list';

    const status = document.createElement('p');
    status.className = 'presence-status';
    status.setAttribute('role', 'status');

    const undoBtn = document.createElement('button');
    undoBtn.type = 'button';
    undoBtn.className = 'btn btn-mini presence-undo-btn';
    undoBtn.textContent = t('presence.undoButton');

    const actions = document.createElement('div');
    actions.className = 'presence-actions';
    actions.append(undoBtn);

    body.append(list, actions, status);
    root.append(trigger, body);

    function setStatus(message, isError = false) {
        status.textContent = message || '';
        status.classList.toggle('error', isError);
    }

    function render() {
        list.replaceChildren();
        undoBtn.disabled = busy || !roster;
        if (!roster) return;
        const presentSet = new Set(roster.present);
        roster.order.forEach((cid) => {
            const isControlled = cid === roster.controlledId;
            const name = roster.names[cid];
            const { label, input, copy } = buildToggle('toggle presence-row');
            input.checked = presentSet.has(cid);
            input.disabled = busy || isControlled;
            input.setAttribute('aria-label', `${toggleLabel()}: ${name}`);
            copy.textContent = isControlled ? `${name} (${t('presence.controlled')})` : name;
            input.addEventListener('change', () => onToggle(cid, input.checked));
            list.append(label);
        });
    }

    async function guarded(work) {
        if (!sessionId || busy) return;
        busy = true;
        render();
        try {
            await work();
        } catch (error) {
            setStatus(error.message, true);
        } finally {
            busy = false;
            render();
        }
    }

    async function load() {
        setStatus(t('presence.loading'));
        roster = readSetup(await sdk.api.getSetupState(sessionId));
        setStatus('');
    }

    function onToggle(cid, checked) {
        return guarded(async () => {
            const presentSet = new Set(roster.present);
            if (checked) presentSet.add(cid); else presentSet.delete(cid);
            const next = [...roster.order.filter((id) => presentSet.has(id)), 'Player'];
            setStatus(t('presence.saving'));
            try {
                const result = await sdk.api.setPresence(sessionId, next, roster.revision);
                roster.present = result.present_characters.filter((id) => id !== 'Player');
                roster.revision = result.revision;
                setStatus('');
            } catch (error) {
                // A revision conflict (a turn moved someone) or a refusal: show the truth.
                await load().catch(() => {});
                throw error;
            }
        });
    }

    undoBtn.addEventListener('click', () => guarded(async () => {
        setStatus(t('presence.saving'));
        const result = await sdk.api.undoPresence(sessionId);
        if (result.restored) {
            roster.present = result.present_characters.filter((id) => id !== 'Player');
            roster.revision = result.revision;
            setStatus('');
        } else {
            setStatus(result.reason || t('presence.nothingToUndo'));
        }
    }));

    function setOpen(open) {
        body.hidden = !open;
        trigger.setAttribute('aria-expanded', open ? 'true' : 'false');
    }

    trigger.addEventListener('click', async () => {
        const opening = body.hidden;
        setOpen(opening);
        if (opening) await guarded(load);
    });

    async function openAndFocus() {
        if (!sessionId) return;
        setOpen(true);
        await guarded(load);
        (list.querySelector('input:not(:disabled)') || trigger).focus({ preventScroll: true });
    }

    function ingest(readerState) {
        const next = readerState?.session_id || null;
        if (next !== sessionId) roster = null;
        sessionId = next;
        root.hidden = !sessionId;
        if (!sessionId) {
            setOpen(false);
            return;
        }
        // A turn may have moved characters (the Director path): re-read while open.
        if (!body.hidden) guarded(load);
    }

    return { root, ingest, openAndFocus };
}

export function activate(sdk) {
    sdk.hook('setup.charCardHead', (card) => mountCardToggle(card));
    sdk.hook('setup.presentCharacters', collectPresentCharacters);
    sdk.hook('setup.restorePresence', restorePresence);

    const panel = buildPanel(sdk);
    sdk.mount('session.tools', panel.root);
    sdk.registerAction({
        name: 'presence',
        title: { en: 'Character presence', 'pt-BR': 'Presença de personagens' },
        summary: {
            en: 'Open the current scene roster and move focus to its controls.',
            'pt-BR': 'Abra o elenco da cena atual e mova o foco para seus controles.',
        },
        icon: '◉',
        aliases: { en: [], 'pt-BR': ['presenca'] },
        keywords: {
            en: ['characters', 'scene', 'roster'],
            'pt-BR': ['personagens', 'cena', 'elenco'],
        },
        scope: 'session',
    }, () => panel.openAndFocus());
    sdk.hook('session.state', (readerState) => {
        panel.ingest(readerState);
        return readerState;
    });
}
