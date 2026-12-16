/* Suggestion Preloader: asks for the native move suggestions right after each committed
 * turn, off the rendering path, so opening the composer finds them ready.
 *
 * Frontend only. The request is the core `POST /session/{id}/suggest` through `sdk.api`:
 * the server builds the controlled character's own suggestion context exactly as for the
 * manual "Suggest" action, so this module never sees or sends session text itself.
 *
 * Ordering rules (each preload costs one model call, so none is wasted on stale work):
 * - at most one request runs at a time; turns committed meanwhile collapse into one
 *   follow-up preload for the newest turn when the running one settles;
 * - a result is rendered only if no newer turn committed and the app still shows the
 *   session it was requested for; otherwise it is dropped silently;
 * - failures are journaled through `sdk.observe` and never shown or retried.
 */

export function createPreloader(sdk, { schedule = queueMicrotask } = {}) {
    let latest = 0; // serial of the newest committed turn
    let running = false;
    let waiting = null; // newest turn that committed while a request was running

    // `running` is claimed when the request is scheduled, not when it starts, so a turn
    // committed in between waits instead of starting a second request.
    function start(job) {
        running = true;
        schedule(() => preload(job));
    }

    async function preload(job) {
        sdk.ui.setSuggestionsLoading(true);
        try {
            const result = await sdk.api.suggest(job.sessionId);
            if (job.serial === latest && job.state.sessionId === job.sessionId) {
                sdk.ui.renderSuggestions(result.suggestions);
            }
        } catch (error) {
            sdk.observe('frontend.suggest.preload-error', { error: String(error) });
        } finally {
            running = false;
            const next = waiting;
            waiting = null;
            if (next && next.serial === latest && next.state.sessionId === next.sessionId) {
                start(next); // the loading state stays on for the follow-up
            } else {
                sdk.ui.setSuggestionsLoading(false);
            }
        }
    }

    // `turn.output` handler: an observer, so it returns the committed turn unchanged and
    // schedules the request instead of awaiting it (rendering never waits on a model call).
    return function onTurnOutput(data, context) {
        const state = context?.state;
        const sessionId = state?.sessionId;
        latest += 1;
        if (!sessionId) return data;
        const job = { serial: latest, sessionId, state };
        if (running) {
            waiting = job;
        } else {
            start(job);
        }
        return data;
    };
}

export function activate(sdk) {
    sdk.hook('turn.output', createPreloader(sdk));
}
