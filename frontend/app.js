// Turf IA — interface temps réel (aucune dépendance, aucune étape de build)

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ESC[c]);
const fr = (n, d = 1) =>
  n == null || Number.isNaN(n) ? "–" : n.toLocaleString("fr-FR", { minimumFractionDigits: d, maximumFractionDigits: d });
const pct = (p, d = 1) => (p == null ? "–" : `${fr(p * 100, d)} %`);
const signe = (p, d = 0) => (p == null ? "–" : `${p > 0 ? "+" : ""}${fr(p * 100, d)} %`);
const euros = (n, d = 2) =>
  n == null ? "–" : n.toLocaleString("fr-FR", { style: "currency", currency: "EUR", minimumFractionDigits: d, maximumFractionDigits: d });
const hhmm = (ms) => new Date(ms).toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
const jjmm = (ms) => new Date(ms).toLocaleDateString("fr-FR", { day: "2-digit", month: "2-digit" });
const isoLocal = (d) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const todayISO = () => isoLocal(new Date());
const extent = (a) => [Math.min(...a), Math.max(...a)];

const DISC = { ATTELE: "Attelé", MONTE: "Monté", PLAT: "Plat", HAIE: "Haies", HAIES: "Haies", STEEPLECHASE: "Steeple", CROSS: "Cross" };
const GROUPE = { TROT: "Trot", PLAT: "Plat", OBSTACLE: "Obstacle" };
const CONF_N = { Forte: 3, Moyenne: 2, Ouverte: 1 };
const SKELETON = `<div class="stack"><div class="skeleton"></div><div class="skeleton" style="height:320px"></div></div>`;

async function api(url, options) {
  const r = await fetch(url, options);
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch { /* corps non JSON */ }
    throw new Error(msg);
  }
  return r.json();
}

function debounce(fn, ms) {
  let t;
  return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
}

function toast(msg) {
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = msg;
  $("#toasts").append(el);
  setTimeout(() => el.remove(), 5000);
}

const state = {
  view: "courses",
  jour: todayISO(),
  courseId: null,
  programme: null,
  detail: null,
  filtre: localStorage.getItem("filtre") || "TOUS",
  france: localStorage.getItem("france") === "1",
  tri: { col: "rang", dir: 1 },
  jobs: {},
  prevCotes: {},
  ficheNum: null,
  recherche: "",
  res: { periode: "7", jour: todayISO(), groupe: "TOUS", source: "tous", q: "", rows: null, cle: null },
};

const norm = (s) => (s || "").normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase();

function correspond(c, q) {
  const termes = norm(q).trim().split(/\s+/).filter(Boolean);
  if (!termes.length) return true;
  const texte = norm(`${c.hippodrome} ${c.libelle} r${c.reunion}c${c.course} ${c.chevaux || ""} ${Object.values(c.noms || {}).join(" ")}`);
  return termes.every((t) => texte.includes(t));
}

function verdictFavori(ref, arrivee) {
  if (!ref || !arrivee.length) return "";
  const place = arrivee.indexOf(ref.pronostic[0]) + 1;
  if (place === 1) return `<span class="mark ok" title="Le favori IA a gagné">✓</span>`;
  if (place && place <= 3) return `<span class="mark mid" title="Le favori IA est ${place}ᵉ">${place}ᵉ</span>`;
  return `<span class="mark ko" title="Le favori IA n'est pas dans les 3 premiers">✕</span>`;
}

// ------------------------------------------------------------------ routage
function parseHash() {
  const [, view = "courses", jour, id] = location.hash.split("/");
  return { view, jour, id };
}

async function route() {
  const { view, jour, id } = parseHash();
  state.view = ["courses", "resultats", "performance", "modeles"].includes(view) ? view : "courses";
  $$(".tabs a").forEach((a) => {
    if (a.dataset.view === state.view) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  });
  $("#layout").classList.toggle("full", state.view !== "courses");
  $("#date-nav").hidden = state.view !== "courses";
  try {
    if (state.view === "courses") {
      const j = jour || state.jour;
      if (j !== state.jour || !state.programme) {
        state.jour = j;
        $("#jour").value = j;
        $("#reunions").innerHTML = `<div class="skeleton" style="margin:8px"></div>`;
        await loadProgramme();
      }
      state.courseId = id || null;
      renderSidebar();
      renderNext5();
      renderEnCours();
      if (state.courseId) await loadCourse();
      else await loadAccueil();
    } else if (state.view === "resultats") {
      await renderResultats();
    } else if (state.view === "performance") {
      await renderPerformance();
    } else {
      await renderModeles();
    }
  } catch (e) {
    $("#main").innerHTML = `<div class="alert"><span class="ico">!</span><span>Erreur : ${esc(e.message)}</span></div>`;
  }
}

// ------------------------------------------------------------------ programme
async function loadProgramme() {
  state.programme = await api(`/api/programme?jour=${state.jour}`);
}

function filtrer(c) {
  return (state.filtre === "TOUS" || c.groupe === state.filtre) && (!state.france || c.pays === "FRA")
    && correspond(c, state.recherche);
}

function statusText(ms, finie, cat) {
  if (cat === "ANNULEE") return "Annulée";
  if (finie) return "Arrivée";
  const s = Math.round((ms - Date.now()) / 1000);
  if (s <= 0) return "En course";
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min`;
  return `${Math.floor(s / 3600)} h ${String(Math.floor((s % 3600) / 60)).padStart(2, "0")}`;
}

const statusHTML = (c) =>
  `<span class="status" data-depart="${c.heure_depart}" data-finie="${c.finie ? 1 : 0}" data-cat="${esc(c.categorie_statut)}">${statusText(c.heure_depart, c.finie, c.categorie_statut)}</span>`;

const CONF_N2 = { Forte: 3, Moyenne: 2, Ouverte: 1 };
state.confPrev = {};

function confAttr(c, lieu) {
  const niveau = !c.finie && c.resume?.marche !== undefined ? c.resume?.confiance?.niveau : null;
  if (!niveau) return { attr: "", classe: "" };
  const cle = `${lieu}:${c.id}`;
  const avant = state.confPrev[cle];
  state.confPrev[cle] = niveau;
  return { attr: `data-conf="${niveau}" title="Confiance ${niveau.toLowerCase()}"`, classe: avant && avant !== niveau ? "conf-change" : "" };
}

const confMini = (c) => {
  const niveau = !c.finie ? c.resume?.confiance?.niveau : null;
  return niveau ? `<span class="conf-mini" data-n="${CONF_N2[niveau]}" aria-label="Confiance ${niveau.toLowerCase()}"><i></i><i></i><i></i></span>` : "";
};

function courseRow(c) {
  const r = c.resume;
  const top = r?.top?.length ? r.top.map((t, i) => (i === 0 ? `<b>${t.num}</b>` : t.num)).join(" · ") : "—";
  const arr = arriveeDe(c);
  const ref = c.reference;
  const ligne = c.finie && arr.length
    ? `<span class="c-res">${ref ? `IA <b>${ref.pronostic.slice(0, 3).join("·")}</b>` : `<span title="Course non suivie avant le départ">IA —</span>`} · Arr. <b>${arr.slice(0, 3).join("·")}</b> ${verdictFavori(ref, arr)}</span>`
    : `<span class="c-top">IA : ${top}</span>`;
  const conf = confAttr(c, "liste");
  return `<a class="c-row ${c.finie ? "finie" : ""} ${conf.classe}" ${conf.attr} href="#/courses/${c.date}/${c.id}" data-id="${c.id}" ${c.id === state.courseId ? 'aria-current="true"' : ""}>
    <span class="c-num">C${c.course}</span>
    <span class="c-time">${hhmm(c.heure_depart)}</span>
    <span class="c-info">
      <span class="disc" data-g="${c.groupe}">${esc(DISC[c.discipline] || c.discipline)} · ${fr(c.distance, 0)} m ${badgesParis(c, { max: 2 })}</span>
      ${ligne}
    </span>
    <span class="c-side">${statusHTML(c)}<span style="display:flex;gap:6px;align-items:center">${confMini(c)}${r?.nb_value && !c.finie ? `<span class="badge-value">VALUE</span>` : ""}</span></span>
  </a>`;
}

function renderSidebar() {
  const el = $("#reunions");
  if (!state.programme) return;
  const reunions = state.programme.reunions
    .map((r) => ({ ...r, courses: r.courses.filter(filtrer) }))
    .filter((r) => r.courses.length);
  el.innerHTML = reunions.length
    ? reunions.map((r) => `
      <section class="reunion" aria-label="Réunion ${r.num} ${esc(r.hippodrome)}">
        <div class="reunion-head"><span class="r-num">R${r.num}</span><span class="r-hippo">${esc(r.hippodrome)}</span><span style="margin-left:auto">${badgePays(r.courses[0] || { pays: r.pays })}</span></div>
        ${r.courses.map(courseRow).join("")}
      </section>`).join("")
    : `<p class="empty" style="padding:12px">Aucune course pour ce filtre.</p>`;
}

// Accès rapide : les 5 prochains départs (filtres discipline / France, indépendants de la date affichée)
async function loadNext5() {
  try {
    [state.next, state.enCours] = await Promise.all([api("/api/prochaines?limite=40"), api("/api/en_cours")]);
  } catch { return; }
  renderNext5();
  renderEnCours();
}

const filtreRapide = (c) => (state.filtre === "TOUS" || c.groupe === state.filtre) && (!state.france || c.pays === "FRA");
const depuis = (ms) => `En course\n${Math.max(0, Math.floor((Date.now() - ms) / 60000))} min`;

// Bloc « En direct » : courses parties sans arrivée et arrivées des 40 dernières minutes
function renderEnCours() {
  const wrap = $("#live5-wrap");
  const el = $("#live5");
  if (!wrap || !state.enCours) return;
  const liste = state.enCours.filter(filtreRapide);
  wrap.hidden = !liste.length;
  el.innerHTML = liste.map((c) => {
    const arr = arriveeDe(c);
    const fav = c.reference?.pronostic?.[0] ?? c.resume?.top?.[0]?.num;
    const ref = c.reference || (fav != null ? { pronostic: [fav] } : null);
    const etat = c.finie
      ? `<span class="status arrivee">${c.categorie_statut === "ANNULEE" ? "Annulée" : "Arrivée"}</span>`
      : `<span class="status encours" data-depuis="${c.heure_depart}">${depuis(c.heure_depart)}</span>`;
    return `<a class="n5-row" href="#/courses/${c.date}/${c.id}" ${c.id === state.courseId ? 'aria-current="true"' : ""}>
      ${etat}
      <span class="n5-name"><span><b>R${c.reunion}C${c.course}</b> ${esc(c.hippodrome)} ${c.pays !== "FRA" ? badgePays(c, true) : ""} ${badgesParis(c, { max: 2 })}</span><small>${c.finie && arr.length ? `Arrivée ${arr.slice(0, 3).join(" · ")}` : `${hhmm(c.heure_depart)} · ${esc(DISC[c.discipline] || c.discipline)}`}</small></span>
      <span class="n5-pick">${fav != null ? `<span class="nb" title="Favori IA">${fav}</span>` : ""}${c.finie && arr.length ? verdictFavori(ref, arr) : ""}</span>
    </a>`;
  }).join("");
}

function renderNext5() {
  const el = $("#next5");
  if (!el || !state.next) return;
  const liste = state.next.filter((c) => filtreRapide(c) && c.heure_depart > Date.now()).slice(0, 5);
  el.innerHTML = liste.length ? liste.map((c) => {
    const fav = c.resume?.top?.[0];
    const conf = confAttr(c, "next5");
    return `<a class="n5-row ${conf.classe}" ${conf.attr} href="#/courses/${c.date}/${c.id}" ${c.id === state.courseId ? 'aria-current="true"' : ""}>
      ${statusHTML(c)}
      <span class="n5-name"><span><b>R${c.reunion}C${c.course}</b> ${esc(c.hippodrome)} ${c.pays !== "FRA" ? badgePays(c, true) : ""} ${badgesParis(c, { max: 2 })}</span><small>${hhmm(c.heure_depart)} · ${esc(DISC[c.discipline] || c.discipline)}</small></span>
      <span class="n5-pick">${confMini(c)}${fav ? `<span class="nb" title="Favori IA : ${esc(fav.nom)} (${pct(fav.p)})">${fav.num}</span>` : ""}${c.resume?.nb_value ? `<span class="badge-value" title="${c.resume.nb_value} value bet(s)">V</span>` : ""}</span>
    </a>`;
  }).join("") : `<p class="empty" style="padding:4px 8px;margin:0">Plus de départ prévu aujourd'hui.</p>`;
}

function trouverCourse(id) {
  for (const r of state.programme?.reunions || []) {
    const c = r.courses.find((x) => x.id === id);
    if (c) return c;
  }
  return null;
}

