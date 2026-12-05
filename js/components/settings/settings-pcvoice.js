/*
 * Settings > Speech > PC voice: the setup guide (localvoice D4, D5, D7, D10).
 * Built like the Tailscale guide (settings-tailscale.js): numbered steps, a
 * pill per step read live from this PC through GET /api/localvoice, and a
 * self-refresh while the guide is open (every FAST_MS while something is
 * being set up, every SLOW_MS otherwise), stopping once it is closed.
 *
 *   1. Install the voice engine   -- POST /api/localvoice/install
 *   2. Download the voice         -- POST /api/localvoice/download
 *   3. Play a test sentence on this PC   (window.PcVoice.playTest)
 *   4. Play it on your phone      -- only while phone mode is on
 *
 * Nothing downloads without a button that states what and how big, and each
 * step names its licences before its button (D5, D7, D10). Every start and
 * every Remove asks once first. A step is green only when it is truly done:
 * the engine found, the voice file whole, the test sentence finished on that
 * device with both present. Setup runs from the PC; on the phone the guide
 * shows the same checks and the phone's own test sentence.
 *
 * Every read also tells window.PcVoice to re-read, so the default voice
 * follows the guide (D1 amended: the PC voice reads once step 3 -- or 4 on
 * the phone -- is green on this device).
 *
 * Plan: docs/PLANS/ide-phone/2026-09-22-localvoice-a-free-pc-voice-for-desktop-and-phone.md
 */
'use strict';

const STATUS_URL = '/api/localvoice';
const FAST_MS = 1000;
const SLOW_MS = 5000;
const NEVER_SHOWN_TRIES = 3;

const PILL_TEXT = Object.freeze({
    'done': 'Done',
    'not-yet': 'Not yet',
    'working': 'Working',
    'checking': 'Checking',
    'cannot': 'Not available',
    'cannot-detect': 'Can\'t detect'
});

const INTRO_READY = 'The PC voice is ready on this device. Replies are read in it unless you choose Browser voice above.';
const INTRO_NOT_YET = 'A natural voice made on this PC, free and private. Until these steps are green on this device, this device\'s own voice reads.';
const FAILED = 'Could not read the PC voice\'s setup just now. Press Check again in a moment.';
const ON_PHONE = 'You are on your phone. Steps 1 and 2 run on the PC: open Settings > Speech there.';

function mb(bytes) {
    var n = Number(bytes);
    if (!isFinite(n) || n <= 0) return '';
    return 'about ' + Math.max(1, Math.round(n / 1e6)) + ' MB';
}

function licenceLine(licences, match) {
    var parts = (licences || []).filter(function (l) { return match(l.licence); })
        .map(function (l) { return l.what + ' (' + l.licence + ')'; });
    return parts.length ? 'Licences: ' + parts.join('; ') + '.' : '';
}

function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
}

function empty(node) {
    while (node.children && node.children.length) node.removeChild(node.children[0]);
}

function button(label, name, extra) {
    var b = el('button', 'hr-pcvoice-button' + (extra ? ' ' + extra : ''), label);
    b.setAttribute('type', 'button');
    b.setAttribute('data-pcvoice-action', name);
    return b;
}

/* Status -> what each step shows. Null status = unread. */
function deriveSteps(s) {
    if (!s || typeof s !== 'object') {
        return { unread: true, pills: { engine: 'cannot-detect', model: 'cannot-detect', 'test-pc': 'cannot-detect' } };
    }
    var job = s.job || {};
    var played = s.played || {};
    var both = !!(s.engine_found && s.model_downloaded);
    var pills = {
        engine: !s.supported ? 'cannot'
            : (job.running && job.kind === 'install') ? 'working' : (s.engine_found ? 'done' : 'not-yet'),
        model: (job.running && job.kind === 'download') ? 'working' : (s.model_downloaded ? 'done' : 'not-yet'),
        'test-pc': both && played.pc ? 'done' : 'not-yet'
    };
    if (s.phone_mode_on || s.device === 'phone') pills['test-phone'] = both && played.phone ? 'done' : 'not-yet';
    return { status: s, job: job, both: both, onPhone: s.device === 'phone', pills: pills };
}

