/*
 * provider-guide-data.js -- keypool-b2b: what each provider's step-by-step
 * guide on the API keys page says, and the pure rules that decide each
 * step's pill from what the page has loaded. The frame that draws it is
 * provider-guide.js; the pictures are provider-guide-pictures.js.
 *
 * Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-30-keypool-b2b-the-provider-guide.md
 * Guide: docs/Master-Project-Guide/rebuild/frontend/provider-guide.md
 *
 * ONE ENTRY PER PROVIDER, keyed by the saved-key store's id (the ids of
 * DETECTION_TABLE through store_provider: anthropic, google, vertex, xai,
 * openai, deepseek). Each was written from that provider's own docs page,
 * read 2026-10-30 and linked in the entry (`docs`). A provider with no entry
 * gets the plain three-step frame (guideFor), never a crash; the test
 * tests/settings_redesign/test_provider_guide.py fails while a DETECTION_TABLE
 * row has no entry here.
 *
 * A STEP'S PILL is read from the page's own lists (the keys and the key
 * pools), never guessed:
 *   key-saved    Done once a key of this provider is saved (alone or in a pool)
 *   key-works    Done once one of them passed its last check
 *   works-proves a step only the provider can see (an account, billing):
 *                Done once a key works, else "Can't tell yet"
 *   project-set  Done once a Google Cloud pool key carries its project; a
 *                single Google Cloud key keeps its project on its model:
 *                "On the model"
 *   pool-made    Done once a key pool of this provider holds two keys; a pool of
 *                one key says "Add a second key" (it is made, but rotates nothing);
 *                else "Optional"
 *   (none)       no pill: the free-trial tab, which HyperRelay cannot see
 *
 * A FAILED STEP: a refusal names what failed ('key', 'project', 'credit'),
 * and the guide opens at the first step whose `fixes` lists it (else step 1).
 * A refusal's `kind` (the server's REFUSAL_KINDS, agent_key_pools.py) says
 * whose fault it was: KEY_REFUSALS open the guide; a PASSING one (the provider
 * did not answer, HyperRelay cannot check those keys yet, the paste is not a
 * key) or a kind this page
 * does not know opens nothing; no kind at all (an older server) reads as today.
 * The mark on that step stays until the list shows the failure fixed
 * (proofOf: something works, or carries its project, that did not before).
 */
'use strict';

var PILL_TEXT = Object.freeze({
    'done': 'Done',
    'not-yet': 'Not yet',
    'unknown': 'Can\'t tell yet',
    'optional': 'Optional',
    'on-model': 'On the model',
    'add-second': 'Add a second key',   // a pool of one key: made, but nothing to rotate to
    'fix': 'Fix this'   // the step that fixes what just failed (provider-guide.js)
});

/* The steps every provider shares, said once. */
function pasteStep(label, extra) {
    return Object.assign({
        id: 'paste', title: 'Paste the key here',
        help: 'Press Add a key above, paste the key and pick ' + label + '. HyperRelay keeps it on this PC '
            + 'and never shows it again.',
        picture: 'paste-key', check: 'key-saved', fixes: ['key']
    }, extra || {});
}

function checkStep(extra) {
    return Object.assign({
        id: 'check', title: 'Check that it works',
        help: 'Press Check key on the key\'s row. Done turns green here when the provider says yes.',
        check: 'key-works', fixes: []
    }, extra || {});
}

var FREE_TIER_NOTE = 'Google AI Studio keys have a free tier with limited models and rate limits. On the free '
    + 'tier Google may use what you send to improve its products; on a paid tier it does not. A pool of free '
    + 'keys is still the free tier.';

var GOOGLE_AI = {
    id: 'google', label: 'Google AI Studio',
    blurb: 'Gemini with a key from Google AI Studio. Free tier, with limits.',
    docs: { href: 'https://ai.google.dev/gemini-api/docs/api-key', text: 'Google\'s page on Gemini API keys' },
    tabs: [{ id: 'setup', label: 'Set up', steps: [
        { id: 'make-key', title: 'Make a key in Google AI Studio',
            help: 'Sign in with your Google account and press Create API key. The first time, Google makes a '
                + 'project and a key for you once you accept its terms. Every key belongs to a Google Cloud project.',
            note: 'No Create API key button? The project is not yours to make keys in: ask its administrator, or '
                + 'pick a project of your own.',
            link: { href: 'https://aistudio.google.com/app/apikey', text: 'Open Google AI Studio' },
            picture: 'make-key', check: 'key-saved', fixes: ['key'] },
        pasteStep('Google AI Studio'),
        checkStep({ help: 'Press Check key on the key\'s row. Google turns down a key with no restriction: if '
            + 'yours is refused, restrict it to the Gemini API in Google AI Studio or the Google Cloud console, '
            + 'then check again.', fixes: ['credit'] }),
        { id: 'pool', title: 'Optional: put several keys in a key pool',
            help: 'Press Make a key pool and add your keys. A model on the pool uses one key at a time and moves '
                + 'to the next when a key reaches its limit.',
            note: FREE_TIER_NOTE,
            link: { href: 'https://ai.google.dev/gemini-api/docs/pricing', text: 'Google\'s Gemini API pricing' },
            picture: 'key-pool', check: 'pool-made', fixes: [] }
    ] }]
};

