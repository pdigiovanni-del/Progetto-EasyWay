import json
from typing import TypedDict

from langchain_ollama import ChatOllama
from langgraph.graph import END, START, StateGraph

import config
import db
import rete as modulo_rete

# Grafi LangGraph a nodi fissi. Il modello lavora solo
# nell'estrazione e nella spiegazione; validazione, salvataggio e ricalcolo sono Python.
# Scelte del gruppo: il modello compila il modulo e l'utente
# conferma; la validazione dà indizi all'operatore, che decide; la spiegazione ha un
# testo di ripiego se il modello non risponde.
MASSIMO_FERMATE_POSSIBILI = 10
PREFISSI_DELLE_VIE = ["via ", "corso ", "piazza ", "largo ", "viale ", "strada "]
# Il modello copia la linea come è scritta ("il 4", "il tram 4"): al codice serve solo "4".
PREFISSI_DELLE_LINEE = ["il ", "la ", "linea ", "tram ", "bus ", "autobus "]

ISTRUZIONI_ESTRAZIONE = (
    "Leggi la segnalazione di un passeggero dei mezzi pubblici di Torino e rispondi solo con un JSON "
    'con le chiavi "caso", "linea", "fermata". "caso" è uno tra: ' + ", ".join(modulo_rete.CASI) + ". "
    '"linea" è il numero o il nome della linea come scritto nel testo, oppure "". '
    'A Torino le linee si chiamano spesso solo con il numero: "il 55" o "il 63" sono linee, '
    "anche senza le parole tram o bus. "
    '"fermata" è il nome della fermata o della via come scritto nel testo, senza il numero della '
    'linea, oppure "". '
    "Non inventare niente che non sia nel testo."
)
ISTRUZIONI_SPIEGAZIONE = (
    "Sei l'assistente di EasyWay, un'app per i mezzi pubblici di Torino. Ricevi dei fatti su una "
    "segnalazione e su un percorso. Scrivi in italiano 2 o 3 frasi brevi che spiegano al passeggero "
    "perché il percorso è cambiato. Usa solo i fatti ricevuti: non aggiungere orari, linee, fermate o "
    "cause che non ci sono."
)


def crea_modello(formato):
    # formato "json" per l'estrazione, "" per il testo libero della spiegazione.
    return ChatOllama(model=config.MODELLO_AI, base_url=config.INDIRIZZO_OLLAMA, temperature=0, format=formato,
                      client_kwargs={"timeout": config.SECONDI_MASSIMI_MODELLO})


def prepara_contesto(rete, avvisi_per_linea, avvisi_aziendali, posizioni, ritardi_misurati, fermate_senza_ascensore):
    # Tutto quello che serve ai nodi, preparato una volta all'avvio.
    linee_con_corse = rete["linee"][rete["linee"]["route_id"].isin(set(rete["orari"]["route_id"]))]
    codici_per_nome = {}
    for linea in linee_con_corse.itertuples():
        codici_per_nome[linea.route_short_name.lower()] = linea.route_id
    # A Torino la linea M1 si chiama quasi sempre "la metro".
    if "m1" in codici_per_nome:
        codici_per_nome["metro"] = codici_per_nome["m1"]
    linea_della_corsa = rete["orari"].drop_duplicates("trip_id").set_index("trip_id")["route_id"]
    ritardi = ritardi_misurati.copy()
    ritardi["route_id"] = ritardi["trip_id"].map(linea_della_corsa)
    return {
        "rete": rete,
        "nomi_linee": rete["linee"].set_index("route_id")["route_short_name"],
        "codici_per_nome": codici_per_nome,
        "avvisi_per_linea": avvisi_per_linea,
        "avvisi_aziendali": avvisi_aziendali,
        "mezzi_per_linea": posizioni["route_id"].value_counts().to_dict(),
        "ritardo_medio_per_linea": (ritardi.groupby("route_id")["ritardo"].mean() / 60).round(1).to_dict(),
        "fermate_senza_ascensore": fermate_senza_ascensore,
        "modello_json": crea_modello("json"),
        "modello_testo": crea_modello(""),
    }


