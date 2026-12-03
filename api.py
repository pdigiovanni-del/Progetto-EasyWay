from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import config
import dati_realtime
import db
import flusso_ai
import rete as modulo_rete

CARTELLA_FRONTEND = Path(__file__).parent / "frontend"
MASSIMO_RISULTATI_RICERCA = 10

# Tutto si carica una volta all'avvio (35-70 secondi): la rete del giorno simulato e i
# dati real-time della fotografia (vedi config.py).
rete = modulo_rete.costruisci_rete(config.ISTANTE_SIMULATO)
ritardi_misurati = modulo_rete.calcola_ritardi_misurati(rete["orari"], dati_realtime.carica_ritardi(), config.DATA_SIMULATA)
avvisi_attivi = dati_realtime.filtra_avvisi_attivi(dati_realtime.carica_avvisi(), config.ISTANTE_SIMULATO)
elementi_degli_avvisi = dati_realtime.carica_elementi_degli_avvisi()
fermate_senza_ascensore = dati_realtime.trova_fermate_senza_ascensore(avvisi_attivi, elementi_degli_avvisi, rete["fermate"])
fermate_per_codice = rete["fermate"].set_index("stop_id")
nomi_linee = rete["linee"].set_index("route_id")["route_short_name"]

# Avvisi GTT per linea: si mostrano soltanto, perché non dicono quali fermate sono saltate.
avvisi_per_linea = {}
elementi_attivi = elementi_degli_avvisi[elementi_degli_avvisi["alert_id"].isin(avvisi_attivi["alert_id"])]
titoli_avvisi = avvisi_attivi.set_index("alert_id")["header_text"]
for elemento in elementi_attivi[elementi_attivi["route_id"] != ""].drop_duplicates(["alert_id", "route_id"]).itertuples():
    avvisi_per_linea.setdefault(elemento.route_id, []).append(titoli_avvisi[elemento.alert_id])
# Avvisi per tutta l'azienda urbana (per esempio uno sciopero): nessuna linea, fermata o corsa.
solo_azienda = ((elementi_attivi["agency_id"] == "U") & (elementi_attivi["route_id"] == "")
                & (elementi_attivi["stop_id"] == "") & (elementi_attivi["trip_id"] == ""))
avvisi_aziendali = []
for codice_avviso in elementi_attivi[solo_azienda]["alert_id"].unique():
    avvisi_aziendali.append(titoli_avvisi[codice_avviso])

# Quello che serve al flusso AI. I test sostituiscono i due modelli con modelli finti.
posizioni = dati_realtime.prepara_posizioni_per_la_mappa(dati_realtime.carica_posizioni(), rete["linee"])
contesto_ai = flusso_ai.prepara_contesto(rete, avvisi_per_linea, avvisi_aziendali, posizioni, ritardi_misurati,
                                         fermate_senza_ascensore)

# I test sostituiscono questo percorso con un database temporaneo.
percorso_database = db.PERCORSO_DATABASE
db.crea_database(percorso_database)
STATI_VISIBILI = ["da_validare", "valida"]
# Azione dell'operatore -> (stato da cui si parte, stato in cui si arriva).
AZIONI_OPERATORE = {
    "valida": ("da_validare", "valida"),
    "respingi": ("da_validare", "respinta"),
    "chiudi": ("valida", "chiusa"),
}

app = FastAPI(title="EasyWay")


@app.middleware("http")
async def ricontrolla_i_file_della_pagina(richiesta, prossimo_passo):
    # Senza questa intestazione il browser può usare per ore un app.js vecchio dopo una
    # modifica: con "no-cache" chiede ogni volta se il file è cambiato (se no, risposta 304).
    risposta = await prossimo_passo(richiesta)
    if not richiesta.url.path.startswith("/api/"):
        risposta.headers["Cache-Control"] = "no-cache"
    return risposta


class PercorsoMostrato(BaseModel):
    origine: str
    destinazione: str
    meno_cambi: bool = False
    accessibile: bool = False


class NuovaSegnalazione(BaseModel):
    id_utente: int
    caso: str
    route_id: str = ""
    stop_id: str = ""
    testo: str = ""
    # "17:30": obbligatorio con il caso "altro"; per gli altri casi solo l'operatore può cambiarlo.
    fine_alle: str = ""
    # Il percorso sulla mappa, se c'è: serve a spiegare come cambia.
    percorso: PercorsoMostrato | None = None


