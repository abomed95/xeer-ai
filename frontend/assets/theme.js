/* Xeer AI — thème clair/sombre partagé par toutes les pages.
   Chargé en <head> (sans defer) : le thème est appliqué avant le premier
   rendu, sans flash. Préférence enregistrée, sinon celle du système. */
(function () {
  var KEY = "xeer_theme";
  var root = document.documentElement;

  function initial() {
    try {
      var saved = localStorage.getItem(KEY);
      if (saved === "light" || saved === "dark") return saved;
    } catch (e) { /* stockage indisponible */ }
    return window.matchMedia && matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
  }

  function apply(theme) {
    root.dataset.theme = theme;
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.content = theme === "dark" ? "#0A0F1F" : "#F7F4EC";
  }

  function set(theme) {
    apply(theme);
    try { localStorage.setItem(KEY, theme); } catch (e) { /* ignoré */ }
    document.dispatchEvent(new CustomEvent("xeer:theme", { detail: theme }));
  }

  apply(initial());

  window.XeerTheme = {
    get: function () { return root.dataset.theme; },
    set: set,
    toggle: function () { set(root.dataset.theme === "dark" ? "light" : "dark"); },
  };

  // Tout bouton marqué data-theme-toggle bascule le thème.
  document.addEventListener("click", function (e) {
    var btn = e.target.closest && e.target.closest("[data-theme-toggle]");
    if (btn) { e.preventDefault(); window.XeerTheme.toggle(); }
  });
  document.addEventListener("DOMContentLoaded", function () { apply(root.dataset.theme); });
})();
