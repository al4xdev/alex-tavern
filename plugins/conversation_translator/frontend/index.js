import { getLocale } from '/i18n.js';

const WARNING_MESSAGES = {
    'pt-BR': 'Aviso: Em sessões anteriores, os turnos mais recentes são traduzidos sob demanda. Mensagens muito antigas podem permanecer no idioma original.',
    'en': 'Notice: In legacy sessions, recent turns are translated on demand. Older turns may remain in their original language.',
};

function buildNotice() {
    const root = document.createElement('div');
    root.className = 'conversation-translator-notice';
    root.style.cssText = [
        'display: flex',
        'align-items: center',
        'justify-content: space-between',
        'font-size: 0.8rem',
        'padding: 6px 12px',
        'margin: 4px 0',
        'border-radius: 6px',
        'background: rgba(220, 150, 40, 0.12)',
        'border: 1px solid rgba(220, 150, 40, 0.3)',
        'color: var(--text-muted, #999)',
        'line-height: 1.3',
    ].join('; ');

    const text = document.createElement('span');
    const locale = getLocale?.() || 'en';
    text.textContent = WARNING_MESSAGES[locale] || WARNING_MESSAGES.en;

    const closeBtn = document.createElement('button');
    closeBtn.type = 'button';
    closeBtn.textContent = '✕';
    closeBtn.style.cssText = [
        'background: transparent',
        'border: none',
        'cursor: pointer',
        'color: inherit',
        'margin-left: 8px',
        'font-size: 0.9rem',
    ].join('; ');
    closeBtn.setAttribute('aria-label', 'Dismiss notice');
    closeBtn.addEventListener('click', () => root.remove());

    root.append(text, closeBtn);
    return root;
}

export function activate(sdk) {
    const notice = buildNotice();
    sdk.mount('session.tools', notice);
}