/* The free trial (brief point 30): Google's terms as SUPERVISOR read them at
 * Google's own pages on 2026-10-30 (both "Last updated 2026-10-27/28 UTC"),
 * stated plainly; no other figure is written here. */
var TRIAL_PAGE = 'https://docs.cloud.google.com/free/docs/free-cloud-features';

var TRIAL_TAB = {
    id: 'trial', label: 'Get the free trial',
    intro: 'This is Google\'s offer, not HyperRelay\'s, and Google may change it. What Google\'s page said on '
        + '30 October 2026:',
    footer: { href: TRIAL_PAGE, text: 'Read the current terms on Google\'s free trial page' },
    steps: [
        { id: 'who', title: 'Check that you can get it',
            help: 'The trial is for new customers: you have never paid for Google Cloud, Google Maps Platform or '
                + 'Firebase, and never had the free trial before.' },
        { id: 'sign-up', title: 'Sign up with a payment method',
            help: 'Google asks for a card or another payment method when you sign up. It may hold $0 to $1 for a '
                + 'moment to check it. That hold is not a charge.',
            link: { href: TRIAL_PAGE, text: 'Open Google\'s free trial page' } },
        { id: 'credit', title: 'Use the $300 credit for Gemini through Google Cloud',
            help: 'You get $300 of credit to spend within 90 days. It pays for Gemini through Google Cloud '
                + '(Vertex AI); it cannot pay for Gemini API costs in Google AI Studio. So make your key in '
                + 'Google Cloud, as the Set up tab shows.',
            picture: 'trial-timeline' },
        { id: 'end', title: 'Know how it ends',
            help: 'Nothing is charged during the trial, and it does not turn into a paid account by itself. It '
                + 'ends when the credit is spent or 90 days pass, unless you upgrade. Then what you made stops, '
                + 'and it is deleted 30 days later.' }
    ]
};

var PROJECT_NOTE = 'In a key pool each key carries its own project, and that is the one used. A model you move '
    + 'onto a pool keeps the project box it had, unused while it is on the pool.';

var GOOGLE_CLOUD = {
    id: 'vertex', label: 'Google Vertex AI',
    blurb: 'Gemini through Google Cloud, billed to your Google Cloud account. Free trial credit for new customers.',
    docs: { href: 'https://docs.cloud.google.com/vertex-ai/generative-ai/docs/start/api-keys',
        text: 'Google Cloud\'s page on API keys' },
    tabs: [{ id: 'setup', label: 'Set up', steps: [
        { id: 'account', title: 'Have a Google Cloud account with billing',
            help: 'New to Google Cloud? The Get the free trial tab shows how to start with Google\'s trial credit. '
                + 'Already a customer? Your billing account is used.',
            check: 'works-proves', fixes: ['credit'] },
        { id: 'make-key', title: 'Make an API key',
            help: 'The quickest way is express mode in the Google Cloud console: it makes a key for you (for a '
                + '@gmail.com account). With a Workspace account, or to manage keys yourself, make one on the '
                + 'console\'s Credentials page; a Gemini key there is bound to a service account.',
            note: 'Google\'s pages now also call Vertex AI "Gemini Enterprise Agent Platform". It is the same place.',
            link: { href: 'https://console.cloud.google.com/apis/credentials', text: 'Open the Credentials page' },
            picture: 'make-key', check: 'key-saved', fixes: ['key'] },
        pasteStep('Google Vertex AI', { title: 'Paste the key and its project here',
            help: 'Press Add a key above and pick Google Vertex AI, or make a key pool. When HyperRelay asks for '
                + 'the Google Cloud project, type the project ID (like my-project-123) from the console\'s '
                + 'project picker.',
            note: PROJECT_NOTE, picture: 'project-box', check: 'project-set', fixes: ['project'] }),
        checkStep({ help: 'Press Check key on the key\'s row, or Check now on a pool\'s key. Google turns down a '
            + 'key with no restriction: if yours is refused, restrict it in the console, then check again.' })
    ] }, TRIAL_TAB]
};

