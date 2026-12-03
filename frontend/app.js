const CENTRO_TORINO = [45.0703, 7.6869];

const mappa = L.map("mappa").setView(CENTRO_TORINO, 13);
L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 19,
  attribution: "&copy; OpenStreetMap contributors",
}).addTo(mappa);

const livelloPercorso = L.layerGroup().addTo(mappa);
const fermateScelte = { partenza: null, arrivo: null, segnalata: null };
let fermataDellePartenze = null;
let percorsoMostrato = false;
// I criteri dell'ultimo percorso calcolato: servono a spiegare come cambia.
let ultimaRichiesta = null;
let utenti = [];
let idUtenteScelto = null;
let codiciSenzaAscensore = [];
let durateDeiCasi = {};
// Cresce a ogni cambio di utente: una risposta arrivata dopo il cambio è dell'utente di prima.
let versioneDellaPagina = 0;

function testoSicuro(testo) {
  // I nomi arrivano dai dati: si trasformano in testo semplice prima di metterli nella pagina.
  // Anche le virgolette, perché il testo può finire dentro un attributo HTML.
  const contenitore = document.createElement("span");
  contenitore.textContent = testo;
  return contenitore.innerHTML.replaceAll('"', "&quot;");
}

async function chiediAlServer(indirizzo) {
  const risposta = await fetch(indirizzo);
  if (!risposta.ok) {
    throw new Error("Errore del server: " + risposta.status);
  }
  return risposta.json();
}

async function inviaAlServer(indirizzo, dati) {
  const risposta = await fetch(indirizzo, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(dati),
  });
  const contenuto = await risposta.json();
  if (!risposta.ok) {
    // FastAPI mette il motivo dell'errore in "detail".
    throw new Error(typeof contenuto.detail === "string" ? contenuto.detail : "Errore del server: " + risposta.status);
  }
  return contenuto;
}

function aggiungiVoce(elenco, valore, testo) {
  const voce = document.createElement("option");
  voce.value = valore;
  voce.textContent = testo;
  elenco.appendChild(voce);
}

async function mostraOrologio() {
  const stato = await chiediAlServer("/api/stato");
  document.getElementById("orologio").textContent = "Orologio simulato: " + stato.istante_simulato
    + " (fotografia reale dei dati GTT, non dati live)";
  codiciSenzaAscensore = stato.codici_senza_ascensore;
  if (stato.fermate_senza_ascensore.length > 0) {
    document.getElementById("testo-avviso-ascensore").textContent = "Ascensore fuori servizio: "
      + stato.fermate_senza_ascensore.join(", ") + ". Il criterio Accessibile evita di salire e scendere lì.";
    document.getElementById("avviso-ascensore").hidden = false;
  }
  const elencoCasi = document.getElementById("caso");
  for (const caso of stato.casi) {
    aggiungiVoce(elencoCasi, caso, caso);
  }
  durateDeiCasi = stato.durate_previste;
  aggiornaDurata();
}

async function caricaUtentiELinee() {
  utenti = await chiediAlServer("/api/utenti");
  if (utenti.length > 0) {
    idUtenteScelto = utenti[0].id;
  }
  costruisciMenuUtenti();
  const linee = await chiediAlServer("/api/linee");
  const elencoLinee = document.getElementById("linea");
  for (const linea of linee) {
    aggiungiVoce(elencoLinee, linea.route_id, linea.nome);
  }
  // Ora che gli utenti ci sono, si sa se è un operatore.
  aggiornaDurata();
  await mostraSegnalazioni();
}

function testoDellaFermata(fermata) {
  // Le linee distinguono le fermate con lo stesso nome, una per lato della strada.
  let testo = fermata.nome + " (" + fermata.stop_id + ")";
  if (fermata.linee.length > 0) {
    testo += " - linee " + fermata.linee.join(", ");
  } else {
    testo += " - nessuna corsa oggi";
  }
  return testo;
}