// ------------------------------------------------------------------ accueil
async function loadAccueil(silencieux = false) {
  const main = $("#main");
  if (!silencieux) main.innerHTML = SKELETON;
  const aujourdhui = state.jour === todayISO();
  let courses = aujourdhui
    ? await api("/api/prochaines?limite=40")
    : state.programme.reunions.flatMap((r) => r.courses);
  courses = courses.filter(filtrer).slice(0, 18);
  if (state.courseId) return;
  const titre = aujourdhui ? "Prochains départs" : `Programme du ${new Date(state.jour).toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long" })}`;
  main.innerHTML = `
    <div class="hero">
      <div><div class="eyebrow">Pronostics en temps réel</div><h1>${titre}</h1></div>
      <p class="sub" style="max-width:520px;margin:0">Probabilités recalculées à chaque mouvement de cotes. Un cheval est « value » quand la probabilité estimée par l'IA multipliée par sa cote dépasse +10 %.</p>
    </div>
    ${courses.length ? `<div class="next-grid">${courses.map(nextCard).join("")}</div>`
      : `<div class="card empty">Aucune course à venir pour ce filtre.</div>`}`;
}

function nextCard(c) {
  const r = c.resume;
  const conf = confAttr(c, "accueil");
  return `<a class="card next-card ${conf.classe}" ${conf.attr} href="#/courses/${c.date}/${c.id}">
    <div class="top">
      <div>
        <div class="eyebrow" style="display:flex;gap:6px;align-items:center;flex-wrap:wrap"><b class="code-mini">R${c.reunion}C${c.course}</b> ${esc(c.hippodrome)} ${badgePays(c, true)} ${badgesParis(c, { max: 4 })}</div>
        <div class="sub" style="margin-top:4px">${esc(c.libelle || "")}</div>
      </div>
      <div style="text-align:right"><div class="when">${hhmm(c.heure_depart)}</div>${statusHTML(c)}</div>
    </div>
    <div class="meta"><span class="disc" data-g="${c.groupe}">${esc(DISC[c.discipline] || c.discipline)}</span><span>${fr(c.distance, 0)} m</span><span>${c.nb_partants ?? "?"} partants</span></div>
    ${r ? `<div class="picks">${r.top.map((t, i) => `<span class="nb" ${i === 0 ? 'style="background:var(--accent);color:#14100a;border-color:transparent"' : ""} title="${esc(t.nom)} — ${pct(t.p)}">${t.num}</span>`).join("")}
      ${r.top_brut?.length ? `<span class="muted" style="font-size:12px;align-self:center;margin-left:4px" title="Favori de l'IA brute (sans les cotes)">brute : <b style="color:var(--text-1)">${r.top_brut[0].num}</b></span>` : ""}
      <span class="muted" style="margin-left:auto;font-size:12px;align-self:center;display:inline-flex;gap:6px;align-items:center">${confMini(c)} <span class="conf-txt" data-n="${CONF_N2[r.confiance.niveau] || 1}">Confiance ${esc(r.confiance.niveau.toLowerCase())}</span></span>
      ${r.nb_value ? `<span class="badge-value" style="align-self:center">VALUE ×${r.nb_value}</span>` : ""}</div>`
      : `<div class="muted" style="font-size:12px">Pronostic en préparation…</div>`}
  </a>`;
}

// ------------------------------------------------------------------ course
async function loadCourse(silencieux = false) {
  const id = state.courseId;
  if (!silencieux) $("#main").innerHTML = SKELETON;
  const d = await api(`/api/course/${id}`);
  if (id !== state.courseId) return;
  state.detail = d;
  renderCourse();
  if ($("#fiche").open && state.ficheNum != null) renderFiche();
}

const arriveeDe = (c) => (c.arrivee || []).map((x) => (Array.isArray(x) ? x[0] : x));

function renderCourse() {
  const { course: c, prediction: p, figee } = state.detail;
  const alertes = [];
  if (!p) alertes.push(["", "Les partants de cette course ne sont pas encore publiés par le PMU."]);
  else {
    if (!p.modele.entraine) alertes.push(["info", "Modèle non entraîné : les probabilités reposent sur des poids a priori et restent indicatives. Récupérez l'historique puis entraînez les modèles dans l'onglet Modèles."]);
    else if (!p.modele.fiable && p.value.length) alertes.push(["info", `Le modèle ${GROUPE[p.groupe] || ""} ne bat pas encore le marché sur la période de test : les value bets sont indicatifs et ne sont pas joués en simulation.`]);
    if (p.retrospectif && !figee) alertes.push(["", "Pronostic calculé après la course, avec les cotes finales : à lire comme une analyse, pas comme un pronostic."]);
    if (!p.marche) alertes.push(["info", "Cotes pas encore disponibles : probabilités du modèle seul, sans fusion avec le marché."]);
  }
  const main = $("#main");
  const scroll = main.scrollTop;
  main.innerHTML = `
    <div class="course-head">
      <div class="course-title">
        <div class="course-code-line">
          <span class="code-course" title="Réunion ${c.reunion}, course ${c.course}">R${c.reunion}<i>C${c.course}</i></span>
          <span class="code-hippo">${esc(c.hippodrome)}</span>
          ${badgePays(c)} ${badgesParis(c, { max: 9, grand: true })}
        </div>
        <h1>${esc(c.libelle || "Course")}</h1>
      </div>
      <div class="depart">
        <div class="big">${hhmm(c.heure_depart)}</div>
        ${statusHTML(c)}
        <div style="margin-top:8px"><button type="button" class="ghost-btn" id="btn-refresh">Actualiser</button></div>
      </div>
    </div>
    ${identiteCourse(c, p)}
    ${alertes.length ? `<div class="stack" style="gap:8px;margin-bottom:16px">${alertes.map(([k, t]) => `<div class="alert ${k}"><span class="ico">${k ? "i" : "!"}</span><span>${t}</span></div>`).join("")}</div>` : ""}
    ${p ? `
      <div class="grid cols-2" style="margin-bottom:16px">${pronoCard(p)}${pronoCard(p, true)}</div>
      <div class="grid cols-2" style="margin-bottom:16px">${valueCard(p)}${confianceCard(p, figee)}</div>
      ${c.arrivee ? arriveeCard() : ""}
      ${tableCard()}` : ""}`;
  main.scrollTop = scroll;
}

const ordreBrut = (p) => [...p.partants].sort((a, b) => b.p_modele - a.p_modele).map((x) => x.num);
const favMarche = (p) => (p.marche ? p.partants.reduce((a, b) => ((b.p_marche || 0) > (a.p_marche || 0) ? b : a)).num : null);

// Paris combinés phares, du plus au moins important ; les simples / couplés / trio sont partout
const PARIS_PHARES = [
  ["QUINTE_PLUS", "Q+", "Quinté+", "q"], ["E_QUINTE_PLUS", "E.Q+", "E-Quinté+ (pari Internet)", "eq"],
  ["QUARTE_PLUS", "4+", "Quarté+", ""], ["TIERCE", "T", "Tiercé", ""], ["SUPER_PICK5", "P5", "Super Pick 5", "p5"],
  ["SUPER_QUATRE", "S4", "Super 4", ""], ["MULTI", "M", "Multi", ""], ["MINI_MULTI", "mM", "Mini Multi", ""],
  ["DEUX_SUR_QUATRE", "2/4", "2sur4", ""],
];
const NOMS_PARIS = {
  SIMPLE_GAGNANT: "Simple gagnant", SIMPLE_PLACE: "Simple placé", COUPLE_GAGNANT: "Couplé gagnant",
  COUPLE_PLACE: "Couplé placé", COUPLE_ORDRE: "Couplé ordre", TRIO: "Trio", TRIO_ORDRE: "Trio ordre",
  DEUX_SUR_QUATRE: "2sur4", MULTI: "Multi", MINI_MULTI: "Mini Multi", TIERCE: "Tiercé", QUARTE_PLUS: "Quarté+",
  QUINTE_PLUS: "Quinté+", SUPER_QUATRE: "Super 4", SUPER_PICK5: "Super Pick 5", REPORT_PLUS: "Report+",
};

function badgesParis(c, { max = 4, grand = false } = {}) {
  const dispo = new Set(c.carac?.paris || []);
  const liste = PARIS_PHARES.filter(([code]) => dispo.has(code)).slice(0, max);
  return liste.length
    ? `<span class="badges-paris${grand ? " grand" : ""}">${liste.map(([, abr, nom, cls]) => `<span class="bp ${cls}" title="${esc(nom)}">${abr}</span>`).join("")}</span>`
    : "";
}

function badgePays(c, mini = false) {
  const k = c.carac || {};
  const france = k.france ?? c.pays === "FRA";
  return france
    ? `<span class="badge-pays fr${mini ? " mini" : ""}" title="Course en France">${mini ? "FR" : "France"}</span>`
    : `<span class="badge-pays etr${mini ? " mini" : ""}" title="Course à l'étranger : ${esc(k.pays_nom || c.pays || "")}">${mini ? esc(c.pays || "ÉTR") : `Étranger · ${esc(k.pays_nom || c.pays || "")}`}</span>`;
}

function identiteCourse(c, p) {
  const k = c.carac || {};
  const m = k.meteo;
  const item = (label, valeur, detail = "", cls = "") => valeur ? `<div class="id-item ${cls}"><span>${label}</span><b>${valeur}</b>${detail ? `<small>${detail}</small>` : ""}</div>` : "";
  const corde = c.corde ? c.corde.replace("CORDE_", "").toLowerCase() : "";
  return `<div class="identite">
    ${item("Lieu", k.france ? "France" : `Étranger · ${esc(k.pays_nom || c.pays || "?")}`, k.france ? "" : "l'IA y est moins performante", k.france ? "fr" : "etr")}
    ${item("Discipline", esc(k.discipline_nom || DISC[c.discipline] || c.discipline))}
    ${item("Type de course", esc(k.categorie || ""), k.europeenne && !(k.categorie || "").includes("uropéenne") ? "Course européenne" : "")}
    ${item("Classe", esc(k.classe || ""), "", (k.classe || "").startsWith("Groupe") || k.classe === "Listed" ? "fort" : "")}
    ${item("Départ", esc(k.depart || ""))}
    ${item("Distance", `${fr(c.distance, 0)} m`, corde ? `corde à ${esc(corde)}` : "")}
    ${item("Piste", esc(k.piste || ""), k.parcours && !/^\d+ m\.?$/i.test(k.parcours) && !k.piste?.startsWith("Sable") ? esc(k.parcours) : "")}
    ${item("Terrain", esc(k.terrain ? k.terrain.charAt(0) + k.terrain.slice(1).toLowerCase() : ""), k.penetrometre != null ? `pénétromètre ${fr(k.penetrometre, 1)}` : "")}
    ${item("Météo", m && m.temperature != null ? `${m.temperature} °C` : "", m ? [m.ciel, m.vent != null ? `vent ${m.vent} km/h ${m.direction || ""}` : ""].filter(Boolean).map(esc).join(" · ") : "")}
    ${item("Âge", esc(k.age || ""))}
    ${item("Sexe", esc(k.sexe || ""), "", k.sexe && k.sexe !== "Tous chevaux" ? "fort" : "")}
    ${item("Allocation", euros(c.montant, 0), k.premier_prix ? `1er : ${euros(k.premier_prix, 0)}` : "")}
    ${item("Partants", String(c.nb_partants ?? "?"), p?.places_payees ? `${p.places_payees} places payées` : "")}
    ${k.paris?.length ? item("Paris proposés", Object.keys(NOMS_PARIS).filter((x) => x !== "REPORT_PLUS" && k.paris.some((y) => y.replace(/^E_/, "") === x)).map((x) => esc(NOMS_PARIS[x])).join(" · "), k.paris.some((x) => x.startsWith("E_")) ? "dont paris Internet (E.)" : "", "large") : ""}
    ${p ? item(`IA en ${esc((k.discipline_nom || "").toLowerCase().startsWith("trot") ? "trot" : (GROUPE[c.groupe] || "").toLowerCase())} · ${esc(p.modele.zone || (k.france ? "France" : "étranger"))}`, p.modele.fiable ? "Bat le marché" : "Ne bat pas le marché", p.modele.zone_info ? `écart ${p.modele.zone_info.ecart > 0 ? "+" : ""}${fr(p.modele.zone_info.ecart, 4)} sur ${p.modele.zone_info.courses} courses${p.modele.fiable ? "" : " · value non jouée"}` : (p.modele.fiable ? "" : "value non jouée"), p.modele.fiable ? "" : "etr") : ""}
  </div>
  ${c.conditions ? `<details class="conditions-txt"><summary>Conditions complètes de la course</summary><p>${esc(c.conditions)}</p></details>` : ""}`;
}

