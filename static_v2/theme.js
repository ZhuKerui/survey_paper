// Apply the theme before styles load so a saved dark preference never flashes white.
(() => {
  const key = 'paper-atlas-v2-theme';
  const system = window.matchMedia?.('(prefers-color-scheme: dark)');
  const validTheme = value => value === 'light' || value === 'dark' ? value : null;
  let preference = null;
  try { preference = validTheme(localStorage.getItem(key)); } catch {}

  function applyTheme() {
    const theme = preference || (system?.matches ? 'dark' : 'light');
    document.documentElement.dataset.theme = theme;
    const toggle = document.getElementById('theme-toggle');
    if (toggle) {
      toggle.checked = theme === 'dark';
      toggle.title = theme === 'dark' ? '切换至浅色主题' : '切换至深色主题';
    }
  }

  applyTheme();
  document.addEventListener('DOMContentLoaded', () => {
    applyTheme();
    document.getElementById('theme-toggle')?.addEventListener('change', event => {
      preference = event.target.checked ? 'dark' : 'light';
      applyTheme();
      try { localStorage.setItem(key, preference); } catch {}
    });
  });
  system?.addEventListener('change', () => { if (!preference) applyTheme(); });
  window.addEventListener('storage', event => {
    if (event.key === key || event.key === null) {
      preference = validTheme(event.newValue);
      applyTheme();
    }
  });
})();