class DecisioneOperatore(BaseModel):
    id_utente: int
    # Quando valida, l'operatore può correggere l'orario di fine; vuoto = resta quello di prima.
    # Con "respingi" e "chiudi" la fine non conta e il campo si ignora.
    fine_alle: str = ""
    percorso: PercorsoMostrato | None = None


class TestoDaLeggere(BaseModel):
    testo: str


def descrivi_fermata(codice):
    fermata = fermate_per_codice.loc[codice]
    return {
        "stop_id": codice,
        "nome": fermata["stop_name"],
        "lat": float(fermata["stop_lat"]),
        "lon": float(fermata["stop_lon"]),
    }


def controlla_fermata(codice):
    if codice not in fermate_per_codice.index:
        raise HTTPException(status_code=404, detail=f"Fermata {codice} non trovata")


@app.get("/api/stato")
def stato():
    nomi_senza_ascensore = [fermate_per_codice.loc[codice, "stop_name"] for codice in fermate_senza_ascensore]
    return {
        "istante_simulato": config.ISTANTE_SIMULATO.strftime("%d/%m/%Y %H:%M"),
        "fermate_senza_ascensore": nomi_senza_ascensore,
        # I codici servono alla pagina per capire se il percorso passa da quelle fermate.
        "codici_senza_ascensore": list(fermate_senza_ascensore),
        "casi": modulo_rete.CASI,
        "durate_previste": durate_previste(),
    }


def chiave_di_ordine_della_linea(nome):
    # "4" prima di "10" e "10" prima di "10N": prima il numero iniziale, poi il resto del nome.
    cifre = ""
    for carattere in nome:
        if not carattere.isdigit():
            break
        cifre = cifre + carattere
    numero = int(cifre) if cifre != "" else 10000
    return (numero, nome)


# Molte fermate hanno lo stesso nome (una per lato della strada): nei suggerimenti le
# linee che ci passano nel giorno simulato aiutano a scegliere quella giusta.
linee_per_fermata = {}
for codice_fermata, codici_linee in rete["orari"].groupby("stop_id")["route_id"].unique().items():
    nomi = [str(nomi_linee[codice_linea]) for codice_linea in codici_linee]
    nomi.sort(key=chiave_di_ordine_della_linea)
    linee_per_fermata[codice_fermata] = nomi


def descrivi_fermata_da_scegliere(codice):
    descritta = descrivi_fermata(codice)
    descritta["linee"] = linee_per_fermata.get(codice, [])
    return descritta


@app.get("/api/linee")
def linee():
    # Solo le linee con corse nel giorno simulato: una segnalazione sulle altre non avrebbe effetto.
    con_corse = rete["linee"][rete["linee"]["route_id"].isin(set(rete["orari"]["route_id"]))]
    elenco = [{"route_id": riga.route_id, "nome": riga.route_short_name} for riga in con_corse.itertuples()]
    elenco.sort(key=lambda linea: chiave_di_ordine_della_linea(linea["nome"]))
    return elenco


@app.get("/api/utenti")
def utenti():
    return db.elenca_utenti(percorso_database)


def testo_dell_effetto(caso, route_id, stop_id):
    effetto = modulo_rete.effetto_della_segnalazione(caso, route_id, stop_id)
    # Con un GTFS diverso il database può citare codici che non esistono più: si mostra il codice.
    if effetto is None:
        return "non cambia i percorsi"
    if effetto[0] == "linea":
        return "esclude la linea " + str(nomi_linee.get(effetto[1], effetto[1]))
    if effetto[1] in fermate_per_codice.index:
        return "esclude la fermata " + fermate_per_codice.loc[effetto[1], "stop_name"]
    return "esclude la fermata " + effetto[1]


def minuti_dell_orologio():
    return modulo_rete.secondi_dalla_mezzanotte(config.ISTANTE_SIMULATO) // 60


def durate_previste():
    # Per ogni caso il testo da mostrare nel modulo; "" per "altro", dove sceglie chi segnala.
    durate = {}
    for caso in modulo_rete.CASI:
        fine = modulo_rete.fine_prevista(caso, minuti_dell_orologio())
        durate[caso] = "" if fine is None else testo_della_fine(fine)
    return durate


def testo_della_fine(fine_in_minuti):
    orario = modulo_rete.minuti_in_orario(fine_in_minuti)
    if orario == "fine giornata":
        return "fino a fine giornata"
    return "fino alle " + orario