function pronoCard(p, brut = false) {
  const byNum = Object.fromEntries(p.partants.map((x) => [x.num, x]));
  const o = brut ? ordreBrut(p) : p.pronostic;
  const val = (h) => (brut ? h.p_modele : h.p_final);
  const top = o.slice(0, 5).map((n) => byNum[n]);
  const max = val(top[0]) || 1;
  const fm = favMarche(p);
  const desaccord = fm != null && o[0] !== fm;
  return `<section class="card">
    <div class="card-head"><h2>${brut ? "IA brute" : "IA + marché"}</h2><span class="muted" style="font-size:12px">${brut ? "sans les cotes · 37 critères" : "pronostic principal"}</span></div>
    <ol class="prono-list">${top.map((h, i) => `
      <li class="prono-item" data-num="${h.num}" style="cursor:pointer">
        <span class="rk">${i + 1}</span><span class="nb">${h.num}</span>
        <span class="prono-name"><span>${esc(h.nom)}</span><span class="track${brut ? " br" : ""}"><i style="width:${(val(h) / max) * 100}%"></i></span></span>
        <span class="p">${pct(val(h))}</span>
      </li>`).join("")}</ol>
    <div class="combis">
      <div>Base : <b>${o[0]}</b> · Couplé : <b>${o.slice(0, 2).join(" – ")}</b></div>
      <div>Tiercé : <b>${o.slice(0, 3).join(" – ")}</b>${o.length >= 5 ? ` · Quinté : <b>${o.slice(0, 5).join(" – ")}</b>` : ""}</div>
      ${desaccord ? `<div class="desaccord" title="Le favori du marché est le n°${fm}">⚑ Favori différent du marché (n°${fm})</div>` : ""}
      ${brut ? `<div class="muted" style="font-size:12px">Avis indépendant des cotes : utile pour repérer les désaccords, mais moins fiable en moyenne que l'IA + marché.</div>` : ""}
    </div>
  </section>`;
}

function listeValue(liste, place) {
  return `<ul class="value-list">${liste.map((v) => `
    <li class="value-item" data-num="${v.num}" style="cursor:pointer">
      <span class="nb">${v.num}</span>
      <span><b>${esc(v.nom)}</b><small>cote ${place ? "placé ~" : ""}${fr(v.cote, 1)} · IA ${pct(v.p)}${place ? " placé" : ""} · mise ${euros(v.mise)}</small></span>
      <span class="ev">${signe(v.ev)}</span>
    </li>`).join("")}</ul>`;
}

function valueCard(p) {
  const vp = p.value_place || [];
  return `<section class="card">
    <div class="card-head"><h2>Value bets</h2><span class="muted" style="font-size:12px">simple gagnant et placé</span></div>
    ${!p.marche ? `<p class="empty">En attente des cotes.</p>` : `
      <div class="eyebrow" style="margin-bottom:6px">Gagnant</div>
      ${p.value.length ? listeValue(p.value, false) : `<p class="empty" style="padding:2px 0 8px">Aucun cheval sous-coté au gagnant.</p>`}
      <div class="eyebrow" style="margin:12px 0 6px">Placé <span class="pill warn" style="font-size:10px;padding:1px 6px;margin-left:6px" title="Positif sur l'historique au pari Internet (+3 à +12 %), mais mesuré avec les enjeux finaux : à confirmer par le suivi en temps réel">à confirmer</span></div>
      ${!p.places_payees ? `<p class="empty" style="padding:2px 0">Pas de placé sur cette course (moins de 4 partants).</p>`
        : !p.cote_place_estimee ? `<p class="empty" style="padding:2px 0">Cote placé estimée disponible après le prochain entraînement.</p>`
          : vp.length ? listeValue(vp, true) : `<p class="empty" style="padding:2px 0">Aucun cheval sous-coté au placé.</p>`}`}
    <p class="muted" style="font-size:12px;margin:12px 0 0">Value = probabilité IA × cote − 1. Cote placé ${p.cote_place_source === "enjeux" ? "<b>calculée sur les enjeux PMU</b> (fiable à ±9 % environ)" : "<b>estimée</b> depuis la cote gagnant ; elle sera calculée sur les enjeux PMU dans les 30 min avant le départ"}. Mise = ¼ Kelly sur 1 000 €, plafonnée à 5 %.</p>
  </section>`;
}

function confianceCard(p, figee) {
  const c = p.confiance;
  return `<section class="card">
    <div class="card-head"><h2>Confiance</h2><span class="muted" style="font-size:12px">${p.modele.entraine ? `modèle ${esc((p.modele.cle || "").replace("-", " ").toLowerCase())}${p.modele.lgbm ? " + LightGBM" : ""} du ${esc(p.modele.date)}` : "poids a priori"}</span></div>
    <div class="conf-level" data-n="${CONF_N[c.niveau] || 1}">${esc(c.niveau)}</div>
    <div class="meter" data-n="${CONF_N[c.niveau] || 1}" aria-hidden="true"><i></i><i></i><i></i></div>
    <dl class="kv">
      <dt>Chances du n°${p.pronostic[0]}</dt><dd>${pct(c.p1)}</dd>
      <dt>Écart avec le 2ᵉ</dt><dd>${fr(c.ecart * 100, 1)} pts</dd>
      <dt>Places payées</dt><dd>${p.places_payees || "–"}</dd>
      <dt>Mis à jour</dt><dd>${hhmm(p.ts)}</dd>
      ${figee ? `<dt>Pronostic figé</dt><dd>${hhmm(figee.ts)}</dd>` : ""}
    </dl>
  </section>`;
}

function arriveeCard() {
  const { course: c, prediction: p, figee, rapports, paris } = state.detail;
  const arr = arriveeDe(c);
  const ref = figee || p;
  const byNum = Object.fromEntries(p.partants.map((x) => [x.num, x]));
  const fav = ref.pronostic[0];
  const place = arr.indexOf(fav) + 1;
  const parType = (t) => {  // national, sinon international, sinon Internet (courses étrangères)
    for (const type of [`E_${t}`, t, `${t}_INTERNATIONAL`]) {  // pari Internet (application PMU) d'abord
      const liste = rapports.filter((r) => r.type === type);
      if (liste.length) return liste;
    }
    return [];
  };
  const sg = parType("SIMPLE_GAGNANT");
  const sp = parType("SIMPLE_PLACE");
  const verdict = place === 1 ? `<span class="verdict ok">✓ Le favori IA n°${fav} a gagné</span>`
    : place > 0 && place <= 3 ? `<span class="verdict ok">✓ Le favori IA n°${fav} est ${place}ᵉ</span>`
      : `<span class="verdict ko">✕ Le favori IA n°${fav} ${place ? `est ${place}ᵉ` : "n'est pas classé"}</span>`;
  return `<section class="card" style="margin-bottom:16px">
    <div class="card-head"><h2>Arrivée</h2>${verdict}</div>
    <div class="arrivee">${arr.slice(0, 5).map((n, i) => `<span title="${esc(byNum[n]?.nom || "")}" class="nb ${i === 0 ? "won" : ""}">${n}</span>`).join("")}
      <span class="sub" style="margin-left:8px">${esc(byNum[arr[0]]?.nom || "")}</span></div>
    <div class="grid cols-2" style="margin-top:14px">
      <div><div class="eyebrow">Rapports pour 1 €</div><dl class="kv" style="margin-top:8px">
        ${sg.map((r) => `<dt>Gagnant n°${esc(r.combinaison)}</dt><dd>${euros(r.dividende)}</dd>`).join("")}
        ${sp.map((r) => `<dt>Placé n°${esc(r.combinaison)}</dt><dd>${euros(r.dividende)}</dd>`).join("")}
        ${!sg.length && !sp.length ? `<dt class="muted">Rapports en attente</dt><dd></dd>` : ""}
      </dl></div>
      <div><div class="eyebrow">Paris simulés</div><dl class="kv" style="margin-top:8px">
        ${paris.length ? paris.map((x) => `<dt>${LIB_PARI[x.type] || esc(x.type)} n°${x.num} · ${euros(x.mise)}</dt><dd>${x.statut === "EN_COURS" ? "en cours" : `${statutPari(x.statut, x.type)} · ${euros(x.retour)}`}</dd>`).join("")
          : `<dt class="muted">Aucun pari (course non suivie avant le départ)</dt><dd></dd>`}
      </dl></div>
    </div>
  </section>`;
}

const COLONNES = [
  { k: "rang", label: "IA", r: true },
  { k: "num", label: "N°", r: true },
  { k: "nom", label: "Cheval" },
  { k: "driver", label: "Jockey / driver" },
  { k: "entraineur", label: "Entraîneur" },
  { k: "musique", label: "Musique" },
  { k: "cote", label: "Cote app", r: true },
  { k: "p_final", label: "Marché / IA / brute" },
  { k: "p_place", label: "Placé", r: true },
  { k: "ev_place", label: "Value P", r: true },
  { k: "ev", label: "Value G", r: true },
  { k: "mise", label: "Mise", r: true },
];

function valeurTri(h, col) {
  if (col === "place") return state.detail.places[h.num] || 99;
  const v = h[col];
  return v == null ? (state.tri.dir > 0 ? Infinity : -Infinity) : v;
}

// Filtres des partants (combinables) : critères calculés par le modèle pour chaque cheval
const crit = (h, code) => h.criteres?.[code];
const FILTRES_PARTANTS = [
  { k: "forme", label: "Cheval en forme", aide: "Musique récente parmi les meilleures du lot", test: (h) => crit(h, "forme")?.z >= 0.5 },
  { k: "jockey_forme", label: "Jockey / driver en forme", aide: "Réussite sur 30 jours nettement au-dessus des autres jockeys du lot", test: (h) => crit(h, "jockey_30j")?.z >= 0.5 },
  { k: "ecurie_forme", label: "Écurie en forme", aide: "Réussite de l'entraîneur sur 30 jours nettement au-dessus du lot", test: (h) => crit(h, "entraineur_30j")?.z >= 0.5 },
  { k: "couple", label: "Couple cheval–driver gagnant", aide: "Ce duo a déjà gagné ensemble plus souvent que les autres", test: (h) => crit(h, "couple")?.z >= 0.5 },
  { k: "hippo", label: "Aime l'hippodrome", aide: "Meilleurs résultats sur cet hippodrome que d'habitude", test: (h) => (crit(h, "spec_hippo")?.v ?? 0) > 0.03 },
  { k: "distance", label: "Aime la distance", aide: "Meilleurs résultats sur cette distance (± 200 m)", test: (h) => (crit(h, "spec_distance")?.v ?? 0) > 0.03 },
  { k: "terrain", label: "Aime le terrain", aide: "Meilleurs résultats sur ce type de terrain", test: (h) => (crit(h, "terrain_aptitude")?.v ?? 0) > 0.03,
    visible: (p) => p.partants.some((h) => crit(h, "terrain_aptitude")?.v != null) },
  { k: "depart", label: "Aime ce type de départ", aide: "Meilleurs résultats en autostart (ou en volté) que d'habitude", test: (h) => (crit(h, "spec_depart")?.v ?? 0) > 0.03,
    visible: (p) => p.groupe === "TROT" },
  { k: "piste", label: "Aime la piste", aide: "Meilleurs résultats sur ce type de piste (sable fibré ou herbe)", test: (h) => (crit(h, "spec_piste")?.v ?? 0) > 0.03,
    visible: (p) => p.groupe !== "TROT" },
  { k: "descente", label: "Descend de catégorie", aide: "Court dans une catégorie plus faible que ses 3 dernières courses", test: (h) => (crit(h, "classe_evol")?.v ?? 0) >= 1,
    visible: (p) => p.partants.some((h) => crit(h, "classe_evol")?.v != null) },
  { k: "entraineur", label: "Changement d'entraîneur", aide: "Nouvel entraîneur depuis sa dernière course", test: (h) => crit(h, "chgt_entraineur")?.v === 1 },
  { k: "confront", label: "A déjà battu ses adversaires", aide: "Bilan positif contre les chevaux du jour dans des courses passées", test: (h) => (crit(h, "confrontations")?.v ?? 0) > 0 },
  { k: "d4", label: "Déferré des 4", test: (h) => crit(h, "deferre4")?.v === 1, visible: (p) => p.groupe === "TROT" },
  { k: "d4n", label: "1er déferré des 4", aide: "Déferré des 4 alors qu'il ne l'était pas à sa dernière course", test: (h) => crit(h, "deferre4_nouveau")?.v === 1, visible: (p) => p.groupe === "TROT" },
  { k: "value", label: "Value", aide: "Value bet au gagnant ou au placé", test: (h, p) => [...p.value, ...(p.value_place || [])].some((v) => v.num === h.num) },
  { k: "favoris", label: "Favoris (cote < 5)", test: (h) => h.cote != null && h.cote < 5 },
  { k: "outsiders", label: "Outsiders (cote ≥ 8)", test: (h) => h.cote != null && h.cote >= 8 },
];
state.filtresPartants = new Set();
state.filtreSexe = "tous";

function passeFiltres(h, p) {
  if (state.filtreSexe === "F" && h.sexe !== "FEMELLES") return false;
  if (state.filtreSexe === "M" && h.sexe === "FEMELLES") return false;
  return FILTRES_PARTANTS.every((f) => !state.filtresPartants.has(f.k) || f.test(h, p));
}

function barreFiltres(p, visibles) {
  if (!p.partants.some((h) => h.criteres)) {
    return `<p class="muted" style="font-size:12px;margin:0 0 12px">Filtres disponibles au prochain recalcul du pronostic (bouton « Actualiser »).</p>`;
  }
  const filtres = FILTRES_PARTANTS.filter((f) => !f.visible || f.visible(p));
  const seg = (v, label) => `<button type="button" data-sexe="${v}" aria-pressed="${state.filtreSexe === v}">${label}</button>`;
  const actif = state.filtresPartants.size || state.filtreSexe !== "tous";
  return `<div class="filtres-partants" role="group" aria-label="Filtrer les partants">
    <div class="seg" role="group" aria-label="Sexe">${seg("tous", "Tous")}${seg("F", "Femelles")}${seg("M", "Mâles et hongres")}</div>
    <span class="sep" aria-hidden="true"></span>
    ${filtres.map((f) => {
      const n = p.partants.filter((h) => f.test(h, p)).length;
      const on = state.filtresPartants.has(f.k);
      return `<button type="button" class="chip-btn" data-fp="${f.k}" aria-pressed="${on}" ${!n && !on ? "disabled" : ""} ${f.aide ? `title="${esc(f.aide)}"` : ""}>${f.label}<span class="n">${n}</span></button>`;
    }).join("")}
    <span class="compte">${visibles} / ${p.partants.length} chevaux${actif ? ` · <button type="button" class="ghost-btn" data-fp-reset style="padding:2px 8px">Réinitialiser</button>` : ""}</span>
  </div>`;
}

function tableCard() {
  const { course: c, prediction: p, cotes, places } = state.detail;
  const finie = !!c.arrivee;
  const cols = finie ? [...COLONNES, { k: "place", label: "Arr.", r: true }] : COLONNES;
  const { col, dir } = state.tri;
  const rows = [...p.partants].filter((h) => passeFiltres(h, p)).sort((a, b) => {
    const x = valeurTri(a, col), y = valeurTri(b, col);
    return (typeof x === "string" ? x.localeCompare(y) : x - y) * dir;
  });
  const valueNums = new Set([...p.value, ...(p.value_place || [])].map((v) => v.num));
  const maxP = Math.max(...p.partants.map((h) => Math.max(h.p_final, h.p_marche || 0)));
  const prev = state.prevCotes[c.id] || {};
  const now = {};
  const body = rows.map((h) => {
    now[h.num] = h.cote;
    const avant = prev[h.num];
    const flash = avant != null && h.cote != null && avant !== h.cote ? (h.cote < avant ? "flash-up" : "flash-down") : "";
    const cn = h.cote_nationale ?? h.cote;  // évolution mesurée sur le pari national (même masse que la cote du matin)
    const evol = cn && h.cote_ref ? cn / h.cote_ref - 1 : null;
    const trend = evol == null || Math.abs(evol) < 0.005 ? ""
      : evol < 0 ? `<span class="up" title="Cheval joué depuis la cote du matin (${fr(h.cote_ref, 1)})">▼ ${fr(-evol * 100, 0)} %</span>`
        : `<span class="down" title="Cheval délaissé depuis la cote du matin (${fr(h.cote_ref, 1)})">▲ ${fr(evol * 100, 0)} %</span>`;
    return `<tr data-num="${h.num}" class="${valueNums.has(h.num) ? "is-value" : ""} ${flash}">
      <td class="r muted tabular">${h.rang}</td>
      <td class="r"><span class="nb">${h.num}</span></td>
      <td><div class="horse">${h.casaque ? `<img src="${esc(h.casaque)}" alt="" loading="lazy">` : ""}<div><b>${esc(h.nom)}</b><small>${esc(sexeAge(h))}</small></div></div></td>
      <td>${esc(h.driver || "")}</td>
      <td class="sub">${esc(h.entraineur || "")}</td>
      <td>${musiqueHTML(h.musique)}</td>
      <td class="r"><div class="cote">${sparkline(cotes[h.num])}<b title="Cote du pari Internet (application PMU)${h.cote_nationale ? ` · pari national ${fr(h.cote_nationale, 1)}` : ""}">${h.cote ? fr(h.cote, 1) : "–"}</b></div><div class="trend">${trend}${h.cote_nationale && h.cote && Math.abs(h.cote / h.cote_nationale - 1) >= 0.08 ? ` <span class="muted" title="Cote du pari national">nat. ${fr(h.cote_nationale, 1)}</span>` : ""}</div></td>
      <td><div class="dual">
        <div class="row"><span class="bar m"><i style="width:${((h.p_marche || 0) / maxP) * 100}%"></i></span><span>${pct(h.p_marche)}</span></div>
        <div class="row ia"><span class="bar ia"><i style="width:${(h.p_final / maxP) * 100}%"></i></span><span>${pct(h.p_final)}</span></div>
        <div class="row"><span class="bar br"><i style="width:${Math.min(1, h.p_modele / maxP) * 100}%"></i></span><span>${pct(h.p_modele)}</span></div>
      </div></td>
      <td class="r tabular">${p.places_payees ? `${pct(h.p_place, 0)}${h.cote_place ? `<div class="muted" style="font-size:11px" title="${p.cote_place_source === "enjeux" ? "Cote placé calculée sur les enjeux PMU" : "Cote placé estimée depuis la cote gagnant"}">cote ${p.cote_place_source === "enjeux" ? "" : "~"}${fr(h.cote_place, 1)}</div>` : ""}` : "–"}</td>
      <td class="r tabular">${h.ev_place == null ? "–" : `<span class="${h.ev_place > 0 ? "ev-pos" : "ev-neg"}">${signe(h.ev_place)}</span>`}</td>
      <td class="r tabular">${h.ev == null ? "–" : `<span class="${h.ev > 0 ? "ev-pos" : "ev-neg"}">${signe(h.ev)}</span>`}</td>
      <td class="r tabular">${[p.value.some((v) => v.num === h.num) ? `G ${euros(h.mise, 0)}` : "", (p.value_place || []).some((v) => v.num === h.num) ? `P ${euros(h.mise_place, 0)}` : ""].filter(Boolean).join("<br>") || "–"}</td>
      ${finie ? `<td class="r tabular"><b>${places[h.num] || "–"}</b></td>` : ""}
    </tr>`;
  }).join("");
  state.prevCotes[c.id] = now;
  const np = p.non_partants.map((h) => `<tr class="np"><td></td><td class="r"><span class="nb">${h.num}</span></td><td colspan="${cols.length - 2}">${esc(h.nom)} — non partant</td></tr>`).join("");
  const vide = rows.length ? "" : `<tr class="np"><td colspan="${cols.length}" style="text-align:center;padding:18px">Aucun cheval ne correspond à tous ces critères.</td></tr>`;
  return `<section class="card">
    <div class="card-head">
      <h2>Partants</h2>
      <div class="legend"><span><i style="background:var(--s-marche)"></i>Marché (cotes)</span><span><i style="background:var(--s-ia)"></i>IA + marché</span><span><i style="background:var(--s-brut)"></i>IA brute</span><span class="muted">Cliquez sur un cheval pour sa fiche</span></div>
    </div>
    ${barreFiltres(p, rows.length)}
    <div class="table-wrap"><table class="partants">
      <thead><tr>${cols.map((x) => `<th class="${x.r ? "r" : ""}" ${x.k === col ? `aria-sort="${dir > 0 ? "ascending" : "descending"}"` : ""}><button type="button" data-sort="${x.k}">${x.label}</button></th>`).join("")}</tr></thead>
      <tbody>${body}${vide}${np}</tbody>
    </table></div>
  </section>`;
}

// Musique en pastilles : 1er or, 2e argent, 3e bronze, 4e-5e clair, au-delà gris, fautes (D, A, T…) en rouge
const FAUTES = { D: "disqualifié", A: "arrêté", T: "tombé", R: "rétrogradé", N: "non partant" };
function musiqueHTML(m, max = 8) {
  const morceaux = [];
  let n = 0;
  for (const t of (m || "").matchAll(/\((\d+)\)|([0-9A-Z])([a-z])/g)) {
    if (t[1]) { if (morceaux.length) morceaux.push(`<span class="an" title="Année 20${t[1]}">${t[1]}</span>`); continue; }
    if (n++ >= max) break;
    const [, , pos, disc] = t;
    const chiffre = /\d/.test(pos) ? +pos : null;
    const cls = chiffre === 1 ? "p1" : chiffre === 2 ? "p2" : chiffre === 3 ? "p3" : chiffre === 4 || chiffre === 5 ? "p45" : chiffre === null ? "faute" : "";
    const titre = chiffre === null ? FAUTES[pos] || pos : chiffre === 0 ? "10e ou au-delà" : `${chiffre}${chiffre === 1 ? "er" : "e"}`;
    morceaux.push(`<i class="${cls}" title="${titre} (${disc})">${chiffre === 0 ? "0" : pos}<small>${disc}</small></i>`);
  }
  return morceaux.length ? `<span class="mq" aria-label="Musique ${esc(m)}">${morceaux.join("")}</span>` : `<span class="muted">${esc(m || "–")}</span>`;
}

function sexeAge(h) {
  const s = { MALES: "M", FEMELLES: "F", HONGRES: "H" }[h.sexe] || "";
  return `${s}${h.age ?? ""}${h.poids && h.corde ? ` · ${fr(h.poids / 10, 1)} kg · corde ${h.corde}` : ""}${h.deferre && h.deferre.startsWith("DEFERRE_ANTERIEURS_POSTERIEURS") ? " · D4" : ""}`;
}

function sparkline(points, w = 60, h = 22) {
  if (!points || points.length < 2) return `<svg class="spark" width="${w}" height="${h}" aria-hidden="true"></svg>`;
  const [x0, x1] = extent(points.map((p) => p[0]));
  const [y0, y1] = extent(points.map((p) => p[1]));
  const sx = (x) => (x1 === x0 ? w / 2 : 2 + ((x - x0) / (x1 - x0)) * (w - 6));
  const sy = (y) => (y1 === y0 ? h / 2 : 3 + (1 - (y - y0) / (y1 - y0)) * (h - 6));
  const d = points.map((p, i) => `${i ? "L" : "M"}${sx(p[0]).toFixed(1)},${sy(p[1]).toFixed(1)}`).join("");
  const last = points.at(-1);
  return `<svg class="spark" width="${w}" height="${h}" role="img" aria-label="Évolution de la cote de ${fr(points[0][1], 1)} à ${fr(last[1], 1)}">
    <path d="${d}" fill="none" stroke="var(--text-2)" stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round"/>
    <circle cx="${sx(last[0])}" cy="${sy(last[1])}" r="2.5" fill="var(--text-1)"/></svg>`;
}

// ------------------------------------------------------------------ fiche cheval
function openFiche(num) {
  state.ficheNum = num;
  renderFiche();
  const dlg = $("#fiche");
  if (!dlg.open) dlg.showModal();
}

function divBars(items, fmt = (v) => fr(v, 2)) {
  const max = Math.max(...items.map((x) => Math.abs(x.valeur)), 1e-9);
  return `<div class="div-bars">${items.map((x) => `
    <div class="div-row"><span>${esc(x.label)}</span>
      <span class="div-track"><i class="${x.valeur >= 0 ? "pos" : "neg"}" style="width:${(Math.abs(x.valeur) / max) * 50}%"></i></span>
      <span class="v">${x.valeur > 0 ? "+" : ""}${fmt(x.valeur)}</span></div>`).join("")}</div>`;
}

function renderFiche() {
  const { course: c, prediction: p, cotes } = state.detail;
  const h = p.partants.find((x) => x.num === state.ficheNum);
  if (!h) return;
  const body = $("#fiche-body");
  body.innerHTML = `
    <div class="fiche-head">${h.casaque ? `<img src="${esc(h.casaque)}" alt="">` : ""}
      <div><div class="eyebrow">R${c.reunion}C${c.course} · classement IA ${h.rang}ᵉ</div>
      <h2 id="fiche-titre" style="font-size:20px">${h.num} · ${esc(h.nom)}</h2>
      <div class="sub" style="font-size:13px">${esc(sexeAge(h))} · ${esc(h.driver || "")} · entr. ${esc(h.entraineur || "")}</div>
      <div class="muted" style="font-size:12px">${h.courses} courses · ${h.victoires} victoires · ${euros(h.gains, 0)} de gains · ${musiqueHTML(h.musique, 12)}</div></div>
    </div>
    <div class="mini-tiles">
      <div><span>IA (final)</span><b>${pct(h.p_final)}</b></div>
      <div><span>Marché</span><b>${pct(h.p_marche)}</b></div>
      <div><span>IA brute</span><b>${pct(h.p_modele)}</b></div>
      <div><span>Placé</span><b>${p.places_payees ? pct(h.p_place) : "–"}</b></div>
      <div><span>Cote placé ${p.cote_place_source === "enjeux" ? "(enjeux)" : "(estimée)"}</span><b>${h.cote_place ? `${p.cote_place_source === "enjeux" ? "" : "~"}${fr(h.cote_place, 1)}` : "–"}</b></div>
      <div><span>Value placé</span><b class="${h.ev_place > 0 ? "ev-pos" : ""}">${signe(h.ev_place)}</b></div>
      <div><span>Cote app PMU</span><b>${h.cote ? fr(h.cote, 1) : "–"}</b>${h.cote_nationale ? `<small class="muted" style="display:block;font-size:11px">national ${fr(h.cote_nationale, 1)}</small>` : ""}</div>
      <div><span>Value</span><b class="${h.ev > 0 ? "ev-pos" : ""}">${signe(h.ev)}</b></div>
    </div>
    <div><div class="eyebrow" style="margin-bottom:8px">Probabilité par place (Harville)</div>
      <div class="legend">${h.p_pos.map((x, i) => `<span>${i + 1}${i ? "ᵉ" : "ᵉʳ"} : <b>${pct(x)}</b></span>`).join("")}</div></div>
    <div><div class="eyebrow" style="margin-bottom:10px">Pourquoi ce score : principaux facteurs du modèle</div>
      ${h.facteurs.length ? divBars(h.facteurs) : `<p class="empty">Cheval dans la moyenne du lot sur tous les critères.</p>`}
      <div class="legend" style="margin-top:8px"><span><i style="background:var(--div-pos)"></i>favorise</span><span><i style="background:var(--div-neg)"></i>pénalise</span></div></div>
    <div><div class="eyebrow" style="margin-bottom:8px">Évolution de la cote</div><div id="fiche-cote"></div></div>`;
  mountLineChart($("#fiche-cote"), [{ name: "Cote", color: "var(--s-marche)", points: cotes[h.num] || [] }], { height: 180, yFmt: (v) => fr(v, 1) });
}

// ------------------------------------------------------------------ graphiques
function niceTicks(a, b, n = 4) {
  const step0 = (b - a) / n;
  const mag = 10 ** Math.floor(Math.log10(step0));
  const err = step0 / mag;
  const step = (err >= 7.5 ? 10 : err >= 3.5 ? 5 : err >= 1.5 ? 2 : 1) * mag;
  const out = [];
  for (let v = Math.ceil(a / step) * step; v <= b + 1e-9; v += step) out.push(+v.toFixed(10));
  return out;
}

const tip = {
  show(html, x, y) {
    const el = $("#tooltip");
    el.innerHTML = html;
    el.hidden = false;
    const r = el.getBoundingClientRect();
    el.style.left = `${Math.min(x + 14, innerWidth - r.width - 8)}px`;
    el.style.top = `${Math.max(8, y - r.height - 12)}px`;
  },
  hide() { $("#tooltip").hidden = true; },
};

function mountLineChart(el, series, { height = 220, yFmt = (v) => fr(v, 1), xFmt = hhmm, zeroLine = false } = {}) {
  const all = series.flatMap((s) => s.points);
  if (all.length < 2) { el.innerHTML = `<p class="empty">Pas encore assez de données.</p>`; return; }
  const W = 680, H = height, m = { l: 52, r: series.length > 1 ? 96 : 16, t: 12, b: 26 };
  let [x0, x1] = extent(all.map((p) => p[0]));
  let [y0, y1] = extent(all.map((p) => p[1]));
  if (zeroLine) { y0 = Math.min(y0, 0); y1 = Math.max(y1, 0); }
  if (y0 === y1) { y0 -= 1; y1 += 1; }
  const pad = (y1 - y0) * 0.08;
  y0 -= pad; y1 += pad;
  if (x0 === x1) x1 = x0 + 1;
  const sx = (x) => m.l + ((x - x0) / (x1 - x0)) * (W - m.l - m.r);
  const sy = (y) => m.t + (1 - (y - y0) / (y1 - y0)) * (H - m.t - m.b);
  const yt = niceTicks(y0, y1, 4);
  const xt = [0, 1, 2, 3].map((i) => x0 + ((x1 - x0) * i) / 3);
  const paths = series.map((s) => `<path d="${s.points.map((p, i) => `${i ? "L" : "M"}${sx(p[0]).toFixed(1)},${sy(p[1]).toFixed(1)}`).join("")}" fill="none" stroke="${s.color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>`).join("");
  // étiquettes directes en bout de courbe, écartées verticalement pour ne jamais se chevaucher
  const fins = series.length > 1 ? series.filter((s) => s.points.length)
    .map((s) => ({ s, l: s.points.at(-1), y: sy(s.points.at(-1)[1]) + 4 })).sort((a, b) => a.y - b.y) : [];
  for (let i = 1; i < fins.length; i++) fins[i].y = Math.max(fins[i].y, fins[i - 1].y + 14);
  const labels = fins.map(({ s, l, y }) => `<circle cx="${sx(l[0])}" cy="${sy(l[1])}" r="4" fill="${s.color}" stroke="var(--surface-1)" stroke-width="2"/><text x="${sx(l[0]) + 8}" y="${y}" style="fill:var(--text-2)">${esc(s.name)}</text>`).join("");
  el.innerHTML = `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(series.map((s) => s.name).join(", "))}">
    ${yt.map((v) => `<line class="grid-line" x1="${m.l}" x2="${W - m.r}" y1="${sy(v)}" y2="${sy(v)}"/><text x="${m.l - 8}" y="${sy(v) + 4}" text-anchor="end">${yFmt(v)}</text>`).join("")}
    ${zeroLine ? `<line class="axis-line" x1="${m.l}" x2="${W - m.r}" y1="${sy(0)}" y2="${sy(0)}"/>` : ""}
    ${xt.map((v, i) => `<text x="${sx(v)}" y="${H - 6}" text-anchor="${i === 0 ? "start" : i === 3 ? "end" : "middle"}">${xFmt(v)}</text>`).join("")}
    ${paths}${labels}
    <line class="crosshair" y1="${m.t}" y2="${H - m.b}" visibility="hidden"/>
    ${series.map((s) => `<circle class="hover-dot" r="4.5" fill="${s.color}" stroke="var(--surface-1)" stroke-width="2" visibility="hidden"/>`).join("")}
    <rect x="${m.l}" y="0" width="${W - m.l - m.r}" height="${H}" fill="transparent"/>
  </svg>`;
  const svg = el.querySelector("svg");
  const cross = svg.querySelector(".crosshair");
  const dots = [...svg.querySelectorAll(".hover-dot")];
  svg.addEventListener("pointermove", (e) => {
    const r = svg.getBoundingClientRect();
    const xv = x0 + ((((e.clientX - r.left) / r.width) * W - m.l) / (W - m.l - m.r)) * (x1 - x0);
    let ref = null;
    const rows = series.map((s, i) => {
      if (!s.points.length) return "";
      const p = s.points.reduce((a, b) => (Math.abs(b[0] - xv) < Math.abs(a[0] - xv) ? b : a));
      ref ??= p;
      dots[i].setAttribute("cx", sx(p[0]));
      dots[i].setAttribute("cy", sy(p[1]));
      dots[i].setAttribute("visibility", "visible");
      return `<div class="t-row"><span><i style="background:${s.color}"></i>${esc(s.name)}</span><b>${yFmt(p[1])}</b></div>`;
    }).join("");
    if (!ref) return;
    cross.setAttribute("x1", sx(ref[0]));
    cross.setAttribute("x2", sx(ref[0]));
    cross.setAttribute("visibility", "visible");
    tip.show(`<div class="t-title">${xFmt(ref[0])}</div>${rows}`, e.clientX, e.clientY);
  });
  svg.addEventListener("pointerleave", () => {
    cross.setAttribute("visibility", "hidden");
    dots.forEach((d) => d.setAttribute("visibility", "hidden"));
    tip.hide();
  });
}