function azzeraPerUnAltroUtente() {
  // Un altro utente è un'altra persona: non deve trovare il percorso e il modulo di chi c'era prima.
  versioneDellaPagina = versioneDellaPagina + 1;
  for (const ruolo of ["partenza", "arrivo", "segnalata"]) {
    fermateScelte[ruolo] = null;
    document.getElementById(ruolo).value = "";
    document.getElementById("suggerimenti-" + ruolo).innerHTML = "";
  }
  document.getElementById("meno-cambi").checked = false;
  document.getElementById("accessibile").checked = false;
  aggiornaPulsante();
  livelloPercorso.clearLayers();
  mappa.setView(CENTRO_TORINO, 13);
  percorsoMostrato = false;
  ultimaRichiesta = null;
  fermataDellePartenze = null;
  for (const id of ["spiegazione", "risultato", "partenze", "lettura-ai", "esito-segnalazione"]) {
    document.getElementById(id).innerHTML = "";
  }
  document.getElementById("testo-segnalazione").value = "";
  document.getElementById("caso").selectedIndex = 0;
  document.getElementById("linea").value = "";
  document.getElementById("fine-segnalazione").value = "";
}

function aggiornaDurata() {
  // Con "altro" l'orario lo sceglie chi segnala; l'operatore può cambiare quello previsto.
  const caso = document.getElementById("caso").value;
  const operatore = utenteScelto() !== undefined && utenteScelto().ruolo === "operatore";
  const testo = document.getElementById("durata-prevista");
  if (caso === "altro") {
    testo.textContent = "Con il caso \"altro\" scegli fino a che ora vale la segnalazione.";
  } else if (durateDeiCasi[caso] !== undefined) {
    testo.textContent = "Durata prevista: " + durateDeiCasi[caso] + (operatore ? " (puoi cambiarla)" : "") + ".";
  } else {
    testo.textContent = "";
  }
  document.getElementById("campo-fine").hidden = !(caso === "altro" || operatore);
}

function costruisciMenuUtenti() {
  const scelto = utenteScelto();
  const nome = scelto === undefined ? "Nessun utente" : scelto.nome + " (" + scelto.ruolo + ")";
  document.getElementById("nome-utente-scelto").textContent = nome;
  // Per i lettori di schermo il pulsante dice anche a cosa serve, non solo chi è collegato.
  document.getElementById("pulsante-utente").setAttribute("aria-label", "Cambia utente. Utente attuale: " + nome);
  const elenco = document.getElementById("elenco-utenti");
  elenco.innerHTML = "";
  for (const utente of utenti) {
    const voce = document.createElement("li");
    const pulsante = document.createElement("button");
    pulsante.type = "button";
    pulsante.textContent = utente.nome + " (" + utente.ruolo + ")";
    pulsante.setAttribute("aria-current", String(utente.id === idUtenteScelto));
    pulsante.addEventListener("click", function () {
      scegliUtente(utente.id);
    });
    voce.appendChild(pulsante);
    elenco.appendChild(voce);
  }
}

function apriOChiudiMenuUtenti(aperto) {
  // Senza utenti caricati non c'è niente da mostrare.
  if (utenti.length === 0) {
    aperto = false;
  }
  document.getElementById("elenco-utenti").hidden = !aperto;
  document.getElementById("pulsante-utente").setAttribute("aria-expanded", String(aperto));
}

function scegliUtente(id) {
  apriOChiudiMenuUtenti(false);
  document.getElementById("pulsante-utente").focus();
  if (id === idUtenteScelto) {
    return;
  }
  // Cambiare utente pulisce la pagina; i pulsanti dell'operatore dipendono dall'utente scelto.
  idUtenteScelto = id;
  costruisciMenuUtenti();
  azzeraPerUnAltroUtente();
  aggiornaDurata();
  mostraSegnalazioni().catch(function (errore) {
    document.getElementById("elenco-segnalazioni").textContent = errore.message;
  });
}

function utenteScelto() {
  return utenti.find(function (utente) {
    return utente.id === idUtenteScelto;
  });
}