def descrivi_segnalazione(segnalazione):
    # Le segnalazioni salvate con una versione precedente del database non hanno una fine.
    attiva = ""
    if segnalazione["fine_in_minuti"] is not None:
        attiva = testo_della_fine(segnalazione["fine_in_minuti"])
    testo_effetto = testo_dell_effetto(segnalazione["caso"], segnalazione["route_id"], segnalazione["stop_id"])
    return {
        "id": segnalazione["id"],
        "utente": segnalazione["nome_utente"],
        "ruolo": segnalazione["ruolo_utente"],
        "caso": segnalazione["caso"],
        "testo": segnalazione["testo"],
        "creata_alle": segnalazione["creata_alle"],
        "stato": segnalazione["stato"],
        "effetto": testo_effetto,
        "attiva": attiva,
        "indizi": flusso_ai.trova_indizi(contesto_ai, segnalazione["caso"], segnalazione["route_id"]),
    }


def richiesta_del_percorso(percorso_mostrato):
    if percorso_mostrato is None:
        return None
    controlla_fermata(percorso_mostrato.origine)
    controlla_fermata(percorso_mostrato.destinazione)
    return percorso_mostrato.model_dump()


@app.post("/api/segnalazioni/leggi")
def leggi_segnalazione(da_leggere: TestoDaLeggere):
    # Grafo di lettura: il modello estrae caso, linea e fermata; il codice li collega ai
    # dati GTT e cerca indizi. Il risultato compila il modulo, l'utente conferma.
    testo = da_leggere.testo.strip()
    if testo == "":
        raise HTTPException(status_code=400, detail="Scrivi prima cosa succede")
    risultato = flusso_ai.grafo_lettura.invoke({"contesto": contesto_ai, "testo": testo, "problemi": []})
    proposta = risultato["proposta"]
    return {
        "caso": proposta["caso"],
        "route_id": proposta["route_id"],
        "fermate_possibili": [descrivi_fermata_da_scegliere(codice) for codice in proposta["fermate_possibili"]],
        "problemi": risultato["problemi"],
        "indizi": risultato["indizi"],
    }


@app.get("/api/segnalazioni")
def elenco_segnalazioni():
    trovate = db.elenca_segnalazioni(percorso_database, STATI_VISIBILI)
    return [descrivi_segnalazione(segnalazione) for segnalazione in trovate]


@app.post("/api/segnalazioni")
def nuova_segnalazione(segnalazione: NuovaSegnalazione):
    utente = db.trova_utente(percorso_database, segnalazione.id_utente)
    if utente is None:
        raise HTTPException(status_code=404, detail="Utente non trovato")
    if segnalazione.route_id != "" and segnalazione.route_id not in nomi_linee.index:
        raise HTTPException(status_code=404, detail="Linea non trovata")
    if segnalazione.stop_id != "":
        controlla_fermata(segnalazione.stop_id)
    errore = modulo_rete.controlla_segnalazione(segnalazione.caso, segnalazione.route_id, segnalazione.stop_id,
                                                segnalazione.testo)
    if errore is not None:
        raise HTTPException(status_code=400, detail=errore)
    fine = modulo_rete.fine_prevista(segnalazione.caso, minuti_dell_orologio())
    if segnalazione.caso == "altro" and segnalazione.fine_alle.strip() == "":
        raise HTTPException(status_code=400, detail="Per il caso altro serve l'orario di fine")
    if segnalazione.fine_alle.strip() != "":
        if segnalazione.caso != "altro" and utente["ruolo"] != "operatore":
            raise HTTPException(status_code=403, detail="Solo un operatore può cambiare la durata prevista")
        fine, errore = modulo_rete.controlla_orario_di_fine(segnalazione.fine_alle, minuti_dell_orologio())
        if errore is not None:
            raise HTTPException(status_code=400, detail=errore)
    campi = {"caso": segnalazione.caso, "route_id": segnalazione.route_id, "stop_id": segnalazione.stop_id,
             "testo": segnalazione.testo.strip(), "fine_in_minuti": fine}
    # Grafo di invio: salvataggio, ricalcolo del percorso mostrato, spiegazione.
    risultato = flusso_ai.grafo_invio.invoke({
        "contesto": contesto_ai,
        "percorso_database": str(percorso_database),
        "azione": "nuova",
        "utente": utente,
        "campi": campi,
        "testo_effetto": testo_dell_effetto(segnalazione.caso, segnalazione.route_id, segnalazione.stop_id),
        "richiesta_percorso": richiesta_del_percorso(segnalazione.percorso),
    })
    return {"id": risultato["id_segnalazione"], "stato": risultato["stato_segnalazione"],
            "spiegazione": risultato["spiegazione"], "spiegazione_dal_modello": risultato["spiegazione_dal_modello"]}