function mountCalibration(el, bins) {
  if (!bins?.length) { el.innerHTML = `<p class="empty">Pas encore de courses terminées avec un pronostic figé.</p>`; return; }
  const W = 380, H = 300, m = { l: 46, r: 14, t: 12, b: 34 };
  const max = Math.min(1, Math.max(0.2, ...bins.flatMap((b) => [b.predit, b.observe])) * 1.1);
  const sx = (v) => m.l + (v / max) * (W - m.l - m.r);
  const sy = (v) => H - m.b - (v / max) * (H - m.t - m.b);
  const t = niceTicks(0, max, 4);
  el.innerHTML = `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Calibration : probabilité prédite contre fréquence observée">
    ${t.map((v) => `<line class="grid-line" x1="${m.l}" x2="${W - m.r}" y1="${sy(v)}" y2="${sy(v)}"/><text x="${m.l - 6}" y="${sy(v) + 4}" text-anchor="end">${fr(v * 100, 0)} %</text><text x="${sx(v)}" y="${H - m.b + 16}" text-anchor="middle">${fr(v * 100, 0)} %</text>`).join("")}
    <line x1="${sx(0)}" y1="${sy(0)}" x2="${sx(max)}" y2="${sy(max)}" stroke="var(--text-2)" stroke-dasharray="4 4" stroke-width="1"/>
    <text x="${W - m.r}" y="${H - 4}" text-anchor="end">probabilité prédite</text>
    ${bins.map((b, i) => `<circle data-i="${i}" cx="${sx(b.predit)}" cy="${sy(b.observe)}" r="${Math.max(4, Math.min(9, 3 + Math.log10(b.n + 1) * 2))}" fill="var(--s-ia)" stroke="var(--surface-1)" stroke-width="2" style="cursor:default"/>`).join("")}
  </svg>`;
  el.querySelectorAll("circle[data-i]").forEach((c) => {
    const b = bins[+c.dataset.i];
    c.addEventListener("pointermove", (e) => tip.show(`<div class="t-title">Tranche ${fr(b.de * 100, 0)}–${fr(b.a * 100, 0)} %</div><div class="t-row"><span>Prédit</span><b>${pct(b.predit)}</b></div><div class="t-row"><span>Observé</span><b>${pct(b.observe)}</b></div><div class="t-row"><span>Chevaux</span><b>${b.n}</b></div>`, e.clientX, e.clientY));
    c.addEventListener("pointerleave", tip.hide);
  });
}

