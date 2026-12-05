// js/utils/save-refusal.js
// permsafe-B round 2 (spec R2-4): what a Settings screen says when its save did
// not land. A save can be REFUSED -- a command still running had changed the
// settings file, HyperRelay put that change back, and the server answers 409
// with a plain sentence (`message`) the person can act on ("wait for the
// command to finish, then save again"). Every Settings screen reads its save
// reply through here, so none shows "saved" for a refused save and none hides
// the sentence behind a generic "failed".
//
// Classic script (window.hrSaveRefusal): the screens it serves are a mix of
// classic scripts and ES modules, and every one of them calls it only when the
// person saves, long after this file has loaded (index.html loads it first).
(function (root) {
    'use strict';

    /* The sentence to show for a save reply: '' when the save landed; the
     * server's own `message` when it gave one (never a 5xx's); the `error` of a 409;
     * otherwise `fallback` -- a 500's `error` is a raw exception, not for people.
     * Reads a CLONE of the reply, so the caller may still read the body. */
    async function hrSaveRefusal(response, fallback) {
        if (!response) return fallback;
        var body = null;
        try {
            body = typeof response.clone === 'function'
                ? await response.clone().json()
                : await response.json();
        } catch (e) {
            body = null;
        }
        return hrSaveRefusalOf(response.status, body, fallback);
    }

    /* The same judgement on a status and an already-read body. */
    function hrSaveRefusalOf(status, body, fallback) {
        var landed = status >= 200 && status < 300 && !(body && body.ok === false);
        if (landed) return '';
        if (status < 500 && body && typeof body.message === 'string' && body.message) {
            return body.message;
        }
        if (status === 409 && body && typeof body.error === 'string' && body.error) {
            return body.error;
        }
        return fallback;
    }

    root.hrSaveRefusal = hrSaveRefusal;
    root.hrSaveRefusalOf = hrSaveRefusalOf;
})(typeof window !== 'undefined' ? window : globalThis);