@app.post("/api/segnalazioni/{id_segnalazione}/{azione}")
def decidi_segnalazione(id_segnalazione: int, azione: str, decisione: DecisioneOperatore):
    if azione not in AZIONI_OPERATORE:
        raise HTTPException(status_code=404, detail="Azione non valida: " + azione)
    utente = db.trova_utente(percorso_database, decisione.id_utente)
    if utente is None or utente["ruolo"] != "operatore":
        raise HTTPException(status_code=403, detail="Solo un operatore può decidere sulle segnalazioni")
    segnalazione = db.trova_segnalazione(percorso_database, id_segnalazione)
    if segnalazione is None:
        raise HTTPException(status_code=404, detail="Segnalazione non trovata")
    stato_di_partenza, nuovo_stato = AZIONI_OPERATORE[azione]
    if segnalazione["stato"] != stato_di_partenza:
        raise HTTPException(status_code=409, detail="La segnalazione è già " + segnalazione["stato"])
    nuova_fine = None
    if azione == "valida" and decisione.fine_alle.strip() != "":
        nuova_fine, errore = modulo_rete.controlla_orario_di_fine(decisione.fine_alle, minuti_dell_orologio())
        if errore is not None:
            raise HTTPException(status_code=400, detail=errore)
    risultato = flusso_ai.grafo_invio.invoke({
        "contesto": contesto_ai,
        "percorso_database": str(percorso_database),
        "azione": azione,
        "utente": utente,
        "id_segnalazione": id_segnalazione,
        "nuovo_stato": nuovo_stato,
        "fine_in_minuti": nuova_fine,
        "testo_effetto": testo_dell_effetto(segnalazione["caso"], segnalazione["route_id"], segnalazione["stop_id"]),
        "richiesta_percorso": richiesta_del_percorso(decisione.percorso),
    })
    return {"id": id_segnalazione, "stato": risultato["stato_segnalazione"], "spiegazione": risultato["spiegazione"],
            "spiegazione_dal_modello": risultato["spiegazione_dal_modello"]}


@app.get("/api/fermate")
def cerca_fermate(testo: str):
    testo = testo.strip()
    if len(testo) < 2:
        return []
    trovate = modulo_rete.cerca_fermate_per_nome(rete["fermate"], testo, MASSIMO_RISULTATI_RICERCA)
    return [descrivi_fermata_da_scegliere(codice) for codice in trovate]


