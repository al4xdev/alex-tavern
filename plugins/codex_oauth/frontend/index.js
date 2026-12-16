import { createProviderAdapter, standardGenerationFields } from '/adapters/base.js';
import { getLocale, onLocaleChange } from '/i18n.js';

const BASE = 'https://api.openai.com/v1';
const BUDGETS = ['max_tokens_narrator', 'max_tokens_character', 'summarizer_max_tokens'];
const COPY = {
    en: {
        title: 'ChatGPT account', connect: 'Continue with ChatGPT', disconnect: 'Disconnect',
        cancel: 'Cancel sign-in', refresh: 'Refresh models', account: 'Add another account',
        open: 'Open ChatGPT authorization ↗', pending: 'Complete authorization in your browser.',
        disconnected: 'Account disconnected. Sign in to discover models.',
        connected: 'Account connected. Choose a model, then explicitly save settings.',
        busy: 'Contacting OpenAI…', cancelled: 'Sign-in cancelled.', expired: 'Sign-in expired. Try again.',
        denied: 'ChatGPT did not authorize access.', error: 'Could not finish. Try signing in again.',
        missing: 'The saved model is unavailable. Choose an authorized model before using it.',
        model: 'Choose an authorized model', description: 'ChatGPT plan · Experimental OAuth',
        notice: 'No remote output-token cap: requested token budgets are retained but not sent to OpenAI. Timeout is not a generation cap. Account eligibility, quota and included billing are unverified. Signing in never selects a provider or saves a model.',
        loopback: 'The browser must reach 127.0.0.1 on the backend host. Remote browsers without that path are unsupported.',
        quota: 'Review app usage and permissions in ChatGPT Settings ↗',
    },
    'pt-BR': {
        title: 'Conta ChatGPT', connect: 'Continuar com ChatGPT', disconnect: 'Desconectar',
        cancel: 'Cancelar login', refresh: 'Atualizar modelos', account: 'Adicionar outra conta',
        open: 'Abrir autorização no ChatGPT ↗', pending: 'Conclua a autorização no seu navegador.',
        disconnected: 'Conta desconectada. Entre para descobrir os modelos.',
        connected: 'Conta conectada. Escolha um modelo e salve explicitamente as configurações.',
        busy: 'Consultando a OpenAI…', cancelled: 'Login cancelado.', expired: 'Login expirado. Tente novamente.',
        denied: 'O ChatGPT não autorizou o acesso.', error: 'Não foi possível concluir. Tente entrar novamente.',
        missing: 'O modelo salvo não está disponível. Escolha um modelo autorizado antes de usá-lo.',
        model: 'Escolha um modelo autorizado', description: 'Plano ChatGPT · OAuth experimental',
        notice: 'Sem limite remoto de tokens de saída: os budgets solicitados são preservados, mas não enviados à OpenAI. Timeout não limita a geração. Elegibilidade, quota e cobrança incluída não foram verificadas. Entrar nunca seleciona o provider nem salva um modelo.',
        loopback: 'O navegador precisa alcançar 127.0.0.1 no host do backend. Navegadores remotos sem esse acesso não são suportados.',
        quota: 'Confira uso e permissões nos Ajustes do ChatGPT ↗',
    },
};

function element(tag, className = '') {
    const node = document.createElement(tag);
    node.className = className;
    return node;
}

