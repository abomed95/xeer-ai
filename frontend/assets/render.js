/* Xeer AI — rendu des réponses (phase 5). Fonctions pures, sans accès au DOM
   global : testées sous Node (tests/test_frontend_render.py).

   Tout texte venant du modèle ou du corpus est échappé AVANT toute mise en
   forme : aucun HTML de la réponse n'est jamais interprété. */
(function (root) {
  "use strict";

  const DISCLAIMER_RE = /^Outil d'aide à la recherche\. Ne constitue pas un avis juridique\.?$/;
  const STATUS_LABELS = {
    in_force: "En vigueur",
    amended: "Modifié",
    repealed: "Abrogé",
    to_verify: "À vérifier",
    internal: "Document interne",
  };
  const ENGINE_LABELS = {
    xeer: "Xeer Ciise",
    law: "Droit de Djibouti",
    comparison: "Mode comparatif",
  };

  function escapeHtml(str) {
    return String(str == null ? "" : str).replace(/[&<>"']/g, (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  /* Libellé d'une source du moteur Droit tel que le backend l'écrit dans la
     réponse (SourceRef.readable sans la partie « p. N ») : « Titre, Article 7 ». */
  function lawPrefix(src) {
    return `${src.document || ""}, ${src.article || src.page || ""}`;
  }

  /* Références cliquables, sur du texte DÉJÀ échappé. */
  function linkRefs(html, sources, engine) {
    sources = sources || [];
    if (engine === "law") {
      return html.replace(/\[([^\[\]]{3,400})\]/g, (whole, inner) => {
        const parts = inner.split(" ; ");
        let linked = false;
        const out = parts.map((part) => {
          const idx = sources.findIndex((s) => s.engine !== "xeer" && s.document &&
            part.startsWith(escapeHtml(lawPrefix(s))));
          if (idx < 0) return part;
          linked = true;
          return `<button type="button" class="ref-link" data-src="${idx}">${part}</button>`;
        });
        return linked ? `[${out.join(" ; ")}]` : whole;
      });
    }
    if (engine === "xeer") {
      return html.replace(/\b(bogga|page|p\.)(\s*)(\d{1,4})\b/gi, (whole, word, sp, num) => {
        const n = parseInt(num, 10);
        if (!n) return whole;
        const idx = sources.findIndex((s) => s.engine !== "law" && parseInt(s.page, 10) === n);
        const attr = idx >= 0 ? `data-src="${idx}"` : `data-xeer-page="${n}"`;
        return `<button type="button" class="ref-link" ${attr}>${word}${sp}${num}</button>`;
      });
    }
    return html;
  }

  function inline(text, sources, engine) {
    let html = escapeHtml(text);
    html = html.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
    return linkRefs(html, sources, engine);
  }

  /* Markdown réduit : titres, listes, paragraphes. Chaque titre de niveau 3
     (« ### 1. Synthèse ») ouvre une section : les six sections juridiques. */
  function renderAnswer(text, sources, engine) {
    const lines = String(text || "").replace(/\r\n?/g, "\n").split("\n");
    const sections = [];
    let current = { title: null, html: [] };
    let list = null;
    let para = [];
    const flushPara = () => {
      if (para.length) current.html.push(`<p>${para.join("<br>")}</p>`);
      para = [];
    };
    const flushList = () => {
      if (list) current.html.push(`<${list.tag}>${list.items.join("")}</${list.tag}>`);
      list = null;
    };
    const flush = () => { flushPara(); flushList(); };

    for (const raw of lines) {
      const line = raw.trim();
      let m;
      if (!line) { flush(); continue; }
      if ((m = /^#{2,3}\s+(.*)$/.exec(line))) {
        flush();
        if (current.title !== null || current.html.length) sections.push(current);
        current = { title: m[1], html: [] };
        continue;
      }
      if ((m = /^#{4,6}\s+(.*)$/.exec(line))) {
        flush();
        current.html.push(`<h4>${inline(m[1], sources, engine)}</h4>`);
        continue;
      }
      if (DISCLAIMER_RE.test(line)) {
        flush();
        current.html.push(`<p class="disclaimer">${escapeHtml(line)}</p>`);
        continue;
      }
      if ((m = /^[-*•]\s+(.*)$/.exec(line)) || (m = /^(\d{1,2})[.)]\s+(.*)$/.exec(line))) {
        flushPara();
        const ordered = m.length === 3;
        const tag = ordered ? "ol" : "ul";
        if (!list || list.tag !== tag) { flushList(); list = { tag, items: [] }; }
        list.items.push(`<li>${inline(ordered ? m[2] : m[1], sources, engine)}</li>`);
        continue;
      }
      flushList();
      para.push(inline(line, sources, engine));
    }
    flush();
    if (current.title !== null || current.html.length) sections.push(current);

    return sections.map((s) => {
      const head = s.title === null ? "" : `<h3>${inline(s.title, sources, engine)}</h3>`;
      return `<div class="sec">${head}${s.html.join("")}</div>`;
    }).join("");
  }

  /* Le bloc comparatif commence par le rappel de force juridique écrit par le
     serveur : premier paragraphe, mis en évidence. */
  function renderComparison(text) {
    const body = String(text || "");
    const cut = body.indexOf("\n\n");
    if (cut < 0) return renderAnswer(body, [], "comparison");
    return `<div class="notice" role="note">${escapeHtml(body.slice(0, cut))}</div>` +
      renderAnswer(body.slice(cut + 2), [], "comparison");
  }

  function fmtDate(iso) {
    if (!iso) return null;
    const d = new Date(iso + (iso.length === 10 ? "T00:00:00Z" : ""));
    if (isNaN(d)) return null;
    return d.toLocaleDateString("fr-FR", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
  }

  /* Métadonnées affichées. Ce que le corpus ne renseigne pas est dit tel quel
     (« non renseigné ») : rien n'est déduit ni complété. */
  function sourceFields(src) {
    const NA = "non renseigné";
    if (src.organization_document_id) {
      // Document privé de l'organisation (phase 6) : jamais présenté comme un texte de loi.
      return [
        ["Document", src.document || NA],
        ["Nature", "document interne de l'organisation (pas un texte de loi)"],
        ["Extrait", src.article || NA],
        ["Page", src.page || NA],
      ];
    }
    if (src.engine === "law") {
      return [
        ["Texte", src.document || NA],
        ["Référence", src.official_reference || NA],
        ["Article", src.article || NA],
        ["Date", fmtDate(src.effective_from) ? `en vigueur depuis le ${fmtDate(src.effective_from)}`
          : (fmtDate(src.publication_date) ? `publié le ${fmtDate(src.publication_date)}` : "non renseignée")],
        ["Autorité", src.authority || "non renseignée"],
        ["Statut", STATUS_LABELS[src.legal_status] || src.legal_status || NA],
        ["Page", src.page || NA],
      ];
    }
    const page = parseInt(src.page, 10);
    return [
      ["Corpus", "Xeer Ciise — corpus numérisé"],
      ["Page", page ? String(page) : (src.page || NA)],
      ["Chapitre", "non indexé dans le corpus"],
    ];
  }

  function sourceTitle(src) {
    if (src.organization_document_id) return `${src.document || "Document interne"} — ${src.article || "extrait"}`;
    if (src.engine === "law") return `${src.document || "Texte"} — ${src.article || "article"}`;
    const page = parseInt(src.page, 10);
    return `Xeer Ciise — page ${page || src.page}`;
  }

  /* Texte brut d'une réponse (copie, export) : blocs titrés si comparatif. */
  function plainText(answer, blocks) {
    if (blocks && blocks.length) {
      return blocks.map((b) => `${b.title}\n\n${b.answer}`).join("\n\n");
    }
    return String(answer || "");
  }

  /* ---------- Analyse de contrat (phase 7) ----------
     Deux zones visuellement séparées : « Présent dans le contrat » (chaque
     élément avec sa citation exacte, vérifiée par le serveur) et « Suggestions
     de l'IA » (à vérifier par un juriste). Aucun champ n'est complété ici. */
  const CLAUSE_LABELS = {
    objet: "Objet", duree_renouvellement: "Durée et renouvellement", resiliation: "Résiliation",
    paiement: "Paiement", penalites: "Pénalités", responsabilite: "Responsabilité",
    garantie: "Garantie", confidentialite: "Confidentialité", non_concurrence: "Non-concurrence",
    force_majeure: "Force majeure", cession: "Cession", droit_applicable: "Droit applicable",
    litiges: "Règlement des litiges", autre: "Autre",
  };
  const TOPIC_LABELS = {
    clause_absente: "Clause absente des extraits", clause_ambigue: "Clause ambiguë",
    desequilibre: "Déséquilibre possible", point_a_verifier: "Point à vérifier",
  };

  function citation(it) {
    if (!it.quote) return "";
    const where = [it.chunk_index != null ? `extrait ${it.chunk_index + 1}` : null,
      it.page ? `p. ${it.page}` : null].filter(Boolean).join(", ");
    return `<blockquote class="ca-quote" dir="auto">« ${escapeHtml(it.quote)} »` +
      (where ? `<cite>${escapeHtml(where)}</cite>` : "") + `</blockquote>`;
  }

  function contractItems(found) {
    const f = found || {};
    const rows = [
      ["Parties", f.parties, (it) => `<b>${escapeHtml(it.name)}</b>${it.role ? ` — ${escapeHtml(it.role)}` : ""}`],
      ["Obligations", f.obligations, (it) => `${it.party ? `<b>${escapeHtml(it.party)}</b> : ` : ""}${escapeHtml(it.obligation)}`],
      ["Échéances", f.deadlines, (it) => `<b>${escapeHtml(it.label || "Échéance")}</b> : ${escapeHtml(it.date_text || "non renseignée")}` +
        (it.date_iso ? ` <span class="chip">${escapeHtml(fmtDate(it.date_iso) || it.date_iso)}</span>` : "")],
      ["Clauses", f.clauses, (it) => `<b>${escapeHtml(CLAUSE_LABELS[it.type] || it.type)}</b>${it.summary ? ` : ${escapeHtml(it.summary)}` : ""}`],
    ];
    return rows.map(([title, items, line]) => `<h4>${title}</h4>` + ((items && items.length)
      ? `<ul class="ca-list">${items.map((it) => `<li>${line(it)}${citation(it)}</li>`).join("")}</ul>`
      : `<p class="ca-empty">Aucun élément vérifié.</p>`)).join("");
  }

  function renderContractAnalysis(analysis) {
    const r = (analysis && analysis.result) || {};
    const sugg = r.suggestions || [];
    const status = { done: "Analyse complète", partial: "Analyse partielle", failed: "Analyse impossible" }[analysis.status] || "";
    return `<div class="ca">
      <div class="ca-head"><b>${escapeHtml((r.document && r.document.title) || "Document")}</b>
        <span class="chip">${escapeHtml(status)}</span></div>
      <section class="ca-found"><h3>Présent dans le contrat</h3>
        <p class="ca-help">Chaque élément est accompagné d'un passage recopié du contrat, vérifié automatiquement.</p>
        ${contractItems(r.found)}</section>
      <section class="ca-suggestions"><h3>Suggestions de l'IA — à vérifier par un juriste</h3>
        <p class="ca-help">Ces points ne figurent pas tels quels dans le contrat : ce sont des pistes de relecture.</p>
        ${sugg.length ? `<ul class="ca-list">${sugg.map((it) => `<li><span class="chip">Suggestion de l'IA</span>
          <b>${escapeHtml(TOPIC_LABELS[it.topic] || it.topic)}</b> : ${escapeHtml(it.text)}${citation(it)}</li>`).join("")}</ul>`
          : `<p class="ca-empty">Aucune suggestion.</p>`}</section>
      <section class="ca-limits"><h3>Limites de l'analyse</h3>
        <ul>${(r.limits || []).map((l) => `<li>${escapeHtml(l)}</li>`).join("")}</ul></section>
      <p class="disclaimer">${escapeHtml(r.notice || "Outil d'aide à la recherche. Ne constitue pas un avis juridique.")}</p>
    </div>`;
  }

  /* ---------- Projet généré (phase 8) ----------
     Aperçu d'un projet : marquage « Projet à valider par un avocat » en tête,
     faits de l'utilisateur affichés comme NON vérifiés, sections du serveur
     (références lisibles déjà résolues), mention finale. Tout est échappé. */
  function draftBody(text) {
    const lines = String(text || "").split("\n");
    let html = "", list = false;
    const inline = (t) => escapeHtml(t).replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
    for (const raw of lines) {
      const line = raw.trim();
      const m = line.match(/^(?:[-*•]|\d+[.)])\s+(.*)$/);
      if (m) { if (!list) { html += "<ul>"; list = true; } html += `<li>${inline(m[1])}</li>`; continue; }
      if (list) { html += "</ul>"; list = false; }
      if (line) html += `<p>${inline(line)}</p>`;
    }
    return html + (list ? "</ul>" : "");
  }

  function renderDraft(draft) {
    const c = (draft && draft.content) || {};
    const head = [];
    if (c.doc_type === "courrier") {
      head.push(["Expéditeur", c.sender || "[à compléter]"], ["Destinataire", c.recipient || "[à compléter]"]);
    }
    if (c.template) head.push(["Modèle", c.template.label]);
    head.push(["Objet (formulé par l'utilisateur)", c.subject || ""]);
    const sections = (c.sections || []).map((s, i) => {
      let body = draftBody(s.body);
      if (c.doc_type === "courrier" && i === 1) {
        body = `<p>Madame, Monsieur,</p>${body}<p>Nous vous prions d'agréer, Madame, Monsieur, l'expression de nos salutations distinguées.</p><p>[signature à compléter]</p>`;
      }
      return `<h3>${i + 1}. ${escapeHtml(s.title)}</h3>${body}`;
    }).join("");
    return `<article class="draft">
      <div class="draft-mark" role="note">${escapeHtml((c.mark || "Projet à valider par un avocat").toUpperCase())}</div>
      <h2>${escapeHtml(c.title || "Projet")}</h2>
      <dl class="draft-head">${head.map(([k, v]) => `<dt>${escapeHtml(k)}</dt><dd>${escapeHtml(v)}</dd>`).join("")}</dl>
      ${c.facts ? `<h3>Faits communiqués par l'utilisateur (non vérifiés)</h3><p class="draft-facts">${escapeHtml(c.facts).replace(/\n/g, "<br>")}</p>` : ""}
      ${sections}
      ${(c.status_notes || []).length ? `<h3>Statuts des textes à vérifier</h3><ul>${c.status_notes.map((n) => `<li>${escapeHtml(n)}</li>`).join("")}</ul>` : ""}
      <p class="disclaimer">${escapeHtml(c.notice || "Outil d'aide à la recherche. Ne constitue pas un avis juridique.")}</p>
    </article>`;
  }

  const api = { escapeHtml, linkRefs, renderAnswer, renderComparison, sourceFields,
    sourceTitle, plainText, fmtDate, renderContractAnalysis, renderDraft, STATUS_LABELS, ENGINE_LABELS };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.XeerRender = api;
})(typeof window !== "undefined" ? window : globalThis);