function stepSpecs(d) {
    var s = d.status || {};
    var sizes = s.sizes || {};
    var list = [
        { id: 'engine', title: 'Install the voice engine on this PC',
            help: 'A small program that turns text into speech, in its own folder (' + (s.folder || 'on this PC')
                + '). Download ' + mb(sizes.engine_download) + ', ' + mb(sizes.engine_disk) + ' on this PC.',
            licence: licenceLine(s.licences, function (l) { return /GPL/.test(l); }) },
        { id: 'model', title: 'Download the voice',
            help: 'The Kokoro voice: 54 voices in 9 languages. Download ' + mb(sizes.model_download) + '.',
            licence: licenceLine(s.licences, function (l) { return /Apache/.test(l); }) },
        { id: 'test-pc', title: 'Play a test sentence on this PC',
            help: 'Turns green once the sentence has played to the end '
                + (d.onPhone ? 'on the PC.' : 'here.') }
    ];
    if (d.pills && d.pills['test-phone']) {
        list.push({ id: 'test-phone', title: 'Play it on your phone',
            help: d.onPhone ? 'Press Play here. It turns green once the sentence has played to the end on this phone.'
                : 'Open Settings > Speech on your phone and press Play test sentence there. The phone gets the voice from this PC.' });
    }
    return list;
}

/* ---- painting ---------------------------------------------------------- */

function paintConfirm(step, host, kind, lines, goLabel) {
    var box = el('div', 'hr-pcvoice-confirm');
    box.setAttribute('data-pcvoice-confirm', kind);
    box.setAttribute('role', 'group');
    lines.forEach(function (line) { if (line) box.appendChild(el('p', 'hr-pcvoice-confirm-line', line)); });
    var row = el('div', 'hr-pcvoice-buttons');
    var go = button(goLabel, 'confirm', kind === 'remove' ? 'hr-pcvoice-button--danger' : 'hr-pcvoice-button--primary');
    go.addEventListener('click', function () { confirmed(host, kind); });
    var no = button('Cancel', 'cancel-confirm');
    no.addEventListener('click', function () { host.__pcAsk = null; repaint(host); });
    row.appendChild(go);
    row.appendChild(no);
    box.appendChild(row);
    step.appendChild(box);
}

function confirmLines(kind, s) {
    var sizes = s.sizes || {};
    if (kind === 'install') {
        return ['This downloads ' + mb(sizes.engine_download) + ' (Python 3.12 and the voice engine) and uses '
            + mb(sizes.engine_disk) + ' on this PC.', licenceLine(s.licences, function (l) { return /GPL/.test(l); }),
            'Every file is checked against its known fingerprint before it is used.'];
    }
    if (kind === 'download') {
        return ['This downloads the Kokoro voice, ' + mb(sizes.model_download) + '.',
            licenceLine(s.licences, function (l) { return /Apache/.test(l); })];
    }
    return ['This deletes the voice engine and the voice from this PC (' + (s.folder || 'its folder')
        + '). Your speech settings stay. You can set it up again later.'];
}

function paintProgress(step, job) {
    var wrap = el('div', 'hr-pcvoice-progress-wrap');
    wrap.appendChild(el('p', 'hr-pcvoice-phase', job.phase || 'Working...'));
    /* Rounded, but never 100 while it still runs. */
    var pct = job.total > 0 ? Math.min(99, Math.round((job.done / job.total) * 100)) : 0;
    var bar = el('div', 'hr-pcvoice-progress');
    bar.setAttribute('data-pcvoice-progress', '1');
    bar.setAttribute('role', 'progressbar');
    bar.setAttribute('aria-valuemin', '0');
    bar.setAttribute('aria-valuemax', '100');
    bar.setAttribute('aria-valuenow', String(pct));
    bar.setAttribute('aria-label', job.phase || 'Progress');
    var fill = el('div', 'hr-pcvoice-progress-fill');
    fill.style.width = pct + '%';
    bar.appendChild(fill);
    wrap.appendChild(bar);
    var stop = button('Stop', 'stop');
    stop.addEventListener('click', function () { post(wrap.__host, 'cancel'); });
    wrap.appendChild(stop);
    step.appendChild(wrap);
    return wrap;
}

