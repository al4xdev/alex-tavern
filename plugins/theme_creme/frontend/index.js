/* Creme theme: appends frontend/creme.css after the core stylesheet.
 *
 * The core dark theme stays untouched; disabling the plugin (and reloading) returns to it.
 * The sheet is served from this package by the plugin asset route, next to this module, and
 * carries the module's version query so an update is never answered from a stale cache.
 * Activation resolves once the sheet has loaded, so a failed load reaches the runtime as a
 * frontend crash instead of a silently half-themed page.
 */

const LINK_ID = 'dev-alex-tavern-theme-creme';

export function stylesheetUrl(moduleUrl) {
    const module = new URL(moduleUrl);
    const sheet = new URL('./creme.css', module);
    sheet.search = module.search;
    return sheet.href;
}

export async function activate(sdk) {
    const doc = sdk.unsafe.document;
    // A second activation replaces the sheet instead of stacking another one.
    doc.getElementById(LINK_ID)?.remove();
    const link = doc.createElement('link');
    link.id = LINK_ID;
    link.rel = 'stylesheet';
    link.href = stylesheetUrl(import.meta.url);
    const loaded = new Promise((resolve, reject) => {
        link.addEventListener('load', resolve, { once: true });
        link.addEventListener('error', () => reject(new Error(`Creme stylesheet failed: ${link.href}`)), { once: true });
    });
    doc.head.append(link);
    sdk.observe('unsafe', { action: 'theme.stylesheet.link', element_id: LINK_ID });
    await loaded;
}