async function inviaSegnalazione() {
  const esito = document.getElementById("esito-segnalazione");
  // Se gli utenti non si sono caricati, il menu è vuoto.
  if (utenteScelto() === undefined) {
    esito.textContent = "Scegli un utente prima di segnalare.";
    return;
  }
  // Lo controlla anche il server; qui si evita una chiamata inutile e si spiega subito.
  if (document.getElementById("caso").value === "altro"
    && document.getElementById("testo-segnalazione").value.trim() === "") {
    esito.textContent = "Con il caso \"altro\" scrivi cosa succede nella descrizione.";
    document.getElementById("testo-segnalazione").focus();
    return;
  }
  const fermata = fermateScelte.segnalata;
  const dati = {
    id_utente: utenteScelto().id,
    caso: document.getElementById("caso").value,
    route_id: document.getElementById("linea").value,
    stop_id: fermata === null ? "" : fermata.stop_id,
    testo: document.getElementById("testo-segnalazione").value,
    fine_alle: document.getElementById("campo-fine").hidden ? "" : document.getElementById("fine-segnalazione").value,
    percorso: richiestaDaSpiegare(),
  };
  esito.textContent = "Salvataggio in corso...";
  const versione = versioneDellaPagina;
  let salvata;
  try {
    salvata = await inviaAlServer("/api/segnalazioni", dati);
  } catch (errore) {
    if (versione === versioneDellaPagina) {
      esito.textContent = "Segnalazione non salvata: " + errore.message;
    }
    return;
  }
  // La segnalazione è salvata comunque; se l'utente è cambiato, la sua pagina è già pulita.
  if (versione !== versioneDellaPagina) {
    await mostraSegnalazioni();
    return;
  }
  if (salvata.stato === "valida") {
    esito.textContent = "Segnalazione salvata e già valida.";
  } else {
    esito.textContent = "Segnalazione salvata: un operatore deve validarla.";
  }
  // Il modulo si svuota: una fermata vecchia non deve finire nella segnalazione dopo.
  document.getElementById("testo-segnalazione").value = "";
  document.getElementById("lettura-ai").innerHTML = "";
  fermateScelte.segnalata = null;
  document.getElementById("segnalata").value = "";
  document.getElementById("fine-segnalazione").value = "";
  await aggiornaDopoUnaSegnalazione(salvata.spiegazione);
}

function richiestaDaSpiegare() {
  // Solo se sulla mappa c'è ancora il percorso calcolato con quelle fermate.
  if (!percorsoMostrato || fermateScelte.partenza === null || fermateScelte.arrivo === null) {
    return null;
  }
  return ultimaRichiesta;
}

async function decidiSegnalazione(idSegnalazione, azione, fineAlle) {
  const esito = document.getElementById("esito-segnalazione");
  esito.textContent = "Aggiornamento in corso...";
  const versione = versioneDellaPagina;
  let decisa;
  try {
    decisa = await inviaAlServer("/api/segnalazioni/" + idSegnalazione + "/" + azione,
      { id_utente: utenteScelto().id, fine_alle: fineAlle, percorso: richiestaDaSpiegare() });
  } catch (errore) {
    if (versione === versioneDellaPagina) {
      esito.textContent = errore.message;
      await aggiornaDopoUnaSegnalazione("");
    }
    return;
  }
  if (versione !== versioneDellaPagina) {
    await mostraSegnalazioni();
    return;
  }
  esito.textContent = "";
  await aggiornaDopoUnaSegnalazione(decisa.spiegazione);
}