function paintProblem(step, text) {
    var p = el('p', 'hr-pcvoice-problem', text);
    p.setAttribute('data-pcvoice-problem', '1');
    p.setAttribute('role', 'status');
    step.appendChild(p);
}

/* The job's step: its progress while it runs, its problem once it failed. */
function paintJob(step, host, d, kind, startLabel) {
    var s = d.status;
    var job = d.job;
    if (job.running && job.kind === kind) {
        paintProgress(step, job).__host = host;
        return;
    }
    if (!job.running && job.kind === kind && job.problem) paintProblem(step, job.problem);
    if (host.__pcRefused && host.__pcRefused.kind === kind) paintProblem(step, host.__pcRefused.text);
    if (host.__pcAsk === kind) {
        paintConfirm(step, host, kind, confirmLines(kind, s), kind === 'install' ? 'Install' : 'Download');
        return;
    }
    var b = button(startLabel, kind, 'hr-pcvoice-button--primary');
    if (job.running) b.disabled = true;
    b.addEventListener('click', function () { host.__pcAsk = kind; host.__pcRefused = null; repaint(host); });
    step.appendChild(b);
}

function paintTest(step, host, d, which) {
    var busy = host.__pcPlaying === which;
    var b = button(busy ? 'Playing...' : 'Play test sentence', 'play-' + which);
    if (busy || !d.both || (d.job && d.job.running)) b.disabled = true;
    b.addEventListener('click', function () { playTest(host, which); });
    step.appendChild(b);
    if (host.__pcTestProblem && host.__pcTestProblem.which === which) paintProblem(step, host.__pcTestProblem.text);
}

function paintStepBody(step, spec, host, d) {
    var s = d.status || {};
    if (spec.licence) {
        var lic = el('p', 'hr-pcvoice-licence', spec.licence);
        lic.setAttribute('data-pcvoice-licence', '1');
        step.appendChild(lic);
    }
    if (d.unread) return;
    if (spec.id === 'engine') {
        if (!s.supported) {
            var why = el('p', 'hr-pcvoice-unsupported', s.unsupported_reason || 'The PC voice cannot run on this PC.');
            why.setAttribute('data-pcvoice-unsupported', '1');
            step.appendChild(why);
        } else if (!d.onPhone && !s.engine_found) {
            paintJob(step, host, d, 'install', 'Install the voice engine (' + mb((s.sizes || {}).engine_download) + ' download)');
        }
    }
    if (spec.id === 'model' && s.supported && !d.onPhone && !s.model_downloaded) {
        paintJob(step, host, d, 'download', 'Download the voice (' + mb((s.sizes || {}).model_download) + ')');
    }
    if (spec.id === 'test-pc' && !d.onPhone && s.supported) paintTest(step, host, d, 'pc');
    if (spec.id === 'test-phone' && d.onPhone) paintTest(step, host, d, 'phone');
}

function paintStep(list, spec, index, pill, host, d) {
    var step = el('li', 'hr-pcvoice-step');
    step.setAttribute('data-pcvoice-step', spec.id);
    var head = el('div', 'hr-pcvoice-step-head');
    head.appendChild(el('span', 'hr-pcvoice-step-num', String(index + 1)));
    head.appendChild(el('span', 'hr-pcvoice-step-title', spec.title));
    var badge = el('span', 'hr-pcvoice-pill hr-pcvoice-pill--' + pill, PILL_TEXT[pill] || pill);
    badge.setAttribute('data-pcvoice-pill', '1');
    badge.setAttribute('data-pill', pill);
    head.appendChild(badge);
    step.appendChild(head);
    step.appendChild(el('p', 'hr-pcvoice-help', spec.help));
    paintStepBody(step, spec, host, d);
    list.appendChild(step);
}

