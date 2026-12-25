'use strict';
// The app in a window of its own (start_window.py).  In a browser this file does nothing.
// A link that opens a new tab in a browser gets a second window; "Home" on the review page goes back to the first one.
(async () => {
  let own = false;
  try { own = (await (await fetch('/api/window')).json()).own; } catch (e) { }
  if (!own) return;
  new MutationObserver(() => fetch('/api/window/title', {method: 'POST', headers: {'Content-Type': 'application/json'},     // another language
    body: JSON.stringify({page: location.pathname, title: document.title})})).observe(document.querySelector('title'), {childList: true, characterData: true, subtree: true});
  document.addEventListener('click', async ev => {
    const a = ev.target.closest && ev.target.closest('a[href]');
    if (!a || ev.defaultPrevented) return;
    const page = a.getAttribute('href');
    if (page.startsWith('/') && (a.target === '_blank' || (location.pathname === '/review' && page.startsWith('/#')))) {
      ev.preventDefault();
      if (typeof saving !== 'undefined') await saving;         // review page: its window closes at once, the last marks first
      fetch('/api/window/open', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({page})});
    }
  });
})();
