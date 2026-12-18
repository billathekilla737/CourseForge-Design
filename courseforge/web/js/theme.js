/* theme.js: which palette the app wears, set before the first paint.

   Loaded from <head>, before the style sheets, without defer or async, so the
   attribute is on <html> before anything is drawn and there is no flash of
   the wrong theme. The page's Content-Security-Policy refuses inline scripts,
   which is why this is a file of its own.

   It touches nothing but <html>: <body> does not exist yet when it runs.

   The choice is kept on this computer (localStorage, key cf.theme):
   - "match" (the default, stored as nothing): follow the computer's own
     light or dark setting; no attribute, style.css's media query decides;
   - "light": data-theme="light", light even on a computer set to dark;
   - "dark":  data-theme="dark", dark even on a computer set to light.

   Presenter view is for shared screens (a room TV, a projector), where dark
   was hard to read, so while it is on the app is light whatever the choice.
   presenter.js remembers presenter view under cf.presenterView; reading it
   here too means a reload in presenter view comes up light from the first
   frame. Leaving presenter view puts the designer's own choice back. */
(function () {
  'use strict';

  const KEY = 'cf.theme';
  const PRESENTER_KEY = 'cf.presenterView';
  const ATTR = 'data-theme';
  const root = document.documentElement;

  function read(key) {
    try { return localStorage.getItem(key); }
    catch (_) { return null; }                    // private mode: the default
  }
  function clean(value) {
    return value === 'light' || value === 'dark' ? value : 'match';
  }

  let choice = clean(read(KEY));
  let forcedLight = read(PRESENTER_KEY) === '1';

  function shown() { return forcedLight ? 'light' : choice; }

  function apply() {
    const t = shown();
    if (t === 'match') root.removeAttribute(ATTR);
    else root.setAttribute(ATTR, t);
  }

  apply();

  function set(value) {
    choice = clean(value);
    try {
      if (choice === 'match') localStorage.removeItem(KEY);
      else localStorage.setItem(KEY, choice);
    } catch (_) { /* private mode: this tab only */ }
    apply();
    return choice;
  }

  function forceLight(on) {
    forcedLight = !!on;
    apply();
  }

  window.Studio = window.Studio || {};
  window.Studio.theme = {
    KEY,
    CHOICES: ['match', 'light', 'dark'],
    set,
    forceLight,
    get choice() { return choice; },
    get shown() { return shown(); },
    get forcedLight() { return forcedLight; },
  };
})();
