/* presenter.js: presenter view, for when the instructor is looking at the
   screen, across a desk or over a shared screen.

   One toggle in the app header (not in #headerActions, which every area
   rewrites), remembered in this browser, with Alt+P as its shortcut. It only
   sets a class on <body>; presenter.css does the rest: a step larger type,
   more room for before and after, and the details only the designer needs
   (folder paths on this computer, the model picker, the token button, the
   job log) out of the way. Nothing here changes Canvas, and printing is
   untouched.

   Presenter view is also always the light theme, because it is for shared
   screens and dark was hard to read on a room TV; leaving it puts the
   designer's own theme back. theme.js (loaded in <head>) owns the theme; this
   file adds its control, a labelled Theme select, beside the toggle. */
(function () {
  'use strict';

  const KEY = 'cf.presenterView';
  const CLASS = 'presenting';
  const ON_LABEL = 'Leave presenter view';
  const OFF_LABEL = 'Presenter view';

  function stored() {
    try { return localStorage.getItem(KEY) === '1'; }
    catch (_) { return false; }                   // private mode: off by default
  }
  function remember(on) {
    try { localStorage.setItem(KEY, on ? '1' : '0'); }
    catch (_) { /* private mode: this tab only */ }
  }

  /* The theme words, as the select shows them and as they are announced.
     Words, not a sun and a moon: a pictogram has no name to read out. */
  const THEME_WORDS = { match: 'Match this computer', light: 'Light', dark: 'Dark' };
  const THEME_SAID = {
    match: 'Theme matches this computer',
    light: 'Light theme on',
    dark: 'Dark theme on',
  };

  let button = null;
  let marker = null;
  let themePick = null;
  let themeSel = null;

  function theme() { return (window.Studio && window.Studio.theme) || null; }

  function isOn() { return document.body.classList.contains(CLASS); }

  function paint(on) {
    document.body.classList.toggle(CLASS, on);
    // Light while presenting, the designer's own choice again after.
    const t = theme();
    if (t) t.forceLight(on);
    if (button) {
      button.setAttribute('aria-pressed', String(on));
      button.textContent = on ? ON_LABEL : OFF_LABEL;
      button.classList.toggle('on', on);
      button.title = (on
        ? 'Back to the full screen: normal type, every detail shown, and your own theme again.'
        : 'Larger type for an instructor watching, with details only you need set aside. '
          + 'Always the light theme while it is on, because it is for shared screens.')
        + ' Shortcut: Alt+P.';
    }
    if (marker) marker.hidden = !on;
  }

  function setPresenting(on, opts = {}) {
    on = !!on;
    paint(on);
    remember(on);
    if (opts.quiet) return;
    const said = on
      ? 'Presenter view is on. The type is larger, the theme is light for a shared screen, '
        + 'and details only you need are set aside.'
      : 'Presenter view is off. Your own theme is back.';
    if (typeof announce === 'function') announce(said);
  }

  function setTheme(value) {
    const t = theme();
    if (!t) return;
    const now = t.set(value);
    if (themeSel) themeSel.value = now;
    if (typeof announce === 'function') announce(THEME_SAID[now]);
  }

  /* A real <select> inside its <label>: its name is "Theme", the keyboard
     works as it does on any select, and the chosen option is the one marked
     selected. Hidden while presenting, when the theme is always light and the
     choice would change nothing on screen; presenter.css does that. */
  function mountTheme(header, before) {
    const t = theme();
    if (!t || document.getElementById('themePick')) return;
    themePick = document.createElement('label');
    themePick.className = 'modelPick themePick';
    themePick.id = 'themePick';
    themePick.title = 'Kept on this computer. Presenter view is always light.';
    themePick.appendChild(document.createTextNode('Theme '));

    themeSel = document.createElement('select');
    themeSel.className = 'termSel';
    themeSel.id = 'themeSel';
    t.CHOICES.forEach(value => {
      const opt = document.createElement('option');
      opt.value = value;
      opt.textContent = THEME_WORDS[value];
      themeSel.appendChild(opt);
    });
    themeSel.value = t.choice;
    themeSel.addEventListener('change', () => setTheme(themeSel.value));
    themePick.appendChild(themeSel);

    if (before) header.insertBefore(themePick, before);
    else header.appendChild(themePick);
  }

  function toggle() { setPresenting(!isOn()); }

  /* The toggle and the marker live in the header itself, before the job dock,
     so no area repaint ever takes them away. */
  function mount() {
    const header = document.querySelector('body > header');
    if (!header || document.getElementById('presenterToggle')) return;
    marker = document.createElement('span');
    marker.className = 'presMark';
    marker.id = 'presenterMark';
    // The button already says the state (aria-pressed and its label); this is
    // the same fact for the eye, so it is not read twice.
    marker.setAttribute('aria-hidden', 'true');
    marker.textContent = 'Presenter view';
    marker.hidden = true;

    button = document.createElement('button');
    button.type = 'button';
    button.id = 'presenterToggle';
    button.className = 'btn sm presToggle';
    button.setAttribute('aria-pressed', 'false');
    button.setAttribute('aria-keyshortcuts', 'Alt+P');
    button.textContent = OFF_LABEL;
    button.addEventListener('click', toggle);

    const found = document.getElementById('jobDock') || document.getElementById('status');
    const before = found && found.parentNode === header ? found : null;
    mountTheme(header, before);
    if (before) {
      header.insertBefore(marker, before);
      header.insertBefore(button, before);
    } else {
      header.appendChild(marker);
      header.appendChild(button);
    }
  }

  /* Alt+P from anywhere. A key that would type a character into a field (the
     Option key on a Mac does) is left to the field. */
  document.addEventListener('keydown', ev => {
    if (!ev.altKey || ev.ctrlKey || ev.metaKey || ev.shiftKey) return;
    if (ev.code !== 'KeyP' && ev.key !== 'p' && ev.key !== 'P') return;
    const t = ev.target;
    const typing = t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName || ''));
    if (typing && ev.key && ev.key.length === 1 && ev.key.toLowerCase() !== 'p') return;
    ev.preventDefault();
    toggle();
  });

  mount();
  paint(stored());

  window.Studio = window.Studio || {};
  window.Studio.presenter = {
    set: on => setPresenting(on), toggle, setTheme, get on() { return isOn(); },
  };
})();