/* The other providers, each from its own quick-start page (read 2026-10-30). */
function simpleGuide(spec) {
    var steps = (spec.before || []).concat([
        { id: 'make-key', title: spec.makeTitle, help: spec.makeHelp, link: spec.link, picture: 'make-key',
            check: 'key-saved', fixes: ['key'] },
        pasteStep(spec.label),
        checkStep({ help: 'Press Check key on the key\'s row. If it says the account is out of credit, add '
            + 'credit on ' + spec.label + '\'s billing page, then check again.', fixes: ['credit'] })
    ]);
    return { id: spec.id, label: spec.label, blurb: spec.blurb, docs: spec.docs,
        tabs: [{ id: 'setup', label: 'Set up', steps: steps }] };
}

var ANTHROPIC = simpleGuide({
    id: 'anthropic', label: 'Anthropic', blurb: 'Claude models, with a key from the Claude Console.',
    makeTitle: 'Make a key in the Claude Console',
    makeHelp: 'Sign in to the Claude Console and make a key on its API keys page. You choose the key\'s name '
        + 'and when it expires.',
    link: { href: 'https://platform.claude.com/settings/keys', text: 'Open the API keys page' },
    docs: { href: 'https://platform.claude.com/docs/en/api/overview', text: 'Anthropic\'s API overview' }
});

var OPENAI = simpleGuide({
    id: 'openai', label: 'OpenAI', blurb: 'GPT models, with a key from the OpenAI platform.',
    makeTitle: 'Make a key on the OpenAI platform',
    makeHelp: 'Sign in and create a key on the API keys page. Keep it somewhere safe until you paste it here.',
    link: { href: 'https://platform.openai.com/api-keys', text: 'Open the API keys page' },
    docs: { href: 'https://developers.openai.com/api/docs/quickstart', text: 'OpenAI\'s quickstart' }
});

var XAI = simpleGuide({
    id: 'xai', label: 'xAI', blurb: 'Grok models, with a key from the xAI console.',
    before: [{ id: 'account', title: 'Make an account and add credits',
        help: 'Sign up at console.x.ai, then load it with credits: the API needs them before it answers.',
        check: 'works-proves', fixes: ['credit'] }],
    makeTitle: 'Make a key on the API Keys page',
    makeHelp: 'In the xAI console, open API Keys and create a key.',
    link: { href: 'https://console.x.ai/team/default/api-keys', text: 'Open the API Keys page' },
    docs: { href: 'https://docs.x.ai/developers/quickstart', text: 'xAI\'s quickstart' }
});

var DEEPSEEK = simpleGuide({
    id: 'deepseek', label: 'DeepSeek', blurb: 'DeepSeek models, with a key from the DeepSeek platform.',
    makeTitle: 'Make a key on the DeepSeek platform',
    makeHelp: 'Sign in to the DeepSeek platform and create a key on its API keys page.',
    link: { href: 'https://platform.deepseek.com/api_keys', text: 'Open the API keys page' },
    docs: { href: 'https://api-docs.deepseek.com/', text: 'DeepSeek\'s API docs' }
});

var GUIDES = Object.freeze({
    anthropic: ANTHROPIC, google: GOOGLE_AI, vertex: GOOGLE_CLOUD, xai: XAI, openai: OPENAI, deepseek: DEEPSEEK
});

/* The plain frame for a provider with no entry (a row added to the table
 * later): three steps, the provider's own key page when the page knows one. */
function plainGuide(id, label, where) {
    var name = label || id || 'the provider';
    return simpleGuide({
        id: id, label: name, blurb: '',
        makeTitle: 'Make a key on ' + name + '\'s website',
        makeHelp: 'Sign in to ' + name + '\'s website and make an API key.',
        link: where ? { href: where, text: 'Open ' + name + '\'s key page' } : null,
        docs: null
    });
}

function guideFor(id, label, where) {
    if (Object.prototype.hasOwnProperty.call(GUIDES, id)) return GUIDES[id];
    var g = plainGuide(id, label, where);
    g.plain = true;
    return g;
}

/* What the page has loaded for one provider -> the facts the pills read. */
function factsFor(id, list) {
    var keys = (list && Array.isArray(list.keys) ? list.keys : []).filter(function (k) {
        return k && k.provider === id;
    });
    var pools = (list && Array.isArray(list.pools) ? list.pools : []).filter(function (p) {
        return p && p.provider === id;
    });
    var members = [];
    pools.forEach(function (p) { members = members.concat(Array.isArray(p.members) ? p.members : []); });
    return {
        saved: keys.length > 0 || members.length > 0,
        works: keys.some(function (k) { return !!(k.last_check && k.last_check.ok === true); })
            || members.some(function (m) { return !!(m && m.last_check && m.last_check.kind === 'ok'); }),
        poolMade: pools.some(function (p) { return Array.isArray(p.members) && p.members.length >= 2; }),
        poolStarted: pools.length > 0,
        poolProject: members.some(function (m) { return !!(m && m.vertex_project); }),
        singles: keys.length > 0
    };
}

