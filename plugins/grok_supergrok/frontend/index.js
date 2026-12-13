import { createProviderAdapter, standardGenerationFields } from '/adapters/base.js';
import { getLocale, onLocaleChange } from '/i18n.js';

const BASE = 'https://api.x.ai/v1';
const COPY = {
    'pt-BR': {
        title: 'Conectar sua conta SuperGrok', connect: 'Conectar à xAI',
        description: 'Assinatura · OAuth experimental',
        disconnect: 'Desconectar', cancel: 'Cancelar login', refresh: 'Atualizar modelos',
        disconnected: 'Conta desconectada. Conecte para descobrir seus modelos.',
        connected: 'Conta conectada. Escolha um modelo e salve as configurações.',
        pending: 'Abra a xAI, digite este código e autorize o acesso.',
        waiting: 'Aguardando sua autorização na xAI…', open: 'Abrir autorização na xAI ↗',
        cancelled: 'Login cancelado.', expired: 'Código expirado. Inicie um novo login.',
        denied: 'A xAI não autorizou o acesso. Confira a elegibilidade da conta.',
        error: 'Não foi possível concluir. Tente conectar novamente.',
        busy: 'Consultando a xAI…', model: 'Escolha um modelo da sua conta',
        missing: 'O modelo salvo não está no catálogo atual. Escolha outro antes de salvar.',
        notice: 'Experimental: o consentimento pode mostrar Grok Build. A elegibilidade e a franquia dependem da sua conta; cobrança incluída ainda não foi verificada. Confira excedentes/recarga automática na xAI antes de usar.',
    },
    en: {
        title: 'Connect your SuperGrok account', connect: 'Connect to xAI',
        description: 'Subscription · Experimental OAuth',
        disconnect: 'Disconnect', cancel: 'Cancel login', refresh: 'Refresh models',
        disconnected: 'Account disconnected. Connect to discover your models.',
        connected: 'Account connected. Choose a model and save the settings.',
        pending: 'Open xAI, enter this code and authorize access.',
        waiting: 'Waiting for your authorization on xAI…', open: 'Open xAI authorization ↗',
        cancelled: 'Login cancelled.', expired: 'Code expired. Start a new login.',
        denied: 'xAI did not authorize access. Check account eligibility.',
        error: 'Could not finish. Try connecting again.',
        busy: 'Contacting xAI…', model: 'Choose a model from your account',
        missing: 'The saved model is not in the current catalog. Choose another before saving.',
        notice: 'Experimental: consent may show Grok Build. Eligibility and quota depend on your account; included billing has not been verified. Check excess usage/auto top-up on xAI before using.',
    },
};

function element(tag, className = '') {
    const node = document.createElement(tag);
    node.className = className;
    return node;
}