async function leggiConLAI() {
  const testo = document.getElementById("testo-segnalazione").value;
  const riquadro = document.getElementById("lettura-ai");
  riquadro.textContent = "Il modello sta leggendo il testo (sul PC senza GPU la prima volta serve circa un minuto)...";
  const versione = versioneDellaPagina;
  let letta;
  try {
    letta = await inviaAlServer("/api/segnalazioni/leggi", { testo: testo });
  } catch (errore) {
    if (versione === versioneDellaPagina) {
      riquadro.textContent = errore.message;
    }
    return;
  }
  // Il modello può metterci un minuto: se nel frattempo è cambiato l'utente, non si compila niente.
  if (versione !== versioneDellaPagina) {
    return;
  }
  // Il modello propone, l'utente controlla: si compilano solo i campi riconosciuti,
  // quelli scelti a mano restano se il modello non ha capito.
  if (letta.caso !== "") {
    document.getElementById("caso").value = letta.caso;
    aggiornaDurata();
  }
  if (letta.route_id !== "") {
    document.getElementById("linea").value = letta.route_id;
  }
  const elencoFermate = document.getElementById("suggerimenti-segnalata");
  elencoFermate.innerHTML = "";
  if (letta.fermate_possibili.length > 0) {
    sceglieFermataSegnalata(letta.fermate_possibili[0]);
  }
  if (letta.fermate_possibili.length > 1) {
    for (const fermata of letta.fermate_possibili) {
      const voce = document.createElement("li");
      voce.textContent = testoDellaFermata(fermata);
      voce.addEventListener("click", function () {
        sceglieFermataSegnalata(fermata);
        elencoFermate.innerHTML = "";
      });
      elencoFermate.appendChild(voce);
    }
  }
  let html = "<p>Modulo compilato dal modello: controlla i campi prima di inviare.</p>";
  html += elencoHtml(letta.problemi, "avviso");
  if (letta.indizi.length > 0) {
    html += "<p>Indizi dai dati GTT:</p>" + elencoHtml(letta.indizi, "indizi");
  }
  riquadro.innerHTML = html;
}

function sceglieFermataSegnalata(fermata) {
  fermateScelte.segnalata = fermata;
  document.getElementById("segnalata").value = fermata.nome;
}

function elencoHtml(righe, classe) {
  if (righe.length === 0) {
    return "";
  }
  let html = '<ul class="' + classe + '">';
  for (const riga of righe) {
    html += "<li>" + testoSicuro(riga) + "</li>";
  }
  return html + "</ul>";
}

async function aggiornaDopoUnaSegnalazione(spiegazione) {
  document.getElementById("spiegazione").textContent = spiegazione;
  await mostraSegnalazioni();
  // Il controllo del percorso: se ce n'è uno sulla mappa, si ricalcola con le segnalazioni nuove.
  // Se nel frattempo è stata cancellata una fermata, non c'è niente da ricalcolare.
  if (percorsoMostrato && fermateScelte.partenza !== null && fermateScelte.arrivo !== null) {
    await calcolaPercorso();
  }
}

async function mostraSegnalazioni() {
  const segnalazioni = await chiediAlServer("/api/segnalazioni");
  const operatore = utenteScelto() !== undefined && utenteScelto().ruolo === "operatore";
  const contenitore = document.getElementById("elenco-segnalazioni");
  if (segnalazioni.length === 0) {
    contenitore.innerHTML = "<p>Nessuna segnalazione.</p>";
    return;
  }
  let html = "";
  for (const segnalazione of segnalazioni) {
    const stato = segnalazione.stato === "valida" ? "valida" : "da validare";
    html += '<div class="segnalazione"><span class="stato">' + stato + "</span> - " + testoSicuro(segnalazione.caso)
      + ": " + testoSicuro(segnalazione.effetto) + "<br>" + testoSicuro(segnalazione.utente) + ", "
      + segnalazione.creata_alle;
    if (segnalazione.attiva !== "") {
      html += ", attiva " + testoSicuro(segnalazione.attiva);
    }
    if (segnalazione.testo !== "") {
      html += "<br><em>" + testoSicuro(segnalazione.testo) + "</em>";
    }
    // Gli indizi aiutano l'operatore a decidere; non dicono se la segnalazione è vera.
    if (operatore && segnalazione.indizi.length > 0) {
      html += elencoHtml(segnalazione.indizi, "indizi");
    }
    if (operatore && segnalazione.stato === "da_validare") {
      // L'operatore può correggere l'orario di fine prima di validare; vuoto = resta quello previsto.
      html += '<br>Fine: <input type="time" class="fine-da-validare" data-id="' + segnalazione.id + '">'
        + '<br><button type="button" data-id="' + segnalazione.id + '" data-azione="valida">Valida</button>'
        + '<button type="button" data-id="' + segnalazione.id + '" data-azione="respingi">Respingi</button>';
    }
    if (operatore && segnalazione.stato === "valida") {
      html += '<br><button type="button" data-id="' + segnalazione.id + '" data-azione="chiudi">Problema risolto</button>';
    }
    html += "</div>";
  }
  contenitore.innerHTML = html;
  for (const pulsante of contenitore.querySelectorAll("button")) {
    pulsante.addEventListener("click", function () {
      let fineAlle = "";
      const campoFine = contenitore.querySelector('.fine-da-validare[data-id="' + pulsante.dataset.id + '"]');
      if (pulsante.dataset.azione === "valida" && campoFine !== null) {
        fineAlle = campoFine.value;
      }
      decidiSegnalazione(pulsante.dataset.id, pulsante.dataset.azione, fineAlle).catch(function (errore) {
        document.getElementById("esito-segnalazione").textContent = errore.message;
      });
    });
  }
}