def trova_indizi(contesto, caso, route_id):
    # Indizi per l'operatore dagli avvisi GTT e dal feed real-time della fotografia: non
    # dicono se la segnalazione è vera, aiutano a decidere.
    ora_del_feed = config.ISTANTE_SIMULATO.strftime("%H:%M")
    indizi = []
    if route_id != "":
        nome = str(contesto["nomi_linee"].get(route_id, route_id))
        for titolo in contesto["avvisi_per_linea"].get(route_id, []):
            indizi.append("Avviso GTT attivo sulla linea " + nome + ": " + titolo)
        mezzi = contesto["mezzi_per_linea"].get(route_id, 0)
        if mezzi == 0:
            indizi.append("Nel feed real-time delle " + ora_del_feed + " non c'è nessun mezzo della linea " + nome
                          + " (per la metro il feed non ha dati).")
        else:
            testo = "Nel feed real-time delle " + ora_del_feed + " la linea " + nome + " ha " + str(mezzi) + " mezzi in servizio"
            ritardo = contesto["ritardo_medio_per_linea"].get(route_id)
            if ritardo is not None:
                testo = testo + ", ritardo medio " + str(ritardo) + " minuti"
            indizi.append(testo + ".")
    # Tra gli avvisi per tutta l'azienda ci sono anche annunci e deviazioni: solo gli scioperi.
    if caso == "sciopero":
        for titolo in contesto["avvisi_aziendali"]:
            if "sciopero" in titolo.lower():
                indizi.append("Avviso GTT per tutta l'azienda: " + titolo)
    return indizi


class StatoLettura(TypedDict, total=False):
    contesto: dict
    testo: str
    estratto: dict
    problemi: list
    proposta: dict
    indizi: list


def nodo_estrazione(stato):
    contesto = stato["contesto"]
    estratto = {"caso": "", "linea": "", "fermata": ""}
    try:
        risposta = contesto["modello_json"].invoke([("system", ISTRUZIONI_ESTRAZIONE), ("human", stato["testo"])])
        letto = json.loads(risposta.content)
    except json.JSONDecodeError:
        # Il modello ha risposto, ma non con un JSON.
        return {"estratto": estratto, "problemi": ["Risposta del modello non valida: compila il modulo a mano."]}
    except Exception as errore:
        # Ollama spento, tempo scaduto o JSON non valido: la demo continua col modulo a mano.
        # Il messaggio dell'errore dice la causa (es. modello non trovato, codice 404); alcuni errori
        # di tempo scaduto non hanno messaggio e allora resta il nome.
        dettaglio = str(errore).strip()
        if dettaglio == "":
            dettaglio = type(errore).__name__
        problema = "Il modello non ha risposto (" + dettaglio[:300] + "): compila il modulo a mano."
        return {"estratto": estratto, "problemi": [problema]}
    if not isinstance(letto, dict):
        return {"estratto": estratto, "problemi": ["Risposta del modello non valida: compila il modulo a mano."]}
    for chiave in estratto:
        valore = letto.get(chiave)
        if valore is not None:
            estratto[chiave] = str(valore).strip()
    problemi = []
    estratto["caso"] = estratto["caso"].lower()
    if estratto["caso"] not in modulo_rete.CASI:
        if estratto["caso"] != "":
            problemi.append("Caso non riconosciuto: " + estratto["caso"] + ". Sceglilo dal modulo.")
        estratto["caso"] = ""
    return {"estratto": estratto, "problemi": problemi}


def togli_prefisso(testo, prefissi):
    for prefisso in prefissi:
        if testo.startswith(prefisso):
            return testo[len(prefisso):].strip()
    return testo


def cerca_fermate_del_testo(fermate, testo_fermata):
    testo = togli_prefisso(testo_fermata.lower(), ["fermata "])
    # "fermata" da sola o una lettera troverebbero fermate a caso (come /api/fermate).
    if testo == "fermata" or len(testo) < 2:
        return []
    trovate = modulo_rete.cerca_fermate_per_nome(fermate, testo, MASSIMO_FERMATE_POSSIBILI)
    if len(trovate) == 0:
        # Le persone scrivono spesso la via ("corso Giulio Cesare"), i nomi GTT no.
        senza_via = togli_prefisso(testo, PREFISSI_DELLE_VIE)
        if senza_via != testo and len(senza_via) >= 2:
            trovate = modulo_rete.cerca_fermate_per_nome(fermate, senza_via, MASSIMO_FERMATE_POSSIBILI)
    return trovate