function pillFor(check, facts) {
    switch (check) {
    case 'key-saved': return facts.saved ? 'done' : 'not-yet';
    case 'key-works': return facts.works ? 'done' : 'not-yet';
    case 'works-proves': return facts.works ? 'done' : 'unknown';
    case 'pool-made':
        if (facts.poolMade) return 'done';
        return facts.poolStarted ? 'add-second' : 'optional';
    case 'project-set':
        if (facts.poolProject) return 'done';
        return facts.singles ? 'on-model' : 'not-yet';
    default: return '';
    }
}

/* guide + the page's lists -> each tab's steps with their pills, and whether
 * the provider is set up (a key of it works). */
function deriveGuide(guide, list) {
    var facts = factsFor(guide.id, list);
    return {
        ready: facts.works,
        tabs: guide.tabs.map(function (tab) {
            return { id: tab.id, steps: tab.steps.map(function (s) { return pillFor(s.check, facts); }) };
        })
    };
}

/* The server's refusal kinds (agent_key_pools.py REFUSAL_KINDS, held equal by
 * test_provider_guide.py): the key's own fault, and the passing ones -- no
 * answer, a provider not checked yet, a paste that is not a key (malformed). */
var KEY_REFUSALS = Object.freeze(['refused', 'wrong_provider']);
var PASSING_REFUSALS = Object.freeze(['no_answer', 'unsupported', 'malformed']);

/* A refusal -> what failed: the project box, a key refused (400 on api_key;
 * a 409 is a key already saved, which no step fixes), or nothing. `kind`:
 * absent (an older server) reads as before; a KEY_REFUSALS kind is the key's
 * fault; any other -- passing, or one this page does not know -- is nothing. */
function failureOf(field, status, kind) {
    if (kind !== undefined && kind !== null && kind !== '' && KEY_REFUSALS.indexOf(kind) === -1) return '';
    if (field === 'vertex_project') return 'project';
    if (field === 'api_key' && status === 400) return 'key';
    return '';
}

/* -> {tab, step, index} of the step that fixes `failure` (else step 1 of the first tab). */
function stepForFailure(guide, failure) {
    for (var t = 0; t < guide.tabs.length; t++) {
        var steps = guide.tabs[t].steps;
        for (var i = 0; i < steps.length; i++) {
            if ((steps[i].fixes || []).indexOf(failure) !== -1) {
                return { tab: guide.tabs[t].id, step: steps[i].id, index: i };
            }
        }
    }
    return { tab: guide.tabs[0].id, step: guide.tabs[0].steps[0].id, index: 0 };
}

/* A Check key answer -> the failure a step fixes: a key the provider turned
 * down ('key'), an account out of credit ('credit'), or nothing (it works,
 * it needs a model, or the check did not finish -- no setup step fixes those). */
function failureOfCheck(check) {
    if (!check || check.ok === true) return '';
    if (check.kind === 'invalid') return 'key';
    if (check.kind === 'credits') return 'credit';
    return '';
}

/* What shows one provider's failure fixed: each key or pool key that works,
 * and for the project box each pool key carrying its project -- as ids, so a
 * re-read can tell what is NEW since the failure. `without`: a key id left
 * out (the key that just failed: its old answer may still be on the list). */
function proofOf(id, list, failure, without) {
    var out = [];
    (list && Array.isArray(list.keys) ? list.keys : []).forEach(function (k) {
        if (k && k.provider === id && k.id !== without && k.last_check && k.last_check.ok === true) {
            out.push('key:' + k.id);
        }
    });
    (list && Array.isArray(list.pools) ? list.pools : []).forEach(function (p) {
        if (!p || p.provider !== id) return;
        (Array.isArray(p.members) ? p.members : []).forEach(function (m, i) {
            if (!m) return;
            var mid = p.id + ':' + (m.id || i);
            if (m.last_check && m.last_check.kind === 'ok') out.push('member:' + mid);
            if (failure === 'project' && m.vertex_project) out.push('project:' + mid);
        });
    });
    return out;
}

/* A new pool's first key was refused: whose guide opens. The project box is
 * Google Vertex AI's; else the provider the key's shape names (the server's
 * prefix table; an AIza key reads as Google AI Studio); else none -- a key of
 * no known shape could be anyone's, and a wrong guide is worse than none. */
function newPoolGuide(field, shapeProvider) {
    if (field === 'vertex_project') return 'vertex';
    return typeof shapeProvider === 'string' ? shapeProvider : '';
}

export { GUIDES, PILL_TEXT, FREE_TIER_NOTE, PROJECT_NOTE, TRIAL_PAGE, KEY_REFUSALS, PASSING_REFUSALS, guideFor,
    factsFor, pillFor, deriveGuide, failureOf, failureOfCheck, newPoolGuide, proofOf, stepForFailure };