function paintRemove(guide, host, d) {
    var s = d.status;
    if (!s || d.onPhone || !(s.engine_found || s.model_downloaded)) return;
    var foot = el('div', 'hr-pcvoice-foot');
    if (host.__pcAsk === 'remove') {
        paintConfirm(foot, host, 'remove', confirmLines('remove', s), 'Remove');
    } else {
        var b = button('Remove the PC voice', 'remove');
        if (d.job && d.job.running) b.disabled = true;
        b.addEventListener('click', function () { host.__pcAsk = 'remove'; repaint(host); });
        foot.appendChild(b);
    }
    if (host.__pcRefused && host.__pcRefused.kind === 'remove') paintProblem(foot, host.__pcRefused.text);
    guide.appendChild(foot);
}

function paintGuide(host, d, opts) {
    opts = opts || {};
    empty(host);
    var guide = el('div', 'hr-pcvoice-guide');
    guide.setAttribute('data-pcvoice-guide', '1');
    var top = el('div', 'hr-pcvoice-top');
    var s = d.status || {};
    var intro = el('p', 'hr-pcvoice-intro', opts.failed ? FAILED
        : (d.onPhone && !s.ready_here ? ON_PHONE : (s.ready_here ? INTRO_READY : INTRO_NOT_YET)));
    intro.setAttribute('data-pcvoice-intro', '1');
    intro.setAttribute('aria-live', 'polite');
    top.appendChild(intro);
    var again = button(opts.checking ? 'Checking...' : 'Check again', 'recheck', 'hr-pcvoice-recheck');
    again.addEventListener('click', function () { loadAndRender(host, host.__pcFetch); });
    top.appendChild(again);
    guide.appendChild(top);
    var list = el('ol', 'hr-pcvoice-steps');
    stepSpecs(d).forEach(function (spec, i) {
        paintStep(list, spec, i, opts.checking ? 'checking' : d.pills[spec.id], host, d);
    });
    guide.appendChild(list);
    paintRemove(guide, host, d);
    host.appendChild(guide);
    host.__pcDerived = d;
    host.__pcOpts = opts;
    host.__pcView = JSON.stringify({ s: d.status || null, o: opts, a: host.__pcAsk, p: host.__pcPlaying,
        r: host.__pcRefused, t: host.__pcTestProblem });
    return guide;
}

function repaint(host) {
    return paintGuide(host, host.__pcDerived || deriveSteps(null), host.__pcOpts || {});
}

/* ---- reading and acting -------------------------------------------------- */

function defaultFetch(url, init) {
    return window.fetch(url, init);
}

function tellPlayer() {
    var pc = typeof window !== 'undefined' ? window.PcVoice : null;
    if (pc && typeof pc.refresh === 'function') {
        try { Promise.resolve(pc.refresh()).catch(function () {}); } catch (_e) { /* the player is optional */ }
    }
}

function readView(host) {
    return Promise.resolve()
        .then(function () { return host.__pcFetch(STATUS_URL, { cache: 'no-store', credentials: 'same-origin' }); })
        .then(function (res) {
            if (!res || !res.ok) throw new Error('status ' + (res && res.status));
            return res.json();
        })
        .then(function (body) { tellPlayer(); return { derived: deriveSteps(body), opts: {} }; },
            function () { return { derived: deriveSteps(null), opts: { failed: true } }; });
}

function post(host, verb) {
    host.__pcAsk = null;
    host.__pcRefused = null;
    return Promise.resolve()
        .then(function () {
            return host.__pcFetch(STATUS_URL + '/' + verb, { method: 'POST', credentials: 'same-origin',
                headers: { 'Content-Type': 'application/json' }, body: '{}' });
        })
        .then(function (res) {
            return Promise.resolve(res && typeof res.json === 'function' ? res.json() : null).then(function (body) {
                if (!res.ok || (body && body.ok === false)) {
                    host.__pcRefused = { kind: verb, text: (body && body.problem) || 'That did not work. Press Check again.' };
                }
                if (body && typeof body === 'object' && body.job) {
                    tellPlayer();
                    paintGuide(host, deriveSteps(body), {});
                } else {
                    repaint(host);
                }
            });
        }, function () {
            host.__pcRefused = { kind: verb, text: 'Could not reach HyperRelay. Press Check again.' };
            repaint(host);
        });
}