// ------------------------------------------------------------------ résultats
function periodeResultats() {
  const r = state.res;
  if (r.periode === "jour") return [r.jour, r.jour];
  const d = new Date();
  d.setDate(d.getDate() - (+r.periode - 1));
  return [isoLocal(d), todayISO()];
}

function statsResultats(rows) {
  const s = { n: 0, iaWin: 0, iaTop3: 0, iaRet: 0, mkN: 0, mkWin: 0, mkTop3: 0, mkRet: 0, tierce: 0, vN: 0, vWin: 0, vRet: 0,
    plN: 0, iaPlRet: 0, mkPlN: 0, mkPlRet: 0, brN: 0, brWin: 0, brTop3: 0, brRet: 0 };
  for (const r of rows) {
    const ref = r.reference;
    if (!ref || !r.arrivee.length) continue;
    const top3 = r.arrivee.slice(0, 3);
    const gagnant = r.arrivee[0];
    const rapport = r.rapport_gagnant || 0;
    const ia = ref.pronostic[0];
    s.n++;
    if (ia === gagnant) { s.iaWin++; s.iaRet += rapport; }
    if (top3.includes(ia)) s.iaTop3++;
    if (ref.brut?.length) {
      const b = ref.brut[0];
      s.brN++;
      if (b === gagnant) { s.brWin++; s.brRet += rapport; }
      if (top3.includes(b)) s.brTop3++;
    }
    if (ref.fav_marche != null) {
      s.mkN++;
      if (ref.fav_marche === gagnant) { s.mkWin++; s.mkRet += rapport; }
      if (top3.includes(ref.fav_marche)) s.mkTop3++;
    }
    if (top3.length === 3 && ref.pronostic.slice(0, 3).every((n) => top3.includes(n))) s.tierce++;
    for (const v of ref.value) { s.vN++; if (v === gagnant) { s.vWin++; s.vRet += rapport; } }
    const rp = r.rapports_place || {};
    if (Object.keys(rp).length) {  // simple placé : 1 € sur le favori, réglé au rapport placé officiel
      s.plN++;
      s.iaPlRet += rp[String(ia)] || 0;
      if (ref.fav_marche != null) { s.mkPlN++; s.mkPlRet += rp[String(ref.fav_marche)] || 0; }
    }
  }
  const q = (a, b) => (b ? a / b : null);
  return {
    ...s,
    tIaWin: q(s.iaWin, s.n), tIaTop3: q(s.iaTop3, s.n), roiIa: q(s.iaRet - s.n, s.n),
    tBrWin: q(s.brWin, s.brN), tBrTop3: q(s.brTop3, s.brN), roiBr: q(s.brRet - s.brN, s.brN),
    tMkWin: q(s.mkWin, s.mkN), tMkTop3: q(s.mkTop3, s.mkN), roiMk: q(s.mkRet - s.mkN, s.mkN),
    tTierce: q(s.tierce, s.n), roiValue: q(s.vRet - s.vN, s.vN),
    roiIaPlace: q(s.iaPlRet - s.plN, s.plN), roiMkPlace: q(s.mkPlRet - s.mkPlN, s.mkPlN),
  };
}