export function activate(sdk) {
    const base = createProviderAdapter({
        id: 'grok_supergrok', label: 'Grok · SuperGrok',
        descriptionKey: 'provider.cloudDescription', badge: 'OAUTH',
        orbitClass: 'provider-orbit-cloud', statusClass: 'cloud',
        forcedSettings: { thinking_enabled: false },
        fields: [
            { key: 'model', labelKey: 'provider.model', type: 'select', options: [] },
            ...standardGenerationFields().map((field) => ({ ...field, layout: 'numbers' })),
        ],
    });
    let panel, select, title, status, code, link, connect, disconnect, cancel, refresh, notice;
    let cardDescription = null;
    let active = false;
    let connected = false;
    let busy = false;
    let flow = null;
    let timer = null;
    let epoch = 0;
    let state = 'disconnected';
    let detail = '';
    let models = [];
    let savedModel = '';

    const text = (key) => (COPY[getLocale()] || COPY.en)[key];
    const request = (path, body = {}, options = {}) => sdk.request(path, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body), ...options,
    });

    function draw() {
        if (cardDescription) cardDescription.textContent = text('description');
        if (!panel) return;
        title.textContent = text('title');
        status.textContent = detail || text(state);
        notice.textContent = text('notice');
        connect.textContent = text('connect');
        disconnect.textContent = text('disconnect');
        cancel.textContent = text('cancel');
        refresh.textContent = text('refresh');
        link.textContent = text('open');
        connect.disabled = busy || Boolean(flow);
        disconnect.disabled = busy;
        disconnect.hidden = !connected;
        cancel.hidden = !flow;
        refresh.disabled = busy || !connected || Boolean(flow);
        refresh.hidden = !connected;
        code.hidden = link.hidden = !flow;
        code.textContent = flow?.user_code || '';
        if (flow) link.href = flow.verification_uri;
        else link.removeAttribute('href');
        select.disabled = !connected || models.length === 0;
        const empty = select.querySelector('[data-grok-empty]');
        if (empty) empty.textContent = text('model');
    }

    function setState(key, message = '') {
        state = key;
        detail = message;
        draw();
    }

    function replaceModels(rows) {
        const chosen = select.value || savedModel;
        models = rows;
        select.replaceChildren();
        const empty = element('option');
        empty.value = '';
        empty.dataset.grokEmpty = 'true';
        empty.textContent = text('model');
        select.append(empty);
        for (const model of rows) {
            const option = element('option');
            option.value = model.id;
            option.textContent = model.name || model.id;
            select.append(option);
        }
        if (rows.some((model) => model.id === chosen)) select.value = chosen;
        else if (chosen) setState('missing');
        draw();
    }

    function stopFlow(cancelRemote = false, keepalive = false) {
        const previous = flow;
        flow = null;
        epoch += 1;
        clearTimeout(timer);
        timer = null;
        draw();
        if (cancelRemote && previous) {
            // Capability stays in the request body, never URL/storage/telemetry.
            void request('/oauth/cancel', { flow_id: previous.flow_id }, { keepalive }).catch(() => {});
        }
    }

    async function loadConnection(generation = epoch) {
        try {
            const result = await request('/oauth/status');
            if (generation !== epoch || !active) return;
            connected = result.connected;
            setState(connected ? 'connected' : 'disconnected', result.error || '');
            if (connected) {
                const catalog = await request('/oauth/models');
                if (generation !== epoch || !active) return;
                replaceModels(catalog.models);
            } else replaceModels([]);
        } catch (error) {
            if (generation === epoch && active) setState('error', error.message);
        }
        draw();
    }

    async function poll(generation) {
        if (!flow || generation !== epoch || !active) return;
        if (Date.now() >= flow.expires_at * 1000) {
            stopFlow(true);
            setState('expired');
            return;
        }
        try {
            const result = await request('/oauth/flow', { flow_id: flow.flow_id });
            if (generation !== epoch || !active) return;
            if (result.phase === 'pending') {
                timer = setTimeout(() => poll(generation), 1000);
                return;
            }
            stopFlow();
            setState(result.phase === 'connected' ? 'connected' : result.phase, result.error || '');
            if (result.phase === 'connected') await loadConnection();
        } catch (error) {
            if (generation !== epoch || !active) return;
            stopFlow(true);
            setState('error', error.message);
        }
    }

    async function start() {
        if (busy || flow) return;
        busy = true;
        const generation = ++epoch;
        setState('busy');
        try {
            const result = await request('/oauth/start');
            if (generation !== epoch || !active) {
                await request('/oauth/cancel', { flow_id: result.flow_id });
                return;
            }
            flow = result;
            // Backend allowlists this URL; never render provider strings as HTML.
            setState('pending');
            timer = setTimeout(() => poll(generation), 1000);
        } catch (error) {
            if (generation === epoch && active) setState('error', error.message);
        } finally {
            busy = false;
            draw();
        }
    }

    function renderPanel(container) {
        base.renderPanel(container);
        panel = container.lastElementChild;
        select = panel.querySelector('[data-provider-field="model"]');
        const auth = element('section', 'field-group provider-wide grok-auth');
        const style = element('style');
        style.textContent = '.grok-auth{grid-column:1/-1;padding:16px;border:1px solid var(--border, #484757);border-radius:12px;display:grid;gap:12px}.grok-auth p{margin:0;line-height:1.5}.grok-auth-actions{display:flex;gap:8px;flex-wrap:wrap}.grok-auth-code{font-family:monospace;font-size:1.7rem;letter-spacing:.14em;border:1px dashed currentColor;padding:12px;text-align:center;user-select:all}.grok-auth [hidden]{display:none}.grok-auth a{overflow-wrap:anywhere}.grok-auth-note{font-size:.85rem;opacity:.85}';
        title = element('strong');
        status = element('p');
        status.setAttribute('role', 'status');
        status.setAttribute('aria-live', 'polite');
        code = element('code', 'grok-auth-code');
        link = element('a');
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        const actions = element('div', 'grok-auth-actions');
        [connect, cancel, disconnect, refresh] = Array.from({ length: 4 }, () => {
            const button = element('button', 'btn btn-secondary');
            button.type = 'button';
            return button;
        });
        connect.addEventListener('click', start);
        cancel.addEventListener('click', () => { stopFlow(true); setState('cancelled'); });
        disconnect.addEventListener('click', async () => {
            if (busy) return;
            stopFlow(true);
            const generation = epoch;
            busy = true;
            setState('busy');
            try {
                await request('/oauth/disconnect');
                if (generation !== epoch) return;
                connected = false;
                replaceModels([]);
                setState('disconnected');
            } catch (error) {
                if (generation === epoch) setState('error', error.message);
            } finally { busy = false; draw(); }
        });
        refresh.addEventListener('click', async () => {
            if (busy) return;
            busy = true;
            draw();
            try { await loadConnection(); } finally { busy = false; draw(); }
        });
        notice = element('p', 'grok-auth-note');
        actions.append(connect, cancel, disconnect, refresh);
        auth.append(style, title, status, code, link, actions, notice);
        panel.prepend(auth);
        draw();
    }

    sdk.registerProviderAdapter(Object.freeze({
        ...base,
        renderCard(container, onSelect) {
            base.renderCard(container, onSelect);
            cardDescription = container.lastElementChild.querySelector('.provider-copy small');
            cardDescription.removeAttribute('data-i18n');
            draw();
        },
        renderPanel,
        populate(config) {
            savedModel = config.model || '';
            base.populate(config);
            if (models.length) replaceModels(models);
            draw();
        },
        read() {
            return { ...base.read(), api_base: BASE };
        },
        setActive(value) {
            base.setActive(value);
            active = value;
            if (active) void loadConnection();
            else stopFlow(true);
        },
    }));
    onLocaleChange(draw);
    window.addEventListener('pagehide', () => stopFlow(true, true));
}