function preparaRicerca(ruolo) {
  const casella = document.getElementById(ruolo);
  const elenco = document.getElementById("suggerimenti-" + ruolo);

  casella.addEventListener("input", async function () {
    fermateScelte[ruolo] = null;
    aggiornaPulsante();
    const testo = casella.value.trim();
    if (testo.length < 2) {
      elenco.innerHTML = "";
      return;
    }
    let fermate;
    try {
      fermate = await chiediAlServer("/api/fermate?testo=" + encodeURIComponent(testo));
    } catch (errore) {
      elenco.innerHTML = "<li>Ricerca non disponibile: " + testoSicuro(errore.message) + "</li>";
      return;
    }
    // Se nel frattempo il testo è cambiato, questi risultati sono vecchi.
    if (casella.value.trim() !== testo) {
      return;
    }
    elenco.innerHTML = "";
    for (const fermata of fermate) {
      const voce = document.createElement("li");
      voce.textContent = testoDellaFermata(fermata);
      voce.addEventListener("click", function () {
        fermateScelte[ruolo] = fermata;
        casella.value = fermata.nome;
        elenco.innerHTML = "";
        mappa.setView([fermata.lat, fermata.lon], 16);
        aggiornaPulsante();
      });
      elenco.appendChild(voce);
    }
  });
}

function aggiornaPulsante() {
  const pronto = fermateScelte.partenza !== null && fermateScelte.arrivo !== null;
  document.getElementById("calcola").disabled = !pronto;
}

async function calcolaPercorso() {
  const risultato = document.getElementById("risultato");
  document.getElementById("partenze").innerHTML = "";
  fermataDellePartenze = null;
  if (fermateScelte.partenza.stop_id === fermateScelte.arrivo.stop_id) {
    risultato.innerHTML = '<p class="avviso">Partenza e arrivo sono la stessa fermata.</p>';
    livelloPercorso.clearLayers();
    return;
  }
  risultato.textContent = "Calcolo in corso...";
  const parametri = new URLSearchParams({
    origine: fermateScelte.partenza.stop_id,
    destinazione: fermateScelte.arrivo.stop_id,
    meno_cambi: document.getElementById("meno-cambi").checked,
    accessibile: document.getElementById("accessibile").checked,
  });
  ultimaRichiesta = {
    origine: fermateScelte.partenza.stop_id,
    destinazione: fermateScelte.arrivo.stop_id,
    meno_cambi: document.getElementById("meno-cambi").checked,
    accessibile: document.getElementById("accessibile").checked,
  };
  const versione = versioneDellaPagina;
  let percorso;
  try {
    percorso = await chiediAlServer("/api/percorso?" + parametri.toString());
  } catch (errore) {
    // Il percorso vecchio sparisce: i criteri della richiesta fallita non corrispondono più alla mappa.
    if (versione === versioneDellaPagina) {
      risultato.textContent = errore.message;
      livelloPercorso.clearLayers();
      percorsoMostrato = false;
    }
    return;
  }
  if (versione !== versioneDellaPagina) {
    return;
  }
  livelloPercorso.clearLayers();
  percorsoMostrato = true;
  if (!percorso.trovato) {
    risultato.innerHTML = '<p class="avviso">Nessun percorso trovato con questi criteri.</p>'
      + descriviSegnalazioniApplicate(percorso.segnalazioni_applicate);
    return;
  }
  mostraPercorsoNelPannello(percorso);
  disegnaPercorso(percorso);
}

