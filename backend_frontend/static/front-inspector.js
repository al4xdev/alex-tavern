/* Privileged diagnostics only. Never imported by reader or Character context code. */
import { t, bindTranslation } from './i18n.js';

function node(tag, text, className = '') {
    const result = document.createElement(tag);
    result.className = className;
    if (text !== undefined) result.textContent = String(text);
    return result;
}

function field(parent, label, value) {
    const row = node('div', undefined, 'front-inspector-field');
    row.append(node('strong', t(`frontInspector.${label}`)), node('span', value));
    parent.append(row);
}

function section(parent, title) {
    const result = node('section');
    result.append(node('h4', title));
    parent.append(result);
    return result;
}

/** Render selected fields only; textContent is mandatory even for IDs and labels. */
export function renderFrontSnapshot(container, state) {
    // Missing current-contract fields fail visibly, never masquerade as empty fronts.
    const { fronts, events, revision } = state.front_state;
    const entities = Object.values(state.durable_state.physical_entities);
    const names = (ids) => ids.map((id) => state.characters[id].mind.name).join(', ');
    const factLabels = new Map(entities.flatMap((entity) =>
        Object.keys(entity.dimensions).map((dimension) =>
            [`${entity.entity_id}.${dimension}`, `${entity.key} · ${dimension}`])));
    const output = node('div');
    output.append(node('p', t('frontInspector.warning'), 'front-inspector-warning'));
    field(output, 'revision', `${state.revision} / ${revision}`);
    const frontSection = section(output, t('frontInspector.fronts'));
    if (!fronts.length) frontSection.append(node('p', t('frontInspector.noFronts')));
    for (const front of fronts) {
        const card = section(frontSection, front.label);
        field(card, 'status', front.status);
        field(card, 'participants', names(front.participants) || t('frontInspector.none'));
        field(card, 'situation', front.situation);
        field(card, 'references', front.fact_references.map((ref) =>
            `${ref} (${factLabels.get(ref) || t('common.unavailable')})`).join('\n') || t('frontInspector.none'));
        if (!front.beats.length) card.append(node('p', t('frontInspector.noBeat')));
        for (const beat of front.beats) {
            const beatSection = section(card, t('frontInspector.beat'));
            field(beatSection, 'status', beat.status);
            field(beatSection, 'objective', beat.objective);
            field(beatSection, 'exit', beat.exit_condition);
            field(beatSection, 'budget', `${beat.resolutions_elapsed} / ${beat.budget_resolutions}`);
            field(beatSection, 'targets', beat.physical_conditions.map((condition) =>
                `${condition.entity_key} · ${condition.dimension} = ${condition.state} (${condition.mode})`).join('\n') || t('frontInspector.none'));
            field(beatSection, 'evidence', beat.evidence_event_ids.map((id) =>
                events.find((event) => event.event_id === id)?.public_reference || id).join('\n') || t('frontInspector.none'));
        }
    }
    const canonical = section(output, t('frontInspector.canonical'));
    canonical.append(node('p', t('frontInspector.canonicalHint')));
    if (!entities.length) canonical.append(node('p', t('frontInspector.none')));
    for (const entity of entities) {
        const card = section(canonical, entity.key);
        for (const [dimension, value] of Object.entries(entity.dimensions)) {
            card.append(node('p', `${dimension} = ${value.state}`));
        }
    }
    const observed = section(output, t('frontInspector.observed'));
    observed.append(node('p', t('frontInspector.observedHint')));
    if (!events.length) observed.append(node('p', t('frontInspector.noEvents')));
    // Retained occurrences are evidence, not a second knowledge ledger. In particular,
    // never derive a character's current knowledge from membership or canonical state.
    for (const event of events) {
        const card = section(observed, event.public_reference);
        field(card, 'turn', event.turn_number);
        field(card, 'kind', event.event_kind);
        field(card, 'origin', fronts.find((front) => front.front_id === event.origin_front_id)?.label || t('frontInspector.none'));
        field(card, 'witnesses', names(event.witness_ids) || t('frontInspector.none'));
        field(card, 'content', event.content);
        field(card, 'receipts', event.physical_changes.map((receipt) =>
            `${receipt.key} · ${receipt.dimension} = ${receipt.to_state} (${receipt.change_kind})`).join('\n') || t('frontInspector.none'));
    }
    container.replaceChildren(output);
}

/** A view-local request epoch prevents late success/error from crossing sessions or closes. */
export function createFrontInspector({ host, getSessionId, isDebug, readState }) {
    const panel = node('details', undefined, 'front-inspector');
    const summary = node('summary');
    bindTranslation(summary, 'frontInspector.title');
    const refreshButton = node('button', undefined, 'btn btn-mini');
    refreshButton.type = 'button';
    bindTranslation(refreshButton, 'frontInspector.refresh');
    const body = node('div', undefined, 'front-inspector-body');
    body.setAttribute('aria-live', 'polite');
    panel.append(summary, refreshButton, body);
    host.append(panel);
    let epoch = 0;
    function clear() {
        epoch += 1;
        body.replaceChildren();
    }
    async function refresh() {
        clear();
        if (!isDebug() || !panel.open) return;
        const sessionId = getSessionId();
        if (!sessionId) {
            body.append(node('p', t('debug.startFirst')));
            return;
        }
        const request = epoch;
        const current = () => request === epoch && isDebug() && panel.open && getSessionId() === sessionId;
        body.append(node('p', t('common.loading')));
        try {
            const state = await readState(sessionId);
            if (!current()) return;
            if (state.session_id !== sessionId) throw new Error('Session mismatch');
            renderFrontSnapshot(body, state);
        } catch {
            if (current()) body.replaceChildren(node('p', t('frontInspector.error')));
        }
    }
    panel.addEventListener('toggle', () => { if (panel.open) refresh(); else clear(); });
    refreshButton.addEventListener('click', refresh);
    return { clear, refresh };
}