function filtrerResultats(rows) {
  const r = state.res;
  return rows.filter((x) => (r.groupe === "TOUS" || x.groupe === r.groupe)
    && (r.source === "tous" || x.reference?.source === r.source)
    && (!state.france || x.pays === "FRA")
    && correspond(x, r.q));
}

async function renderResultats(recharger = true) {
  const main = $("#main");
  const [debut, fin] = periodeResultats();
  const cle = `${debut}|${fin}`;
  if (recharger || state.res.cle !== cle || !state.res.rows) {
    if (!state.res.rows) main.innerHTML = SKELETON;
    state.res.rows = await api(`/api/resultats?debut=${debut}&fin=${fin}`);
    state.res.cle = cle;
  }
  if (state.view !== "resultats") return;
  const r = state.res;
  const toutes = filtrerResultats(r.rows);
  const rows = toutes.filter((x) => x.reference);
  const st = statsResultats(rows);
  const seg = (attr, val, label, actuel) => `<button type="button" data-${attr}="${val}" aria-pressed="${val === actuel}">${label}</button>`;
  const focus = document.activeElement?.id;

  main.innerHTML = `
    <div class="hero"><div><div class="eyebrow">Courses terminées</div><h1>Résultats & efficacité de l'IA</h1></div>
      <p class="sub" style="max-width:600px;margin:0">Seuls comptent les pronostics que l'IA n'a pas vus en apprenant : <b>temps réel</b> (figés 2 min avant le départ) et <b>test</b> (période de validation de l'entraînement). Le favori du marché sert d'étalon.</p></div>
    <div class="res-controls">
      <div class="seg" role="group" aria-label="Période">
        ${seg("periode", "jour", "Jour", r.periode)}${seg("periode", "7", "7 jours", r.periode)}${seg("periode", "30", "30 jours", r.periode)}${seg("periode", "60", "60 jours", r.periode)}
      </div>
      ${r.periode === "jour" ? `<input type="date" id="res-jour" value="${r.jour}" aria-label="Jour">` : ""}
      <div class="seg" role="group" aria-label="Discipline">
        ${seg("rgroupe", "TOUS", "Toutes", r.groupe)}${seg("rgroupe", "TROT", "Trot", r.groupe)}${seg("rgroupe", "PLAT", "Plat", r.groupe)}${seg("rgroupe", "OBSTACLE", "Obstacle", r.groupe)}
      </div>
      <select id="res-source" aria-label="Source des pronostics">
        <option value="tous" ${r.source === "tous" ? "selected" : ""}>Toutes sources</option>
        <option value="temps_reel" ${r.source === "temps_reel" ? "selected" : ""}>Temps réel uniquement</option>
        <option value="test" ${r.source === "test" ? "selected" : ""}>Test hors échantillon</option>
      </select>
      <input type="search" id="res-q" class="grow" placeholder="Hippodrome, prix, cheval…" value="${esc(r.q)}" aria-label="Rechercher">
    </div>
    ${st.n ? `
    <div class="grid cols-4" style="margin-bottom:16px">
      ${tile("Favori IA + marché gagnant", pct(st.tIaWin), `marché : ${pct(st.tMkWin)} · IA brute : ${pct(st.tBrWin)} · ${st.n} courses`, "")}
      ${tile("Favori IA dans les 3", pct(st.tIaTop3), `favori du marché : ${pct(st.tMkTop3)} · tiercé IA (désordre) ${pct(st.tTierce)}`)}
      ${tile("ROI favori IA gagnant", signe(st.roiIa, 1), `favori du marché : ${signe(st.roiMk, 1)} · 1 € par course`, cls(st.roiIa))}
      ${tile("ROI favori IA placé", signe(st.roiIaPlace, 1), `favori du marché : ${signe(st.roiMkPlace, 1)} · ${st.plN} courses`, cls(st.roiIaPlace))}
    </div>
    <div class="grid cols-2" style="grid-template-columns:minmax(0,1.4fr) minmax(0,1fr);margin-bottom:8px">
      <section class="card"><div class="card-head"><h2>Favori gagnant par jour</h2><div class="legend"><span><i style="background:var(--s-marche)"></i>Favori du marché</span><span><i style="background:var(--s-ia)"></i>Favori IA + marché</span><span><i style="background:var(--s-brut)"></i>Favori IA brute</span></div></div><div id="ch-jours"></div></section>
      <section class="card stack" style="gap:18px">
        <div><div class="card-head" style="margin-bottom:8px"><h2>Par discipline</h2></div>${tableEfficacite(rows, (x) => x.groupe, Object.keys(GROUPE), (g) => `<span class="disc" data-g="${g}">${GROUPE[g]}</span>`)}</div>
        <div><div class="card-head" style="margin-bottom:8px"><h2>Par niveau de confiance</h2></div>${tableEfficacite(rows, (x) => x.reference.confiance, ["Forte", "Moyenne", "Ouverte"], (k) => k)}</div>
      </section>
    </div>` : `<div class="card empty" style="margin-bottom:16px">Aucun pronostic de référence sur cette période. Les pronostics temps réel s'accumulent quand l'application tourne pendant les réunions ; les pronostics de test apparaissent après un entraînement.</div>`}
    ${listeParJour(toutes)}`;
  if (st.n) mountLineChart($("#ch-jours"), seriesParJour(rows), { height: 220, yFmt: (v) => pct(v, 0), xFmt: jjmm });
  if (focus === "res-q") { const q = $("#res-q"); q.focus(); q.setSelectionRange(q.value.length, q.value.length); }
}

function tableEfficacite(rows, cleDe, cles, label) {
  const lignes = cles.map((k) => [k, statsResultats(rows.filter((x) => cleDe(x) === k))]).filter(([, s]) => s.n);
  if (!lignes.length) return `<p class="empty">–</p>`;
  return `<table class="simple"><thead><tr><th></th><th class="r">Courses</th><th class="r">Gagnant</th><th class="r">Marché</th><th class="r">Brute</th><th class="r">Dans les 3</th><th class="r">ROI G</th><th class="r">ROI P</th></tr></thead><tbody>
    ${lignes.map(([k, s]) => `<tr><td>${label(k)}</td><td class="r">${s.n}</td><td class="r"><b>${pct(s.tIaWin, 0)}</b></td><td class="r">${pct(s.tMkWin, 0)}</td><td class="r">${pct(s.tBrWin, 0)}</td><td class="r">${pct(s.tIaTop3, 0)}</td><td class="r">${signe(s.roiIa, 0)}</td><td class="r">${signe(s.roiIaPlace, 0)}</td></tr>`).join("")}
  </tbody></table>`;
}

function seriesParJour(rows) {
  const jours = {};
  for (const x of rows) (jours[x.date] ||= []).push(x);
  const dates = Object.keys(jours).sort();
  const pts = (f) => dates.map((d) => [new Date(`${d}T12:00:00`).getTime(), f(statsResultats(jours[d]))]).filter((p) => p[1] != null);
  return [
    { name: "Marché", color: "var(--s-marche)", points: pts((s) => s.tMkWin) },
    { name: "IA", color: "var(--s-ia)", points: pts((s) => s.tIaWin) },
    { name: "IA brute", color: "var(--s-brut)", points: pts((s) => s.tBrWin) },
  ];
}

function nbsArrivee(nums, arrivee) {
  return `<span class="nbs">${nums.map((n) => `<span class="nb ${n === arrivee[0] ? "win" : arrivee.slice(0, 3).includes(n) ? "hit" : ""}">${n}</span>`).join("")}</span>`;
}

function listeParJour(rows) {
  const jours = {};
  for (const x of rows) (jours[x.date] ||= []).push(x);
  const dates = Object.keys(jours).sort().reverse();
  if (!dates.length) return `<p class="empty">Aucune course terminée pour ces critères.</p>`;
  return dates.map((d) => {
    const toutes = jours[d];
    const suivies = toutes.filter((x) => x.reference);
    const st = statsResultats(suivies);
    const titre = new Date(`${d}T12:00:00`).toLocaleDateString("fr-FR", { weekday: "long", day: "numeric", month: "long" });
    return `<section class="jour" style="content-visibility:auto;contain-intrinsic-size:auto 500px">
      <div class="jour-head"><h2>${titre}</h2>
        <span class="sub">${suivies.length} courses avec pronostic${st.n ? ` · favori IA gagnant ${pct(st.tIaWin, 0)} (marché ${pct(st.tMkWin, 0)}) · ROI ${signe(st.roiIa, 0)}` : ""}${toutes.length > suivies.length ? ` · <span class="muted">${toutes.length - suivies.length} non suivies</span>` : ""}</span></div>
      ${suivies.length ? `<div style="overflow-x:auto"><table class="res"><tbody>
        ${suivies.map((x) => {
          const ref = x.reference;
          const fav = ref.pronostic[0];
          return `<tr data-href="#/courses/${x.date}/${x.id}">
            <td class="tabular">${hhmm(x.heure_depart)}</td>
            <td><b>R${x.reunion}C${x.course}</b> ${esc(x.hippodrome)}<div class="muted" style="font-size:12px;max-width:260px;overflow:hidden;text-overflow:ellipsis">${esc(x.libelle || "")}</div></td>
            <td><span class="disc" data-g="${x.groupe}">${esc(DISC[x.discipline] || x.discipline)}</span></td>
            <td><div class="muted" style="font-size:11px;margin-bottom:3px">IA + marché</div>${nbsArrivee(ref.pronostic.slice(0, 5), x.arrivee)}</td>
            <td><div class="muted" style="font-size:11px;margin-bottom:3px">IA brute</div>${ref.brut?.length ? nbsArrivee(ref.brut.slice(0, 3), x.arrivee) : `<span class="muted">–</span>`}</td>
            <td><div class="muted" style="font-size:11px;margin-bottom:3px">Arrivée</div><span class="nbs">${x.arrivee.map((n) => `<span class="nb" title="${esc(x.noms[n] || "")}">${n}</span>`).join("")}</span></td>
            <td>${verdictFavori(ref, x.arrivee)} <span class="sub" style="font-size:12px">${esc(x.noms[fav] || `n°${fav}`)}</span><div class="muted" style="font-size:11px">IA ${pct(ref.p[0], 0)} · ${esc(ref.confiance.toLowerCase())}</div></td>
            <td class="r tabular">${x.rapport_gagnant ? euros(x.rapport_gagnant) : "–"}<div class="muted" style="font-size:11px">gagnant</div></td>
            <td class="r"><span class="src ${ref.source}">${ref.source === "temps_reel" ? "temps réel" : "test"}</span></td>
          </tr>`;
        }).join("")}
      </tbody></table></div>` : ""}
    </section>`;
  }).join("");
}

// ------------------------------------------------------------------ performance
const tile = (label, value, hint = "", cls = "") =>
  `<div class="card tile"><span class="label">${label}</span><span class="value ${cls}">${value}</span><span class="hint">${hint}</span></div>`;
const cls = (x) => (!x ? "" : x > 0 ? "pos" : "neg");

const LIB_PARI = { FAVORI_IA: "Favori IA gagnant", VALUE: "Value gagnant", FAVORI_IA_PLACE: "Favori IA placé", VALUE_PLACE: "Value placé",
  VALUE_V1: "Value gagnant · ancienne règle", VALUE_PLACE_V1: "Value placé · ancienne règle" };

async function renderPerformance() {
  const main = $("#main");
  main.innerHTML = SKELETON;
  state.perf = await api("/api/performance");
  state.perfMode ||= "gagnant";
  dessinerPerformance();
}