function descriviSegnalazioniApplicate(segnalazioni) {
  if (segnalazioni.length === 0) {
    return "";
  }
  // Sono tutte le segnalazioni valide della città, non solo quelle sul percorso.
  let html = '<p class="avviso">Segnalazioni valide considerate nel calcolo:</p><ul>';
  for (const segnalazione of segnalazioni) {
    html += "<li>" + testoSicuro(segnalazione.caso) + ": " + testoSicuro(segnalazione.effetto) + "</li>";
  }
  return html + "</ul>";
}

function mostraPercorsoNelPannello(percorso) {
  const cambi = percorso.cambi + (percorso.cambi === 1 ? " cambio" : " cambi");
  let html = descriviSegnalazioniApplicate(percorso.segnalazioni_applicate);
  if (percorso.orari_veri) {
    const giorno = percorso.giorno_dopo ? " del giorno dopo" : "";
    html += '<p class="riepilogo">Arrivo alle ' + percorso.arrivo_alle + giorno + ", " + percorso.durata_minuti
      + " minuti, " + cambi + "</p>";
  } else {
    html += '<p class="riepilogo">Totale circa ' + Math.round(percorso.totale_minuti) + " minuti, " + cambi + "</p>"
      + '<p class="avviso">Orari veri non disponibili: i tempi sono medie.</p>';
  }
  for (const tratto of percorso.tratti) {
    const prima = tratto.fermate[0];
    const ultima = tratto.fermate[tratto.fermate.length - 1];
    html += '<div class="tratto">';
    if (tratto.tipo === "a_piedi") {
      html += "A piedi fino a " + testoSicuro(ultima.nome)
        + '<div class="dettaglio">circa ' + Math.max(1, Math.round(tratto.minuti)) + " minuti</div>";
    } else {
      let dettaglio;
      if (percorso.orari_veri) {
        dettaglio = "parte alle " + tratto.parte_alle + (tratto.tempo_reale ? " (in tempo reale)" : " (da orario)")
          + ", arriva alle " + tratto.arriva_alle;
      } else {
        dettaglio = "attesa media circa " + Math.round(tratto.attesa_minuti) + " minuti, circa "
          + Math.round(tratto.minuti) + " minuti a bordo";
      }
      html += '<span class="linea">' + testoSicuro(tratto.linea) + "</span> da "
        + '<span class="fermata-cliccabile" data-fermata="' + testoSicuro(prima.stop_id) + '">'
        + testoSicuro(prima.nome) + "</span> a " + testoSicuro(ultima.nome)
        + '<div class="dettaglio">' + dettaglio + "</div>";
    }
    html += "</div>";
  }
  html += avvisoAscensoreDelPercorso(percorso);
  // Gli avvisi GTT si mostrano soltanto: non dicono quali fermate sono saltate.
  if (percorso.avvisi.length > 0) {
    html += '<p class="riepilogo">Avvisi GTT sulle linee del percorso</p><ul>';
    for (const titolo of percorso.avvisi) {
      html += '<li class="dettaglio">' + testoSicuro(titolo) + "</li>";
    }
    html += "</ul>";
  }
  let nota = "Clicca una fermata di salita per le prossime partenze.";
  if (percorso.orari_veri) {
    nota = "Il percorso è scelto con i tempi medi delle prossime ore; gli orari sono quelli delle prime corse "
      + "dopo l'orologio simulato. " + nota;
  }
  html += '<p class="dettaglio">' + nota + "</p>";
  const risultato = document.getElementById("risultato");
  risultato.innerHTML = html;
  for (const elemento of risultato.querySelectorAll(".fermata-cliccabile")) {
    elemento.addEventListener("click", function () {
      mostraPartenze(elemento.dataset.fermata, elemento.textContent);
    });
  }
}

