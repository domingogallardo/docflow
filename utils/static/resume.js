(function () {
  if (window.self !== window.top) return;

  function rememberPage() {
    if (document.visibilityState !== 'visible') return;
    fetch('/api/last-page', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path: location.pathname, visited_at: Date.now() }),
      keepalive: true
    }).catch(function () {});
  }

  rememberPage();
  document.addEventListener('visibilitychange', rememberPage);
  window.addEventListener('pageshow', function (event) {
    if (event.persisted) rememberPage();
  });
})();