def nodo_validazione(stato):
    # Collega le parole del modello ai codici GTFS e controlla che la segnalazione sia completa.
    contesto = stato["contesto"]
    estratto = stato["estratto"]
    problemi = list(stato["problemi"])

    route_id = ""
    if estratto["linea"] != "":
        # Più parole di fila: "il tram 4" perde prima "il " e poi "tram ".
        nome = estratto["linea"].lower()
        nome_accorciato = togli_prefisso(nome, PREFISSI_DELLE_LINEE)
        while nome_accorciato != nome:
            nome = nome_accorciato
            nome_accorciato = togli_prefisso(nome, PREFISSI_DELLE_LINEE)
        route_id = contesto["codici_per_nome"].get(nome, "")
        if route_id == "":
            problemi.append("Linea " + estratto["linea"] + " non trovata tra le linee del giorno: sceglila dal modulo.")

    fermate_possibili = []
    if estratto["fermata"] != "":
        fermate_possibili = cerca_fermate_del_testo(contesto["rete"]["fermate"], estratto["fermata"])
        if len(fermate_possibili) == 0:
            problemi.append("Fermata \"" + estratto["fermata"] + "\" non riconosciuta: cercala nel modulo.")
        elif len(fermate_possibili) > 1:
            problemi.append("Più fermate per \"" + estratto["fermata"] + "\": scegli quella giusta.")

    if estratto["caso"] != "":
        stop_id = fermate_possibili[0] if len(fermate_possibili) > 0 else ""
        errore = modulo_rete.controlla_segnalazione(estratto["caso"], route_id, stop_id, stato["testo"])
        if errore is not None:
            problemi.append(errore + ": completala nel modulo.")

    proposta = {"caso": estratto["caso"], "route_id": route_id, "fermate_possibili": fermate_possibili}
    return {"proposta": proposta, "problemi": problemi, "indizi": trova_indizi(contesto, estratto["caso"], route_id)}


def crea_grafo_lettura():
    grafo = StateGraph(StatoLettura)
    grafo.add_node("estrazione", nodo_estrazione)
    grafo.add_node("validazione", nodo_validazione)
    grafo.add_edge(START, "estrazione")
    grafo.add_edge("estrazione", "validazione")
    grafo.add_edge("validazione", END)
    return grafo.compile()


class StatoInvio(TypedDict, total=False):
    contesto: dict
    percorso_database: str
    azione: str
    utente: dict
    campi: dict
    id_segnalazione: int
    nuovo_stato: str
    fine_in_minuti: int | None
    testo_effetto: str
    richiesta_percorso: dict
    stato_segnalazione: str
    percorso_prima: dict
    percorso_dopo: dict
    spiegazione: str
    spiegazione_dal_modello: bool


def nodo_salvataggio(stato):
    percorso_database = stato["percorso_database"]
    if stato["azione"] == "nuova":
        campi = stato["campi"]
        id_segnalazione = db.salva_segnalazione(percorso_database, stato["utente"], campi["caso"], campi["route_id"],
                                                campi["stop_id"], campi["testo"], campi["fine_in_minuti"])
    else:
        id_segnalazione = stato["id_segnalazione"]
        db.cambia_stato(percorso_database, id_segnalazione, stato["nuovo_stato"], stato["utente"]["id"],
                        stato.get("fine_in_minuti"))
    salvata = db.trova_segnalazione(percorso_database, id_segnalazione)
    return {"id_segnalazione": id_segnalazione, "stato_segnalazione": salvata["stato"]}


