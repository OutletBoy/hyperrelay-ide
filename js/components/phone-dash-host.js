(function () {
    'use strict';
    var state = { src: '' };
    var MISSING = 'Open Phone mode and use the Loop code -- the dashboard is that page.';

    function withEmbed(url) {
        if (!url) { return ''; }
        return url + (url.indexOf('?') >= 0 ? '&' : '?') + 'embed=sheet';
    }

    function paint() {
        var body = document.getElementById('hr-sheet-body');
        if (!body) { return; }
        if (document.body.getAttribute('data-sheet') !== 'dashboard') { return; }
        body.innerHTML = '';
        if (!state.src) {
            var p = document.createElement('p');
            p.id = 'hr-dash-missing';
            p.textContent = MISSING;
            body.appendChild(p);
            return;
        }
        var frame = document.createElement('iframe');
        frame.id = 'hr-dash-frame';
        frame.setAttribute('title', 'Loop dashboard');
        frame.src = withEmbed(state.src);
        frame.setAttribute('style', 'width:100%;height:100%;border:0;');
        body.appendChild(frame);
    }

    function setSrc(url) {
        state.src = url || '';
        paint();
    }

    function fromPhoneMode() {
        var mode = window.PhoneMode && window.PhoneMode.get && window.PhoneMode.get();
        if (mode && mode.loop_url && !state.src) { setSrc(mode.loop_url); }
        else { paint(); }
    }

    var observer = new MutationObserver(function () { fromPhoneMode(); });
    document.addEventListener('DOMContentLoaded', function () {
        observer.observe(document.body, { attributes: true, attributeFilter: ['data-sheet'] });
        fromPhoneMode();
    });

    window.PhoneDashHost = {
        setSrc: setSrc,
        src: function () { return state.src || ''; },
        missing: function () { return !state.src; }
    };
})();