function dessinerPerformance() {
  const d = state.perf;
  const b = d.bilan, pr = d.pronostics;
  const mode = state.perfMode;
  const reussite = (x) => (x.paris ? x.gagnes / x.paris : null);
  const ligneBilan = (t) => {
    const x = b[t];
    return `<tr><td>${LIB_PARI[t]}</td><td class="r">${x.paris}</td><td class="r">${x.en_cours}</td><td class="r">${pct(reussite(x), 0)}</td><td class="r">${euros(x.mises)}</td><td class="r">${euros(x.retour)}</td><td class="r ${x.benefice > 0 ? "ev-pos" : ""}">${euros(x.benefice)}</td><td class="r"><b>${signe(x.roi, 1)}</b></td></tr>`;
  };
  $("#main").innerHTML = `
    <div class="hero"><div><div class="eyebrow">Suivi en conditions réelles</div><h1>Performance</h1></div>
      <p class="sub" style="max-width:600px;margin:0">Chaque pronostic est figé 2 minutes avant le départ, puis les paris simulés <b>gagnant et placé</b> sont réglés avec les rapports officiels du PMU. Il faut plusieurs centaines de paris avant de conclure : la variance est énorme.</p></div>
    <div class="grid cols-4" style="margin-bottom:16px">
      ${tile("Favori IA · gagnant", signe(b.FAVORI_IA.roi, 1), `ROI · ${b.FAVORI_IA.paris} paris · ${pct(reussite(b.FAVORI_IA), 0)} gagnants`, cls(b.FAVORI_IA.roi))}
      ${tile("Favori IA · placé", signe(b.FAVORI_IA_PLACE.roi, 1), `ROI · ${b.FAVORI_IA_PLACE.paris} paris · ${pct(reussite(b.FAVORI_IA_PLACE), 0)} placés`, cls(b.FAVORI_IA_PLACE.roi))}
      ${tile("Value · gagnant", signe(b.VALUE.roi, 1), `ROI · ${b.VALUE.paris} paris · ${euros(b.VALUE.benefice)}`, cls(b.VALUE.roi))}
      ${tile("Value · placé", signe(b.VALUE_PLACE.roi, 1), `ROI · ${b.VALUE_PLACE.paris} paris · ${euros(b.VALUE_PLACE.benefice)}`, cls(b.VALUE_PLACE.roi))}
    </div>
    <div class="grid cols-2" style="grid-template-columns:minmax(0,1.6fr) minmax(0,1fr);margin-bottom:16px">
      <section class="card"><div class="card-head"><h2>Bénéfice cumulé</h2>
        <div class="res-controls" style="margin:0"><div class="seg" role="group" aria-label="Type de pari">
          <button type="button" data-perfmode="gagnant" aria-pressed="${mode === "gagnant"}">Gagnant</button>
          <button type="button" data-perfmode="place" aria-pressed="${mode === "place"}">Placé</button></div></div></div>
        <div class="legend" style="margin-bottom:8px"><span><i style="background:var(--s-marche)"></i>Value ${mode === "place" ? "placé" : "gagnant"}${b[mode === "place" ? "VALUE_PLACE" : "VALUE"].courbe.length ? "" : ` <span class="muted">(aucun pari réglé pour l'instant)</span>`}</span><span><i style="background:var(--s-ia)"></i>Favori IA ${mode === "place" ? "placé" : "gagnant"} (1 €)</span></div>
        <div id="ch-profit"></div></section>
      <section class="card"><div class="card-head"><h2>Calibration</h2><span class="muted" style="font-size:12px">points proches de la diagonale = fiable</span></div><div id="ch-calib"></div>
        <p class="muted" style="font-size:12px;margin:8px 0 0">Favori IA : ${pct(pr.top1)} gagnant · ${pct(pr.top3)} dans les 3 · ${pr.courses} courses</p>
        <details style="margin-top:10px"><summary class="muted" style="cursor:pointer;font-size:12px">Voir le tableau</summary>
        <table class="simple"><thead><tr><th>Tranche</th><th class="r">Prédit</th><th class="r">Observé</th><th class="r">Chevaux</th></tr></thead>
        <tbody>${d.calibration.map((x) => `<tr><td>${fr(x.de * 100, 0)}–${fr(x.a * 100, 0)} %</td><td class="r">${pct(x.predit)}</td><td class="r">${pct(x.observe)}</td><td class="r">${x.n}</td></tr>`).join("")}</tbody></table></details></section>
    </div>
    <section class="card" style="margin-bottom:16px"><div class="card-head"><h2>Bilan des paris simulés</h2><span class="muted" style="font-size:12px">favori : 1 € par course · value : ¼ Kelly sur 1 000 €</span></div>
      <div style="overflow-x:auto"><table class="simple"><thead><tr><th>Pari</th><th class="r">Réglés</th><th class="r">En cours</th><th class="r">Réussite</th><th class="r">Misé</th><th class="r">Retour</th><th class="r">Bénéfice</th><th class="r">ROI</th></tr></thead>
      <tbody>${["FAVORI_IA", "FAVORI_IA_PLACE", "VALUE", "VALUE_PLACE", "VALUE_V1", "VALUE_PLACE_V1"].filter((t) => b[t]).map(ligneBilan).join("")}</tbody></table></div>
      <p class="muted" style="font-size:12px;margin:10px 0 0">« Ancienne règle » : seuils d'avant le 5 novembre (value ≥ +10 %, cote ≤ 40 ; placé ≥ +8 %), suivis en parallèle pour vérifier que les nouveaux seuils font mieux en conditions réelles.</p>
      <p class="muted" style="font-size:12px;margin:10px 0 0">Les paris sont simulés comme sur <b>l'application PMU</b> : value calculée sur la cote du pari Internet 2 minutes avant le départ, règlement au rapport Internet officiel. C'est la seule mesure qui intègre le mouvement des cotes des dernières minutes ; le backtest, lui, décide avec les cotes finales.</p></section>
    <div class="grid cols-2" style="grid-template-columns:minmax(0,1fr) minmax(0,1.6fr)">
      <section class="card"><div class="card-head"><h2>Par discipline</h2><span class="muted" style="font-size:12px">ROI</span></div>
        <table class="simple"><thead><tr><th></th><th class="r">Fav. G</th><th class="r">Fav. P</th><th class="r">Value G</th><th class="r">Value P</th></tr></thead><tbody>
        ${Object.keys(GROUPE).map((g) => `<tr><td><span class="disc" data-g="${g}">${GROUPE[g]}</span></td>${["FAVORI_IA", "FAVORI_IA_PLACE", "VALUE", "VALUE_PLACE"].map((t) => `<td class="r" title="${b[t].par_groupe[g].paris} paris">${signe(b[t].par_groupe[g].roi, 0)}</td>`).join("")}</tr>`).join("")}
        </tbody></table></section>
      <section class="card"><div class="card-head"><h2>Derniers paris</h2></div>
        ${d.derniers.length ? `<div style="overflow-x:auto"><table class="simple"><thead><tr><th>Départ</th><th>Course</th><th>Pari</th><th class="r">Cote</th><th class="r">Proba IA</th><th class="r">Mise</th><th>Statut</th><th class="r">Retour</th></tr></thead><tbody>
        ${d.derniers.map((x) => `<tr><td class="tabular">${jjmm(x.heure_depart)} ${hhmm(x.heure_depart)}</td><td><a href="#/courses/${x.date}/${x.course_id}">${esc(x.hippodrome)} ${esc(x.course_id.split("-").slice(1).join(""))}</a></td><td>${LIB_PARI[x.type] || esc(x.type)} n°${x.num}</td><td class="r">${x.cote == null ? "–" : `${x.type.endsWith("_PLACE") ? "~" : ""}${fr(x.cote, 1)}`}</td><td class="r">${pct(x.p)}</td><td class="r">${euros(x.mise)}</td><td>${statutPari(x.statut, x.type)}</td><td class="r">${x.retour == null ? "–" : euros(x.retour)}</td></tr>`).join("")}
        </tbody></table></div>` : `<p class="empty">Aucun pari pour l'instant. Laissez l'application tourner pendant les réunions : les paris sont enregistrés automatiquement à H-2 min.</p>`}
      </section>
    </div>`;
  const [tv, tf] = mode === "place" ? ["VALUE_PLACE", "FAVORI_IA_PLACE"] : ["VALUE", "FAVORI_IA"];
  mountLineChart($("#ch-profit"), [
    { name: "Value", color: "var(--s-marche)", points: b[tv].courbe },
    { name: "Favori IA", color: "var(--s-ia)", points: b[tf].courbe },
  ], { height: 250, yFmt: (y) => euros(y, 0), xFmt: (x) => `${jjmm(x)} ${hhmm(x)}`, zeroLine: true });
  mountCalibration($("#ch-calib"), d.calibration);
}

function statutPari(s, type = "") {
  const place = type.endsWith("_PLACE");
  return { GAGNE: `<span class="verdict ok">✓ ${place ? "placé" : "gagné"}</span>`, PERDU: `<span class="verdict ko">✕ perdu</span>`, REMBOURSE: "remboursé", EN_COURS: `<span class="muted">en cours</span>` }[s] || esc(s);
}

// ------------------------------------------------------------------ modèles
async function renderModeles() {
  const main = $("#main");
  main.innerHTML = SKELETON;
  const [m, jobs] = await Promise.all([api("/api/modeles"), api("/api/jobs")]);
  state.jobs = jobs;
  main.innerHTML = `
    <div class="hero"><div><div class="eyebrow">Données & apprentissage</div><h1>Modèles</h1></div>
      <p class="sub" style="max-width:560px;margin:0">Un modèle par famille de disciplines. Validation strictement chronologique : 60 % des courses pour apprendre, 20 % pour doser la fusion avec le marché, les 20 % les plus récentes pour l'évaluation.</p></div>
    <section class="card" style="margin-bottom:16px">
      <div class="card-head"><h2>Mise à jour</h2></div>
      <div class="grid cols-2">
        <div class="stack" style="gap:10px">
          <div><b>1. Récupérer l'historique</b><div class="muted" style="font-size:13px">Courses terminées, performances détaillées et rapports. Environ 20 secondes par jour d'historique.</div></div>
          <div class="actions"><input type="number" id="nb-jours" min="1" max="730" value="180" aria-label="Nombre de jours"><span class="muted">jours</span><button type="button" class="btn" id="btn-historique">Lancer</button></div>
        </div>
        <div class="stack" style="gap:10px">
          <div><b>2. Entraîner les modèles</b><div class="muted" style="font-size:13px">Automatique chaque nuit à 4 h (avec rattrapage des 3 derniers jours si l'application était arrêtée). Au moins 300 courses par discipline.</div></div>
          <div class="actions"><button type="button" class="btn primary" id="btn-train">Entraîner</button></div>
        </div>
      </div>
      <div id="jobs" class="stack" style="gap:12px;margin-top:16px"></div>
    </section>
    <div class="grid cols-3">${Object.entries(m).map(([g, x]) => modeleCard(g, x)).join("")}</div>`;
  renderJobs();
}

function modeleCard(g, x) {
  const mt = x.metriques;
  const ll = mt?.logloss || {};
  const ligne = (label, v, top, gras) => v == null ? "" :
    `<tr><td>${gras ? `<b>${label}</b>` : label}</td><td class="r">${gras ? `<b>${fr(v, 4)}</b>` : fr(v, 4)}</td><td class="r">${top == null ? "–" : gras ? `<b>${pct(top)}</b>` : pct(top)}</td></tr>`;
  const apport = (label, v) => v == null ? "" :
    `<dt>${label}</dt><dd class="${v > 0 ? "ev-pos" : "muted"}">${v > 0 ? "+" : ""}${fr(v, 4)}</dd>`;
  const evol = (x.historique || []).slice(-4);
  return `<section class="card stack" style="gap:16px">
    <div class="card-head" style="margin:0"><h2><span class="disc" data-g="${g}" style="font-size:15px;color:var(--text-1)">${GROUPE[g]}</span></h2>
      ${x.entraine ? `<span class="pill ok">Entraîné</span>` : `<span class="pill warn">A priori</span>`}</div>
    <dl class="kv">
      <dt>Courses en base</dt><dd>${fr(x.courses_en_base, 0)}</dd>
      ${x.periode ? `<dt>Apprentissage</dt><dd>${x.periode.debut.slice(6)}/${x.periode.debut.slice(4, 6)}/${x.periode.debut.slice(2, 4)} → ${x.periode.fin.slice(6)}/${x.periode.fin.slice(4, 6)} · ${fr(x.periode.courses, 0)} courses</dd>` : ""}
      ${x.date ? `<dt>Entraîné le</dt><dd>${esc(x.date)}</dd>` : ""}
      ${x.lgbm ? `<dt>LightGBM</dt><dd>${x.lgbm_arbres} arbres</dd>` : ""}
      <dt>Fusion logit · LightGBM · marché</dt><dd>${fr(x.alpha, 2)} · ${fr(x.alpha2, 2)} · ${fr(x.beta, 2)}</dd>
      <dt>Correction des places (λ₂ · λ₃)</dt><dd>${fr(x.lambda2, 2)} · ${fr(x.lambda3, 2)}</dd>
    </dl>
    ${mt ? `<div><div class="eyebrow" style="margin-bottom:6px">Évaluation hors échantillon · ${mt.courses} courses</div>
      <table class="simple"><thead><tr><th>Log-loss (plus bas = mieux)</th><th class="r"></th><th class="r">Favori gagne</th></tr></thead><tbody>
        ${ligne("Hasard", ll.uniforme)}
        ${ligne("Marché seul", ll.marche, mt.top1.marche)}
        ${ligne("IA brute (sans les cotes)", ll.modele, mt.top1.modele)}
        ${ligne(`IA, anciennes variables${mt.configuration === "anciennes" ? " ✓ retenue" : ""}`, ll.final_anciennes_variables, mt.configuration === "anciennes" ? mt.top1.final : null, mt.configuration === "anciennes")}
        ${ligne(`IA, nouvelles variables${mt.configuration === "sans_lgbm" ? " ✓ retenue" : ""}`, ll.final_sans_lgbm, mt.configuration === "sans_lgbm" ? mt.top1.final : null, mt.configuration === "sans_lgbm")}
        ${ligne(`IA, nouvelles variables + LightGBM${mt.configuration === "complet" ? " ✓ retenue" : ""}`, ll.final_complet ?? ll.final, mt.configuration === "complet" ? mt.top1.final : null, mt.configuration === "complet" || !mt.configuration)}
      </tbody></table>
      <p style="font-size:12px;margin:8px 0 0" class="${mt.gain_vs_marche > 0 ? "verdict ok" : "verdict ko"}">${mt.gain_vs_marche > 0 ? "✓ L'IA bat le marché" : "✕ L'IA ne bat pas encore le marché"} (écart ${fr(mt.gain_vs_marche, 4)})</p>
      ${mt.configuration ? `<p class="muted" style="font-size:12px;margin:4px 0 0">La configuration retenue est la meilleure des trois sur la période de test ; les autres améliorations restent mesurées à chaque entraînement.</p>` : ""}</div>
    <div><div class="eyebrow" style="margin-bottom:6px">Apport de chaque amélioration (log-loss gagnée)</div>
      <dl class="kv">
        ${apport("Nouvelles variables", mt.apport_variables)}
        ${apport("LightGBM", mt.apport_lgbm)}
        ${mt.places?.harville != null ? `<dt>Probabilités de place</dt><dd>${fr(mt.places.harville, 4)} → <b class="${mt.places.corrige < mt.places.harville ? "ev-pos" : ""}">${fr(mt.places.corrige, 4)}</b>${mt.places.retenu === "harville" ? ` <span class="muted">· non retenue</span>` : ""}</dd>` : ""}
        ${(x.segments || []).map((sg) => `<dt>Modèle séparé ${esc(DISC[sg.discipline] || sg.discipline)}</dt><dd>${sg.utilise ? `<span class="ev-pos">utilisé</span>` : `<span class="muted">non retenu</span>`} · ${fr(sg.separe, 4)} contre ${fr(sg.commun, 4)}</dd>`).join("")}
      </dl>
      <p class="muted" style="font-size:12px;margin:8px 0 0">Backtest value : ${mt.value.mises} paris, ROI ${signe(mt.value.roi, 1)} · favori IA : ROI ${signe(mt.favori_modele.roi, 1)}</p></div>`
      : `<p class="empty">Pas encore évalué. Récupérez au moins 300 courses terminées puis lancez l'entraînement.</p>`}
    ${evol.length ? `<div><div class="eyebrow" style="margin-bottom:6px">Entraînements précédents</div>
      <table class="simple"><thead><tr><th>Date</th><th class="r">Courses test</th><th class="r">Écart vs marché</th></tr></thead><tbody>
      ${evol.map((h) => `<tr><td>${esc(h.date || "")}</td><td class="r">${h.courses}</td><td class="r">${h.gain > 0 ? "+" : ""}${fr(h.gain, 4)}</td></tr>`).join("")}
      ${mt ? `<tr><td><b>Actuel</b></td><td class="r"><b>${mt.courses}</b></td><td class="r"><b>${mt.gain_vs_marche > 0 ? "+" : ""}${fr(mt.gain_vs_marche, 4)}</b></td></tr>` : ""}
      </tbody></table></div>` : ""}
    <div><div class="eyebrow" style="margin-bottom:8px">Logit : poids des variables (top 10)</div>${divBars(x.poids.slice(0, 10).map((p) => ({ label: p.label, valeur: p.poids })))}</div>
    ${x.importance_lgbm.length ? `<div><div class="eyebrow" style="margin-bottom:8px">LightGBM : variables les plus utilisées</div>
      <div class="div-bars">${x.importance_lgbm.slice(0, 8).map((v) => `<div class="div-row"><span>${esc(v.label)}</span><span class="bar ia" style="height:8px"><i style="width:${(v.part / x.importance_lgbm[0].part) * 100}%"></i></span><span class="v">${pct(v.part, 0)}</span></div>`).join("")}</div></div>` : ""}
  </section>`;
}

function renderJobs() {
  const el = $("#jobs");
  if (!el) return;
  const noms = { historique: "Historique", entrainement: "Entraînement" };
  el.innerHTML = Object.entries(state.jobs).map(([k, j]) => `
    <div class="job">
      <div style="display:flex;justify-content:space-between;gap:12px;font-size:13px"><b>${noms[k] || k}</b>
        <span class="${j.etat === "erreur" ? "verdict ko" : "muted"}">${esc(j.message || "")}</span></div>
      <div class="progress" role="progressbar" aria-label="${noms[k] || k}" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round((j.progression || 0) * 100)}"><i style="width:${(j.progression || 0) * 100}%"></i></div>
      ${(j.resultats || []).filter((r) => !r.ok).map((r) => `<div class="muted" style="font-size:12px">${GROUPE[r.groupe]} : ${esc(r.message)}</div>`).join("")}
    </div>`).join("");
  $("#btn-historique") && ($("#btn-historique").disabled = state.jobs.historique?.etat === "en_cours");
  $("#btn-train") && ($("#btn-train").disabled = state.jobs.entrainement?.etat === "en_cours");
}

// ------------------------------------------------------------------ temps réel
const rechargerCourse = debounce(() => state.courseId && loadCourse(true).catch(() => {}), 700);
const rechargerAccueil = debounce(() => !state.courseId && state.view === "courses" && loadAccueil(true).catch(() => {}), 1500);
const rechargerResultats = debounce(() => state.view === "resultats" && renderResultats(true).catch(() => {}), 2000);
const rechargerProgramme = debounce(async () => {
  await loadProgramme();
  if (state.view === "courses") renderSidebar();
}, 1500);
const rechargerNext5 = debounce(loadNext5, 1500);

function onEvent(m) {
  if (["course", "programme", "resultat"].includes(m.type)) rechargerNext5();
  if (m.type === "course") {
    const c = trouverCourse(m.id);
    if (c) {
      c.resume = m.resume;
      const row = $(`.c-row[data-id="${m.id}"]`);
      if (row && filtrer(c)) row.outerHTML = courseRow(c);
    }
    if (m.id === state.courseId) rechargerCourse();
    rechargerAccueil();
  } else if (m.type === "programme" && m.date === state.jour) {
    rechargerProgramme();
  } else if (m.type === "resultat") {
    if (state.view === "resultats") rechargerResultats();
    const c = trouverCourse(m.id);
    if (c) toast(`Résultats disponibles : R${c.reunion}C${c.course} ${c.hippodrome}`);
    rechargerProgramme();
    if (m.id === state.courseId) rechargerCourse();
  } else if (m.type === "job") {
    const avant = state.jobs[m.nom]?.etat;
    state.jobs[m.nom] = m.job;
    if (state.view === "modeles") renderJobs();
    if (avant === "en_cours" && m.job.etat !== "en_cours") {
      toast(m.job.etat === "termine" ? `${m.nom === "historique" ? "Historique" : "Entraînement"} terminé : ${m.job.message}` : `Erreur : ${m.job.message}`);
      if (state.view === "modeles") renderModeles();
    }
  }
}

function connectWS() {
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`);
  const live = $("#live");
  ws.onopen = () => { live.dataset.etat = "on"; $(".live-label", live).textContent = "En direct"; };
  ws.onclose = () => {
    live.dataset.etat = "off";
    $(".live-label", live).textContent = "Reconnexion…";
    setTimeout(connectWS, 3000);
  };
  ws.onmessage = (e) => onEvent(JSON.parse(e.data));
}