function confirmed(host, kind) {
    return post(host, kind);
}

function playTest(host, which) {
    var pc = window.PcVoice;
    if (!pc || typeof pc.playTest !== 'function' || host.__pcPlaying) return Promise.resolve();
    host.__pcPlaying = which;
    host.__pcTestProblem = null;
    repaint(host);
    return Promise.resolve(pc.playTest()).then(function (result) { return result || { ok: false }; },
        function (err) { return { ok: false, problem: (err && err.message) || '' }; })
        .then(function (result) {
            host.__pcPlaying = null;
            if (!result.ok) {
                host.__pcTestProblem = { which: which, text: result.problem || 'The test sentence did not play.' };
            }
            return readView(host).then(function (view) { paintGuide(host, view.derived, view.opts); });
        });
}

/* ---- the self-refresh (the Tailscale guide's pattern) ----------------------- */

function defaultSchedule(fn, ms) {
    var t = setTimeout(fn, ms);
    if (t && typeof t.unref === 'function') t.unref();
    return t;
}

function onPage(host) {
    if (typeof host.isConnected === 'boolean') return host.isConnected;
    var root = typeof document !== 'undefined' ? document.body : null;
    return !!(root && typeof root.contains === 'function' && root.contains(host));
}

function stillWanted(host) {
    if (onPage(host)) { host.__pcShown = true; return true; }
    if (host.__pcShown) return false;
    host.__pcTries = (host.__pcTries || 0) + 1;
    return host.__pcTries <= NEVER_SHOWN_TRIES;
}

function running(host) {
    var d = host.__pcDerived;
    return !!(d && d.job && d.job.running);
}

function scheduleRefresh(host, loop) {
    host.__pcSchedule(function () { return refreshTick(host, loop); }, running(host) ? FAST_MS : SLOW_MS);
}

function refreshTick(host, loop) {
    if (host.__pcLoop !== loop || !stillWanted(host)) return Promise.resolve();
    var doc = typeof document !== 'undefined' ? document : null;
    if ((doc && doc.hidden) || host.__pcAsk || host.__pcPlaying) {
        scheduleRefresh(host, loop);
        return Promise.resolve();
    }
    return readView(host).then(function (view) {
        if (host.__pcLoop !== loop) return;
        var key = JSON.stringify({ s: view.derived.status || null, o: view.opts, a: host.__pcAsk,
            p: host.__pcPlaying, r: host.__pcRefused, t: host.__pcTestProblem });
        if (key !== host.__pcView) paintGuide(host, view.derived, view.opts);
        scheduleRefresh(host, loop);
    });
}

/* Paint "checking" now, then the live answer; then keep it fresh while it is
   open. opts.schedule stands in for setTimeout (tests). */
function loadAndRender(host, fetchImpl, opts) {
    host.__pcFetch = typeof fetchImpl === 'function' ? fetchImpl : (host.__pcFetch || defaultFetch);
    host.__pcSchedule = (opts && typeof opts.schedule === 'function') ? opts.schedule
        : (host.__pcSchedule || defaultSchedule);
    var loop = (host.__pcLoop || 0) + 1;
    host.__pcLoop = loop;
    host.__pcShown = onPage(host);
    host.__pcTries = 0;
    paintGuide(host, deriveSteps(null), { checking: true });
    return readView(host).then(function (view) {
        paintGuide(host, view.derived, view.opts);
        scheduleRefresh(host, loop);
    });
}

export { FAST_MS, SLOW_MS, deriveSteps, loadAndRender };