export function activate(sdk) {
    const base = createProviderAdapter({
        id: 'codex_oauth', label: 'Codex · ChatGPT OAuth',
        descriptionKey: 'provider.cloudDescription', badge: 'OAUTH',
        orbitClass: 'provider-orbit-cloud', statusClass: 'cloud',
        forcedSettings: { thinking_enabled: false },
        fields: [
            { key: 'model', labelKey: 'provider.model', type: 'select', options: [] },
            ...standardGenerationFields().filter((field) => !BUDGETS.includes(field.key))
                .map((field) => ({ ...field, layout: 'numbers' })),
        ],
    });
    let panel, select, title, status, account, link, connect, cancel, disconnect, refresh, notice, loopback, quota;
    let cardDescription;
    let active = false, connected = false, busy = false, flow = null, timer = null, epoch = 0;
    let state = 'disconnected', detail = '', savedModel = '', retainedBudgets = {}, models = [], accounts = [];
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
        loopback.textContent = text('loopback');
        quota.textContent = text('quota');
        for (const [node, key] of [[connect, 'connect'], [cancel, 'cancel'], [disconnect, 'disconnect'], [refresh, 'refresh'], [link, 'open']]) node.textContent = text(key);
        connect.disabled = busy || Boolean(flow);
        cancel.hidden = !flow;
        disconnect.hidden = !connected;
        disconnect.disabled = busy;
        refresh.hidden = !connected;
        refresh.disabled = busy || Boolean(flow);
        link.hidden = !flow;
        if (flow) link.href = flow.authorization_url;
        else link.removeAttribute('href');
        account.disabled = busy || Boolean(flow);
        const newAccount = account.querySelector('[data-new-account]');
        if (newAccount) newAccount.textContent = text('account');
        select.disabled = !connected || models.length === 0;
        const empty = select.querySelector('[data-empty-model]');
        if (empty) empty.textContent = text('model');
    }
    function setState(key, message = '') { state = key; detail = message; draw(); }
    function replaceModels(rows) {
        const chosen = select.value || savedModel;
        models = rows;
        select.replaceChildren();
        const empty = element('option');
        empty.value = ''; empty.dataset.emptyModel = 'true';
        select.append(empty);
        for (const model of rows) {
            const option = element('option');
            option.value = model.id; option.textContent = model.name || model.id;
            select.append(option);
        }
        if (chosen && !rows.some((model) => model.id === chosen)) {
            // Preserve saved/user-chosen settings even while disconnected or missing.
            const missing = element('option');
            missing.value = chosen; missing.textContent = chosen;
            select.append(missing);
            if (connected) setState('missing');
        }
        select.value = chosen;
        draw();
    }
    function replaceAccounts(rows, selected) {
        accounts = rows;
        const chosen = account.value || selected || '';
        account.replaceChildren();
        const blank = element('option'); blank.value = ''; blank.dataset.newAccount = 'true';
        account.append(blank);
        for (const row of accounts) {
            const option = element('option'); option.value = row.registration_id;
            option.textContent = `${row.label}${row.email ? ` (${row.email})` : ''}`;
            account.append(option);
        }
        account.value = chosen;
        draw();
    }
    function stopFlow(cancelRemote = false, keepalive = false) {
        const previous = flow;
        flow = null; epoch += 1; clearTimeout(timer); timer = null;
        draw();
        if (cancelRemote && previous) void request('/oauth/cancel', { flow_id: previous.flow_id }, { keepalive }).catch(() => {});
    }
    async function loadConnection(generation = epoch) {
        try {
            const result = await request('/oauth/status');
            if (generation !== epoch || !active) return;
            connected = result.connected;
            replaceAccounts(result.accounts || [], result.active_registration);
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
        if (Date.now() >= flow.expires_at * 1000) { stopFlow(true); setState('expired'); return; }
        try {
            const result = await request('/oauth/status', { flow_id: flow.flow_id });
            if (generation !== epoch || !active) return;
            if (result.phase === 'pending' || result.phase === 'exchanging') {
                timer = setTimeout(() => poll(generation), 1000); return;
            }
            stopFlow();
            setState(result.phase, result.error || '');
            if (result.phase === 'connected') await loadConnection();
        } catch (error) {
            if (generation !== epoch || !active) return;
            stopFlow(true); setState('error', error.message);
        }
    }
    async function start() {
        if (busy || flow) return;
        busy = true;
        const generation = ++epoch;
        setState('busy');
        try {
            const result = await request('/oauth/start', { registration_id: account.value || null });
            if (generation !== epoch || !active) { await request('/oauth/cancel', { flow_id: result.flow_id }); return; }
            // Only the fixed OpenAI authorize endpoint is safe to expose as a link.
            const url = new URL(result.authorization_url);
            if (url.origin !== 'https://auth.openai.com' || url.pathname !== '/api/accounts/authorize' || url.username || url.password || url.hash || url.searchParams.has('id_token_hint')) {
                await request('/oauth/cancel', { flow_id: result.flow_id });
                throw new Error(text('error'));
            }
            flow = result; setState('pending');
            timer = setTimeout(() => poll(generation), 1000);
        } catch (error) {
            if (generation === epoch && active) setState('error', error.message);
        } finally { busy = false; draw(); }
    }
    function renderPanel(container) {
        base.renderPanel(container);
        panel = container.lastElementChild;
        select = panel.querySelector('[data-provider-field="model"]');
        const auth = element('section', 'field-group provider-wide codex-auth');
        const style = element('style');
        style.textContent = '.codex-auth{grid-column:1/-1;padding:16px;border:1px solid var(--border,#484757);border-radius:12px;display:grid;gap:12px;min-width:0}.codex-auth p{margin:0;line-height:1.5}.codex-auth-actions{display:flex;gap:8px;flex-wrap:wrap}.codex-auth [hidden]{display:none}.codex-auth a{overflow-wrap:anywhere}.codex-auth-note{font-size:.85rem;opacity:.85}';
        title = element('strong'); status = element('p');
        status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite');
        account = element('select', 'text-input'); account.setAttribute('aria-label', 'ChatGPT account');
        link = element('a'); link.target = '_blank'; link.rel = 'noopener noreferrer';
        const actions = element('div', 'codex-auth-actions');
        [connect, cancel, disconnect, refresh] = Array.from({ length: 4 }, () => {
            const button = element('button', 'btn btn-secondary'); button.type = 'button'; return button;
        });
        connect.addEventListener('click', start);
        cancel.addEventListener('click', () => { stopFlow(true); setState('cancelled'); });
        disconnect.addEventListener('click', async () => {
            if (busy) return;
            stopFlow(true); const generation = epoch; busy = true; setState('busy');
            try {
                const result = await request('/oauth/disconnect');
                if (generation !== epoch || !active) return;
                connected = false; replaceModels([]); setState('disconnected', result.detail || '');
            } catch (error) { if (generation === epoch && active) setState('error', error.message); }
            finally { busy = false; draw(); }
        });
        refresh.addEventListener('click', async () => {
            if (busy) return;
            busy = true; draw();
            try { await loadConnection(); } finally { busy = false; draw(); }
        });
        notice = element('p', 'codex-auth-note'); loopback = element('p', 'codex-auth-note');
        quota = element('a'); quota.href = 'https://chatgpt.com/settings/usage';
        quota.target = '_blank'; quota.rel = 'noopener noreferrer';
        actions.append(connect, cancel, disconnect, refresh);
        auth.append(style, title, status, account, link, actions, notice, loopback, quota);
        panel.prepend(auth); replaceAccounts([], null); draw();
    }
    sdk.registerProviderAdapter(Object.freeze({
        ...base, renderPanel,
        renderCard(container, onSelect) {
            base.renderCard(container, onSelect);
            cardDescription = container.lastElementChild.querySelector('.provider-copy small');
            cardDescription.removeAttribute('data-i18n'); draw();
        },
        populate(config) {
            savedModel = config.model || '';
            retainedBudgets = Object.fromEntries(BUDGETS.filter((key) => key in config).map((key) => [key, config[key]]));
            base.populate(config); if (models.length) replaceModels(models); draw();
        },
        read() { return { ...retainedBudgets, ...base.read(), api_base: BASE }; },
        setActive(value) {
            base.setActive(value); active = value;
            if (active) void loadConnection(); else stopFlow(true);
        },
    }));
    onLocaleChange(draw);
    window.addEventListener('pagehide', () => stopFlow(true, true));
}