function tick() {
  $("#clock").textContent = new Date().toLocaleTimeString("fr-FR");
  for (const el of $$(".status[data-depuis]")) el.textContent = depuis(+el.dataset.depuis);
  for (const el of $$(".status[data-depart]")) {
    const ms = +el.dataset.depart;
    el.textContent = statusText(ms, el.dataset.finie === "1", el.dataset.cat);
    const s = (ms - Date.now()) / 1000;
    el.classList.toggle("imminent", el.dataset.finie !== "1" && s > 0 && s < 300);
  }
}

// ------------------------------------------------------------------ initialisation
function init() {
  $("#jour").value = state.jour;
  $$("[data-jour]").forEach((b) => b.addEventListener("click", () => {
    const delta = +b.dataset.jour;
    let j = todayISO();
    if (delta) {
      const d = new Date(`${state.jour}T12:00:00`);
      d.setDate(d.getDate() + delta);
      j = isoLocal(d);
    }
    location.hash = `#/courses/${j}`;
  }));
  $("#jour").addEventListener("change", (e) => e.target.value && (location.hash = `#/courses/${e.target.value}`));

  $$(".chip-btn").forEach((b) => {
    b.setAttribute("aria-pressed", String(b.dataset.filtre === state.filtre));
    b.addEventListener("click", () => {
      state.filtre = b.dataset.filtre;
      localStorage.setItem("filtre", state.filtre);
      $$(".chip-btn").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
      renderSidebar();
      renderNext5();
      renderEnCours();
      if (!state.courseId) loadAccueil(true);
    });
  });
  $("#france").checked = state.france;
  $("#france").addEventListener("change", (e) => {
    state.france = e.target.checked;
    localStorage.setItem("france", state.france ? "1" : "0");
    renderSidebar();
    renderNext5();
    renderEnCours();
    if (!state.courseId) loadAccueil(true);
  });

  $("#recherche").addEventListener("input", debounce((e) => {
    state.recherche = e.target.value;
    renderSidebar();
    if (!state.courseId) loadAccueil(true);
  }, 150));
  $("#main").addEventListener("input", debounce((e) => {
    if (e.target.id === "res-q") { state.res.q = e.target.value; renderResultats(false); }
  }, 200));
  $("#main").addEventListener("change", (e) => {
    if (e.target.id === "res-jour" && e.target.value) { state.res.jour = e.target.value; renderResultats(false); }
    if (e.target.id === "res-source") { state.res.source = e.target.value; renderResultats(false); }
  });

  $("#main").addEventListener("click", async (e) => {
    const fp = e.target.closest("[data-fp]");
    if (fp) {
      state.filtresPartants.has(fp.dataset.fp) ? state.filtresPartants.delete(fp.dataset.fp) : state.filtresPartants.add(fp.dataset.fp);
      renderCourse();
      return;
    }
    const sexe = e.target.closest("[data-sexe]");
    if (sexe) { state.filtreSexe = sexe.dataset.sexe; renderCourse(); return; }
    if (e.target.closest("[data-fp-reset]")) { state.filtresPartants.clear(); state.filtreSexe = "tous"; renderCourse(); return; }
    const perfmode = e.target.closest("[data-perfmode]");
    if (perfmode) { state.perfMode = perfmode.dataset.perfmode; dessinerPerformance(); return; }
    const periode = e.target.closest("[data-periode]");
    if (periode) { state.res.periode = periode.dataset.periode; renderResultats(false); return; }
    const rgroupe = e.target.closest("[data-rgroupe]");
    if (rgroupe) { state.res.groupe = rgroupe.dataset.rgroupe; renderResultats(false); return; }
    const lien = e.target.closest("tr[data-href]");
    if (lien) { location.hash = lien.dataset.href; return; }
    const sort = e.target.closest("[data-sort]");
    if (sort) {
      const col = sort.dataset.sort;
      state.tri = { col, dir: state.tri.col === col ? -state.tri.dir : ["p_final", "p_place", "ev", "mise"].includes(col) ? -1 : 1 };
      renderCourse();
      return;
    }
    const row = e.target.closest("tr[data-num], .prono-item, .value-item");
    if (row && state.detail?.prediction) { openFiche(+row.dataset.num); return; }
    if (e.target.id === "btn-refresh") {
      e.target.disabled = true;
      await api(`/api/course/${state.courseId}/refresh`, { method: "POST" }).catch((err) => toast(err.message));
      await loadCourse(true);
      return;
    }
    if (e.target.id === "btn-historique") {
      const j = +$("#nb-jours").value || 90;
      await api(`/api/jobs/historique?jours=${j}`, { method: "POST" }).then(() => toast(`Récupération de ${j} jours lancée`)).catch((err) => toast(err.message));
    }
    if (e.target.id === "btn-train") {
      await api("/api/jobs/entrainement", { method: "POST" }).then(() => toast("Entraînement lancé")).catch((err) => toast(err.message));
    }
  });

  // Fermeture au clic extérieur pour les navigateurs sans <dialog closedby>
  const dlg = $("#fiche");
  if (!("closedBy" in HTMLDialogElement.prototype)) {
    const dehors = (e) => {
      const r = dlg.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    let pressDehors = false;
    dlg.addEventListener("pointerdown", (e) => { pressDehors = dehors(e); });
    dlg.addEventListener("pointerup", (e) => { if (pressDehors && dehors(e)) dlg.close(); pressDehors = false; });
  }
  dlg.addEventListener("close", () => { state.ficheNum = null; tip.hide(); });

  window.addEventListener("hashchange", route);
  setInterval(tick, 1000);
  setInterval(() => { if (state.jour === todayISO()) rechargerProgramme(); }, 60_000);
  setInterval(loadNext5, 30_000);
  loadNext5();
  tick();
  connectWS();
  route();
}

init();