def riassumi_percorso(contesto, richiesta, segnalazioni_valide):
    fermate_segnalate, linee_escluse = modulo_rete.esclusioni_dalle_segnalazioni(segnalazioni_valide)
    trovato = modulo_rete.trova_percorso(contesto["rete"], richiesta["origine"], richiesta["destinazione"],
                                         meno_cambi=richiesta["meno_cambi"], accessibile=richiesta["accessibile"],
                                         fermate_senza_ascensore=contesto["fermate_senza_ascensore"],
                                         fermate_segnalate=fermate_segnalate, linee_escluse=linee_escluse)
    if trovato is None:
        return None
    linee = []
    for tratto in trovato["tratti"]:
        if tratto["tipo"] == "mezzo":
            linee.append(str(contesto["nomi_linee"][tratto["route_id"]]))
    return {"linee": linee, "minuti": round(float(trovato["tempo_totale"]) / 60)}


def nodo_ricalcolo(stato):
    # Il percorso mostrato nella pagina, calcolato senza e con questa segnalazione.
    # Una segnalazione da validare o respinta non cambia i percorsi: niente da ricalcolare.
    richiesta = stato.get("richiesta_percorso")
    if richiesta is None or stato["stato_segnalazione"] not in ("valida", "chiusa"):
        return {"percorso_prima": None, "percorso_dopo": None}
    percorso_database = stato["percorso_database"]
    valide_dopo = db.elenca_segnalazioni(percorso_database, ["valida"])
    valide_prima = [segnalazione for segnalazione in valide_dopo if segnalazione["id"] != stato["id_segnalazione"]]
    if stato["azione"] == "chiudi":
        valide_prima.append(db.trova_segnalazione(percorso_database, stato["id_segnalazione"]))
    return {
        "percorso_prima": riassumi_percorso(stato["contesto"], richiesta, valide_prima),
        "percorso_dopo": riassumi_percorso(stato["contesto"], richiesta, valide_dopo),
    }


def descrivi_percorso_breve(riassunto):
    if riassunto is None:
        return "nessun percorso con questi criteri"
    if len(riassunto["linee"]) == 0:
        return "solo a piedi, circa " + str(riassunto["minuti"]) + " minuti"
    return "linee " + ", ".join(riassunto["linee"]) + ", circa " + str(riassunto["minuti"]) + " minuti"


def nodo_spiegazione(stato):
    # Senza percorso sulla mappa, o con una segnalazione che non vale, non c'è niente da
    # spiegare: l'esito del salvataggio lo dice già la pagina.
    if stato.get("richiesta_percorso") is None or stato["stato_segnalazione"] not in ("valida", "chiusa"):
        return {"spiegazione": "", "spiegazione_dal_modello": False}
    prima = stato["percorso_prima"]
    dopo = stato["percorso_dopo"]
    if prima == dopo:
        return {"spiegazione": "Il percorso mostrato non cambia.", "spiegazione_dal_modello": False}

    if stato["azione"] == "chiudi":
        motivo = "Problema risolto: " + stato["testo_effetto"].replace("esclude", "non esclude più")
    else:
        motivo = "Segnalazione valida: " + stato["testo_effetto"]
    fatti = (motivo + ". Percorso prima: " + descrivi_percorso_breve(prima) + ". Percorso adesso: "
             + descrivi_percorso_breve(dopo) + ".")
    # Il ripiego dice gli stessi fatti senza il modello: la demo non si blocca.
    ripiego = fatti
    try:
        risposta = stato["contesto"]["modello_testo"].invoke([("system", ISTRUZIONI_SPIEGAZIONE), ("human", fatti)])
        testo = risposta.content.strip()
    except Exception:
        return {"spiegazione": ripiego, "spiegazione_dal_modello": False}
    if testo == "":
        return {"spiegazione": ripiego, "spiegazione_dal_modello": False}
    return {"spiegazione": testo, "spiegazione_dal_modello": True}


def crea_grafo_invio():
    grafo = StateGraph(StatoInvio)
    grafo.add_node("salvataggio", nodo_salvataggio)
    grafo.add_node("ricalcolo", nodo_ricalcolo)
    grafo.add_node("spiegazione", nodo_spiegazione)
    grafo.add_edge(START, "salvataggio")
    grafo.add_edge("salvataggio", "ricalcolo")
    grafo.add_edge("ricalcolo", "spiegazione")
    grafo.add_edge("spiegazione", END)
    return grafo.compile()


grafo_lettura = crea_grafo_lettura()
grafo_invio = crea_grafo_invio()