function avvisoAscensoreDelPercorso(percorso) {
  // L'ascensore serve solo dove si sale o si scende: passarci a bordo non conta.
  const nomi = [];
  for (const tratto of percorso.tratti) {
    const salitaEDiscesa = [tratto.fermate[0], tratto.fermate[tratto.fermate.length - 1]];
    for (const fermata of salitaEDiscesa) {
      if (codiciSenzaAscensore.includes(fermata.stop_id) && !nomi.includes(fermata.nome)) {
        nomi.push(fermata.nome);
      }
    }
  }
  if (nomi.length === 0) {
    return "";
  }
  const testo = "Il percorso sale o scende a " + nomi.join(", ") + ", dove l'ascensore è fuori servizio. "
    + "Chi ha bisogno dell'ascensore può usare il criterio Accessibile.";
  return '<p class="avviso">' + testoSicuro(testo) + "</p>";
}

function disegnaPercorso(percorso) {
  const tuttiIPunti = [];
  for (const tratto of percorso.tratti) {
    // Il tracciato vero c'è solo per i mezzi; a piedi, o se manca, linee dritte tra le fermate.
    let punti = tratto.fermate.map(function (fermata) {
      return [fermata.lat, fermata.lon];
    });
    if (tratto.tipo === "mezzo" && tratto.tracciato) {
      punti = tratto.tracciato;
    }
    tuttiIPunti.push(...punti);
    const stile = tratto.tipo === "a_piedi"
      ? { color: "#5b6475", weight: 4, dashArray: "6 8" }
      : { color: "#1f5fbf", weight: 6 };
    L.polyline(punti, stile).addTo(livelloPercorso);
    const salita = tratto.fermate[0];
    const segnaposto = L.circleMarker([salita.lat, salita.lon], { radius: 7, color: "#c8102e", fillOpacity: 1 });
    // Leaflet inserisce il testo del tooltip come HTML: va protetto come nel pannello.
    segnaposto.bindTooltip(testoSicuro(salita.nome));
    segnaposto.on("click", function () {
      mostraPartenze(salita.stop_id, salita.nome);
    });
    segnaposto.addTo(livelloPercorso);
  }
  const arrivo = percorso.tratti[percorso.tratti.length - 1].fermate.slice(-1)[0];
  L.circleMarker([arrivo.lat, arrivo.lon], { radius: 8, color: "#1d2330", fillOpacity: 1 })
    .bindTooltip("Arrivo: " + testoSicuro(arrivo.nome))
    .addTo(livelloPercorso);
  mappa.fitBounds(tuttiIPunti, { padding: [40, 40] });
}

async function mostraPartenze(codiceFermata, nomeFermata) {
  const contenitore = document.getElementById("partenze");
  contenitore.textContent = "Caricamento delle partenze...";
  fermataDellePartenze = codiceFermata;
  let partenze;
  try {
    partenze = await chiediAlServer("/api/partenze?fermata=" + encodeURIComponent(codiceFermata));
  } catch (errore) {
    if (fermataDellePartenze === codiceFermata) {
      contenitore.textContent = "Partenze non disponibili: " + errore.message;
    }
    return;
  }
  // Se nel frattempo è stata cliccata un'altra fermata, questa risposta è vecchia.
  if (fermataDellePartenze !== codiceFermata) {
    return;
  }
  let html = "<h3>Prossime partenze da " + testoSicuro(nomeFermata) + "</h3>";
  if (partenze.length === 0) {
    html += "<p>Nessuna partenza nelle prossime ore.</p>";
  } else {
    html += "<table><tr><th>Linea</th><th>Direzione</th><th>Orario</th><th>Previsto</th></tr>";
    for (const partenza of partenze) {
      let previsto = "solo orario";
      if (partenza.tempo_reale) {
        const segno = partenza.ritardo_minuti > 0 ? "+" : "";
        previsto = partenza.prevista + " (" + segno + partenza.ritardo_minuti + " min)";
      }
      let destinazione = testoSicuro(partenza.destinazione);
      if (partenza.segnalazioni.length > 0) {
        destinazione += '<br><span class="avviso">segnalazione: ' + testoSicuro(partenza.segnalazioni.join(", "))
          + "</span>";
      }
      html += "<tr><td>" + testoSicuro(partenza.linea) + "</td><td>" + destinazione
        + "</td><td>" + partenza.programmata + "</td><td>" + previsto + "</td></tr>";
    }
    html += "</table>";
  }
  contenitore.innerHTML = html;
}