@app.get("/api/percorso")
def percorso(origine: str, destinazione: str, meno_cambi: bool = False, accessibile: bool = False):
    controlla_fermata(origine)
    controlla_fermata(destinazione)
    # Le segnalazioni valide si rileggono a ogni richiesta, così il percorso segue le ultime decisioni.
    segnalazioni_valide = db.elenca_segnalazioni(percorso_database, ["valida"])
    fermate_segnalate, linee_escluse = modulo_rete.esclusioni_dalle_segnalazioni(segnalazioni_valide)
    trovato = modulo_rete.trova_percorso(rete, origine, destinazione, meno_cambi=meno_cambi, accessibile=accessibile,
                                         fermate_senza_ascensore=fermate_senza_ascensore,
                                         fermate_segnalate=fermate_segnalate, linee_escluse=linee_escluse)
    segnalazioni_applicate = [descrivi_segnalazione(segnalazione) for segnalazione in segnalazioni_valide
                              if modulo_rete.effetto_della_segnalazione(segnalazione["caso"], segnalazione["route_id"],
                                                                        segnalazione["stop_id"]) is not None]
    if trovato is None:
        return {"trovato": False, "segnalazioni_applicate": segnalazioni_applicate}
    # Il percorso è scelto con le attese medie; gli orari veri si calcolano percorrendolo.
    orari_veri = modulo_rete.calcola_orari_del_percorso(rete, ritardi_misurati, trovato, config.ISTANTE_SIMULATO,
                                                        accessibile=accessibile)
    tratti = []
    for numero, tratto in enumerate(trovato["tratti"]):
        descritto = {
            "tipo": tratto["tipo"],
            "fermate": [descrivi_fermata(codice) for codice in tratto["fermate"]],
            "minuti": round(float(tratto["tempo"]) / 60, 1),
        }
        corsa_vera = None
        if orari_veri is not None:
            orario = orari_veri["tratti"][numero]
            descritto["parte_alle"] = modulo_rete.secondi_in_orario(orario["partenza"])
            descritto["arriva_alle"] = modulo_rete.secondi_in_orario(orario["arrivo"])
            descritto["tempo_reale"] = orario["tempo_reale"]
            corsa_vera = orario["corsa"]
        if tratto["tipo"] == "mezzo":
            descritto["linea"] = nomi_linee[tratto["route_id"]]
            descritto["attesa_minuti"] = round(float(tratto["attesa"]) / 60, 1)
            # None vuol dire: la pagina disegna linee dritte tra le fermate.
            descritto["tracciato"] = modulo_rete.tracciato_del_tratto(rete, tratto, corsa_vera)
        tratti.append(descritto)
    avvisi_del_percorso = []
    for tratto in trovato["tratti"]:
        if tratto["tipo"] != "mezzo":
            continue
        for titolo in avvisi_per_linea.get(tratto["route_id"], []):
            if titolo not in avvisi_del_percorso:
                avvisi_del_percorso.append(titolo)
    risposta = {
        "trovato": True,
        "segnalazioni_applicate": segnalazioni_applicate,
        "avvisi": avvisi_del_percorso,
        "tratti": tratti,
        "cambi": trovato["cambi"],
        "attesa_minuti": round(float(trovato["attesa"]) / 60, 1),
        "totale_minuti": round(float(trovato["tempo_totale"]) / 60, 1),
        "orari_veri": orari_veri is not None,
    }
    if orari_veri is not None:
        risposta["arrivo_alle"] = modulo_rete.secondi_in_orario(orari_veri["arrivo"])
        # Differenza tra i minuti mostrati, così "orologio + durata" torna con l'arrivo mostrato.
        adesso = modulo_rete.secondi_dalla_mezzanotte(config.ISTANTE_SIMULATO)
        risposta["durata_minuti"] = orari_veri["arrivo"] // 60 - adesso // 60
        # "00:30" da solo non dice che si arriva dopo mezzanotte.
        risposta["giorno_dopo"] = orari_veri["arrivo"] >= 24 * 3600
    return risposta


@app.get("/api/partenze")
def partenze(fermata: str):
    controlla_fermata(fermata)
    trovate = modulo_rete.prossime_partenze(rete, ritardi_misurati, fermata, config.ISTANTE_SIMULATO)
    # Le partenze restano quelle dell'orario; si segnala se linea o fermata hanno una
    # segnalazione valida (scelta del gruppo).
    casi_per_effetto = {}
    for segnalazione in db.elenca_segnalazioni(percorso_database, ["valida"]):
        effetto = modulo_rete.effetto_della_segnalazione(segnalazione["caso"], segnalazione["route_id"],
                                                        segnalazione["stop_id"])
        if effetto is not None:
            casi_per_effetto.setdefault(effetto, []).append(segnalazione["caso"])
    risposta = []
    for partenza in trovate:
        casi = []
        casi_della_linea = casi_per_effetto.get(("linea", partenza["route_id"]), [])
        casi_della_fermata = casi_per_effetto.get(("fermata", fermata), [])
        for caso in casi_della_linea + casi_della_fermata:
            if caso not in casi:
                casi.append(caso)
        risposta.append({
            "linea": partenza["linea"],
            "destinazione": partenza["destinazione"],
            "programmata": partenza["programmata"],
            "prevista": partenza["prevista"],
            "ritardo_minuti": partenza["ritardo_minuti"],
            "tempo_reale": partenza["tempo_reale"],
            "segnalazioni": casi,
        })
    return risposta


@app.get("/")
def pagina():
    # Nei link a app.js e stile.css si aggiunge l'ora dell'ultima modifica del file: dopo
    # una modifica il link cambia e il browser non può riusare una copia vecchia.
    html = (CARTELLA_FRONTEND / "index.html").read_text(encoding="utf-8")
    for nome_file in ["app.js", "stile.css"]:
        versione = int((CARTELLA_FRONTEND / nome_file).stat().st_mtime)
        html = html.replace("/static/" + nome_file + '"', "/static/" + nome_file + "?v=" + str(versione) + '"')
    return HTMLResponse(html)


app.mount("/static", StaticFiles(directory=CARTELLA_FRONTEND), name="static")
