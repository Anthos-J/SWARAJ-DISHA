// Runs before the page is drawn. A separate file, because the server's security rules refuse inline scripts.
try {
  if (localStorage.getItem('esds_atlas_theme_v1') === 'dark') {
    document.documentElement.classList.add('dark');
  }
} catch (e) {}

// The fonts load without holding up the page, then apply
(function () {
  var fonts = document.getElementById('web-fonts');
  function apply() {
    fonts.media = 'all';
  }
  if (fonts.sheet) apply();
  else fonts.addEventListener('load', apply);
})();