preparaRicerca("partenza");
preparaRicerca("arrivo");
preparaRicerca("segnalata");
document.getElementById("calcola").addEventListener("click", function () {
  document.getElementById("spiegazione").textContent = "";
  calcolaPercorso().catch(function (errore) {
    document.getElementById("risultato").textContent = errore.message;
  });
});
document.getElementById("leggi-segnalazione").addEventListener("click", function () {
  leggiConLAI().catch(function (errore) {
    document.getElementById("lettura-ai").textContent = errore.message;
  });
});
document.getElementById("invia-segnalazione").addEventListener("click", function () {
  inviaSegnalazione().catch(function (errore) {
    document.getElementById("esito-segnalazione").textContent = errore.message;
  });
});
function apriOChiudiAvvisoAscensore(aperto) {
  // Chiuso resta l'etichetta piccola, così l'avviso si può riaprire.
  document.getElementById("dettaglio-avviso-ascensore").hidden = !aperto;
  document.getElementById("apri-avviso-ascensore").hidden = aperto;
  document.getElementById("apri-avviso-ascensore").setAttribute("aria-expanded", String(aperto));
  // Il pulsante cliccato sparisce: il focus passa all'altro, così chi usa la tastiera non lo perde.
  if (aperto) {
    document.getElementById("chiudi-avviso-ascensore").focus();
  } else {
    document.getElementById("apri-avviso-ascensore").focus();
  }
}

document.getElementById("apri-avviso-ascensore").addEventListener("click", function () {
  apriOChiudiAvvisoAscensore(true);
});
document.getElementById("chiudi-avviso-ascensore").addEventListener("click", function () {
  apriOChiudiAvvisoAscensore(false);
});
document.getElementById("caso").addEventListener("change", aggiornaDurata);
document.getElementById("pulsante-utente").addEventListener("click", function () {
  const aperto = !document.getElementById("elenco-utenti").hidden;
  apriOChiudiMenuUtenti(!aperto);
});
// Il menu si chiude cliccando fuori oppure con il tasto Esc.
document.addEventListener("click", function (evento) {
  if (!document.getElementById("menu-utente").contains(evento.target)) {
    apriOChiudiMenuUtenti(false);
  }
});
// Anche quando il focus esce dal menu con il tasto Tab. Se il focus non va da nessuna
// parte (clic su una zona vuota, o browser che non danno il focus ai pulsanti) decide il clic.
document.getElementById("menu-utente").addEventListener("focusout", function (evento) {
  if (evento.relatedTarget !== null && !document.getElementById("menu-utente").contains(evento.relatedTarget)) {
    apriOChiudiMenuUtenti(false);
  }
});
document.addEventListener("keydown", function (evento) {
  if (evento.key === "Escape" && !document.getElementById("elenco-utenti").hidden) {
    apriOChiudiMenuUtenti(false);
    document.getElementById("pulsante-utente").focus();
  }
});
mostraOrologio().catch(function (errore) {
  document.getElementById("orologio").textContent = errore.message;
});
caricaUtentiELinee().catch(function (errore) {
  // Se sono fallite solo le linee o le segnalazioni, gli utenti ci sono e l'etichetta resta.
  if (utenti.length === 0) {
    document.getElementById("nome-utente-scelto").textContent = "Utenti non disponibili";
  }
  document.getElementById("elenco-segnalazioni").textContent = errore.message;
});
