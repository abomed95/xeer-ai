// Audit d'accessibilité (phase 17) : axe-core sur toutes les pages, clair et sombre,
// bureau et mobile (avec une réponse affichée). Outil de développement, jamais servi.
//
//   1. Lancer l'application en mode démo (voir docs/ACCESSIBILITY.md).
//   2. Installer axe-core dans un dossier jetable :
//        mkdir -p /tmp/axe && (cd /tmp/axe && npm init -y && npm install axe-core@4)
//   3. AXE_DIR=/tmp/axe BASE=http://localhost:8765 \
//      ADMIN_EMAIL=... ADMIN_PASSWORD=... node scripts/audit_a11y.js
//
// Crée un compte de test et une organisation fictive sur l'instance visée :
// JAMAIS contre la production. Code de sortie 1 si une violation est trouvée.
const fs = require("fs");
const path = require("path");
const { chromium, devices } = require("playwright");

const BASE = process.env.BASE || "http://localhost:8765";
if (/run\.app|xeer\.ai/.test(BASE)) { console.error("Refusé : instance de production."); process.exit(2); }
const AXE = fs.readFileSync(path.join(process.env.AXE_DIR || "/tmp/axe", "node_modules/axe-core/axe.min.js"), "utf8");
const RULES = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "best-practice"];
const USER = { email: "audit-a11y@exemple.dj", password: "MotDePasseAuditA11y2026", full_name: "Audit" };

async function api(p, body, token) {
  const r = await fetch(BASE + p, { method: "POST", headers: { "Content-Type": "application/json", ...(token ? { Authorization: "Bearer " + token } : {}) }, body: JSON.stringify(body) });
  return r.json();
}

async function audit(page) {
  await page.addScriptTag({ content: AXE });
  return page.evaluate(async (rules) => (await axe.run(document, { runOnly: rules })).violations
    .map((v) => ({ id: v.id, impact: v.impact, nodes: v.nodes.slice(0, 5).map((n) => n.target.join(" ")) })), RULES);
}

(async () => {
  let user = await api("/api/auth/register", USER);
  if (!user.token) user = await api("/api/auth/login", USER);
  const admin = await api("/api/auth/login", { email: process.env.ADMIN_EMAIL, password: process.env.ADMIN_PASSWORD });
  if (!user.token || !admin.token) throw new Error("Connexion impossible (compte de test ou administrateur).");
  await api("/api/admin/organizations", { name: "Organisation d'audit (fictive)", admin_email: USER.email }, admin.token);

  const pages = [["/", null], ["/app.html", user], ["/admin.html", admin], ["/admin.html", null], ["/library.html", admin],
    ["/org.html", user], ["/watch.html", user], ["/conditions.html", null], ["/confidentialite.html", null], ["/mentions-legales.html", null]];
  const browser = await chromium.launch();
  const report = {};
  for (const theme of ["light", "dark"]) {
    for (const [mode, opts] of [["bureau", { viewport: { width: 1280, height: 900 } }], ["mobile", devices["iPhone 13"]]]) {
      for (const [p, session] of pages) {
        const ctx = await browser.newContext({ ...opts, colorScheme: theme });
        const page = await ctx.newPage();
        await page.addInitScript((s) => { if (s) { localStorage.setItem("xeer_token", s.token); localStorage.setItem("xeer_user", JSON.stringify(s.user)); } }, session);
        await page.goto(BASE + p, { waitUntil: "networkidle" });
        report[`${theme} ${mode} ${p}${session ? "" : " (déconnecté)"}`] = await audit(page);
        if (p === "/app.html") {
          await page.locator("#engine-pills [role=radio]").first().click();
          await page.fill("#question", "Waa maxay xeer?");
          await page.click("#btn-send");
          await page.waitForTimeout(2500);
          report[`${theme} ${mode} /app.html (réponse affichée)`] = await audit(page);
        }
        await ctx.close();
      }
    }
  }
  await browser.close();
  let failed = 0;
  for (const [k, v] of Object.entries(report)) {
    if (v.length) failed++;
    console.log(v.length ? "✗" : "✓", k, v.length ? JSON.stringify(v) : "");
  }
  process.exit(failed ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(2); });
