from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def cliente(rete, tmp_path_factory):
    # La fixture rete (conftest.py) importa api, che carica tutto all'avvio.
    # Database temporaneo: le segnalazioni fatte a mano nella pagina non cambiano i test.
    import api
    import db
    api.percorso_database = tmp_path_factory.mktemp("database") / "prova.db"
    db.crea_database(api.percorso_database)
    # Senza Ollama: il modello "non risponde" e si vede il comportamento di ripiego.
    api.contesto_ai["modello_json"] = ModelloSpento()
    api.contesto_ai["modello_testo"] = ModelloSpento()
    return TestClient(api.app)


class ModelloSpento:
    def invoke(self, messaggi):
        raise ConnectionError("Ollama non usato nei test dell'API")


class ModelloCheTrovaVinzaglio:
    # Risposta fissa, come la darebbe il modello per un testo sui lavori a Vinzaglio.
    def invoke(self, messaggi):
        return SimpleNamespace(content='{"caso": "lavori", "linea": "", "fermata": "Vinzaglio"}')


def test_pagina_principale(cliente):
    risposta = cliente.get("/")
    assert risposta.status_code == 200
    assert "EasyWay" in risposta.text
    assert cliente.get("/static/app.js").status_code == 200
    # I link ai file hanno la versione: dopo una modifica il browser li scarica di nuovo.
    assert '/static/app.js?v=' in risposta.text and '/static/stile.css?v=' in risposta.text
    assert '/static/app.js"' not in risposta.text and '/static/stile.css"' not in risposta.text
    assert cliente.get("/static/app.js?v=1").status_code == 200
    # La pagina e i suoi file si ricontrollano a ogni apertura: niente app.js vecchio dopo una modifica.
    assert risposta.headers["Cache-Control"] == "no-cache"
    assert cliente.get("/static/app.js").headers["Cache-Control"] == "no-cache"
    assert "Cache-Control" not in cliente.get("/api/stato").headers


def test_stato_con_orologio_e_ascensore(cliente):
    stato = cliente.get("/api/stato").json()
    assert stato["istante_simulato"] == "03/12/2026 10:16"
    assert stato["fermate_senza_ascensore"] == ["METRO ITALIA61"]


def test_ricerca_fermate(cliente):
    fermate = cliente.get("/api/fermate", params={"testo": "vinzaglio"}).json()
    codici = [fermata["stop_id"] for fermata in fermate]
    assert set(codici) == {"3171", "3172", "3632"}
    assert cliente.get("/api/fermate", params={"testo": "v"}).json() == []


def test_percorso_accessibile_evita_italia_61(cliente):
    # Da VALENZA (3402) il più veloce sale in metro a Italia 61, che ha l'ascensore fuori servizio.
    parametri = {"origine": "3402", "destinazione": "3634", "accessibile": True}
    percorso = cliente.get("/api/percorso", params=parametri).json()
    assert percorso["trovato"]
    fermate_usate = [fermata["stop_id"] for tratto in percorso["tratti"] for fermata in tratto["fermate"]]
    assert fermate_usate[0] == "3402"
    assert fermate_usate[-1] == "3634"
    # Italia 61 non deve essere né salita né discesa.
    for tratto in percorso["tratti"]:
        assert tratto["fermate"][0]["stop_id"] != "8354"
        assert tratto["fermate"][-1]["stop_id"] != "8354"


def test_percorso_non_trovato(cliente):
    parametri = {"origine": "8354", "destinazione": "3640", "accessibile": True}
    assert cliente.get("/api/percorso", params=parametri).json()["trovato"] is False


def test_fermata_inesistente(cliente):
    risposta = cliente.get("/api/percorso", params={"origine": "zzz", "destinazione": "3634"})
    assert risposta.status_code == 404


def test_partenze(cliente):
    partenze = cliente.get("/api/partenze", params={"fermata": "3171"}).json()
    assert len(partenze) == 5
    assert partenze[0]["linea"] == "68"
    assert partenze[0]["prevista"] == "10:19"


def test_percorso_con_orari_veri(cliente):
    percorso = cliente.get("/api/percorso", params={"origine": "3171", "destinazione": "3634"}).json()
    assert percorso["orari_veri"]
    # L'orologio simulato segna le 10:16: arrivo mostrato e durata devono tornare tra loro.
    # Questo percorso finisce in mattinata, quindi l'orario mostrato è dello stesso giorno.
    assert not percorso["giorno_dopo"]
    ore, minuti = percorso["arrivo_alle"].split(":")
    assert int(ore) * 60 + int(minuti) - (10 * 60 + 16) == percorso["durata_minuti"]
    assert percorso["durata_minuti"] > 0
    for tratto in percorso["tratti"]:
        assert "parte_alle" in tratto and "arriva_alle" in tratto


def test_percorso_con_tracciato(cliente):
    percorso = cliente.get("/api/percorso", params={"origine": "3171", "destinazione": "3634"}).json()
    tratti_in_mezzo = [tratto for tratto in percorso["tratti"] if tratto["tipo"] == "mezzo"]
    assert len(tratti_in_mezzo) > 0
    for tratto in tratti_in_mezzo:
        # Ogni punto è [lat, lon] dentro Torino e dintorni.
        assert len(tratto["tracciato"]) >= 2
        for lat, lon in tratto["tracciato"]:
            assert 44.9 < lat < 45.2 and 7.5 < lon < 7.9
    for tratto in percorso["tratti"]:
        if tratto["tipo"] == "a_piedi":
            assert "tracciato" not in tratto


def linee_del_percorso(percorso):
    return [tratto["linea"] for tratto in percorso["tratti"] if tratto["tipo"] == "mezzo"]


def test_segnalazione_cambia_il_percorso(cliente):
    # Una segnalazione fa cambiare il percorso.
    utenti = cliente.get("/api/utenti").json()
    cittadino = [utente for utente in utenti if utente["ruolo"] == "cittadino"][0]
    operatore = [utente for utente in utenti if utente["ruolo"] == "operatore"][0]
    linee = {linea["nome"]: linea["route_id"] for linea in cliente.get("/api/linee").json()}
    parametri = {"origine": "3171", "destinazione": "3634"}
    prima = cliente.get("/api/percorso", params=parametri).json()
    linea_usata = linee_del_percorso(prima)[0]

    nuova = {"id_utente": cittadino["id"], "caso": "guasto dei mezzi", "route_id": linee[linea_usata],
             "testo": "Mezzo fermo"}
    salvata = cliente.post("/api/segnalazioni", json=nuova).json()
    assert salvata["stato"] == "da_validare"
    # Finché un operatore non la valida, il percorso non cambia.
    assert linee_del_percorso(cliente.get("/api/percorso", params=parametri).json()) == linee_del_percorso(prima)
    # Un cittadino non può validare.
    risposta = cliente.post(f"/api/segnalazioni/{salvata['id']}/valida", json={"id_utente": cittadino["id"]})
    assert risposta.status_code == 403

    risposta = cliente.post(f"/api/segnalazioni/{salvata['id']}/valida", json={"id_utente": operatore["id"]})
    assert risposta.json()["stato"] == "valida"
    dopo = cliente.get("/api/percorso", params=parametri).json()
    assert dopo["trovato"]
    assert linea_usata not in linee_del_percorso(dopo)
    assert dopo["segnalazioni_applicate"][0]["effetto"] == "esclude la linea " + linea_usata
    # Validare due volte non si può.
    risposta = cliente.post(f"/api/segnalazioni/{salvata['id']}/valida", json={"id_utente": operatore["id"]})
    assert risposta.status_code == 409

    # Problema risolto: la linea torna utilizzabile.
    cliente.post(f"/api/segnalazioni/{salvata['id']}/chiudi", json={"id_utente": operatore["id"]})
    risolto = cliente.get("/api/percorso", params=parametri).json()
    assert linee_del_percorso(risolto) == linee_del_percorso(prima)
    assert risolto["segnalazioni_applicate"] == []


def test_segnalazione_incompleta_rifiutata(cliente):
    operatore = [utente for utente in cliente.get("/api/utenti").json() if utente["ruolo"] == "operatore"][0]
    senza_linea = {"id_utente": operatore["id"], "caso": "sciopero"}
    assert cliente.post("/api/segnalazioni", json=senza_linea).status_code == 400
    fermata_inesistente = {"id_utente": operatore["id"], "caso": "lavori", "stop_id": "zzz"}
    assert cliente.post("/api/segnalazioni", json=fermata_inesistente).status_code == 404
    assert cliente.post("/api/segnalazioni", json={"id_utente": 999, "caso": "altro"}).status_code == 404


def test_avvisi_sulle_linee_del_percorso(cliente):
    import api
    # Avviso vero sulla linea 68 nella fotografia del 3/12/2026.
    assert "Linea 68 deviata in entrambe le direzioni." in api.avvisi_per_linea["68U"]
    percorso = cliente.get("/api/percorso", params={"origine": "3171", "destinazione": "3634"}).json()
    attesi = []
    for tratto in percorso["tratti"]:
        if tratto["tipo"] == "mezzo":
            codice = [linea["route_id"] for linea in cliente.get("/api/linee").json() if linea["nome"] == tratto["linea"]][0]
            for titolo in api.avvisi_per_linea.get(codice, []):
                if titolo not in attesi:
                    attesi.append(titolo)
    assert percorso["avvisi"] == attesi
    assert "guasto dei mezzi" in cliente.get("/api/stato").json()["casi"]


def test_partenze_con_segnalazione_e_linee_ordinate(cliente):
    operatore = [utente for utente in cliente.get("/api/utenti").json() if utente["ruolo"] == "operatore"][0]
    linee = cliente.get("/api/linee").json()
    nomi = [linea["nome"] for linea in linee]
    assert nomi.index("4") < nomi.index("10") < nomi.index("10N")
    codici = {linea["nome"]: linea["route_id"] for linea in linee}
    nuova = {"id_utente": operatore["id"], "caso": "sciopero", "route_id": codici["68"]}
    salvata = cliente.post("/api/segnalazioni", json=nuova).json()
    partenze = cliente.get("/api/partenze", params={"fermata": "3171"}).json()
    for partenza in partenze:
        attese = ["sciopero"] if partenza["linea"] == "68" else []
        assert partenza["segnalazioni"] == attese
    cliente.post(f"/api/segnalazioni/{salvata['id']}/chiudi", json={"id_utente": operatore["id"]})
    assert all(partenza["segnalazioni"] == [] for partenza in cliente.get("/api/partenze", params={"fermata": "3171"}).json())


def test_lettura_senza_modello_e_testo_vuoto(cliente):
    letta = cliente.post("/api/segnalazioni/leggi", json={"testo": "Il 4 è guasto"}).json()
    assert letta["caso"] == "" and letta["route_id"] == "" and letta["fermate_possibili"] == []
    assert "compila il modulo a mano" in letta["problemi"][0]
    assert cliente.post("/api/segnalazioni/leggi", json={"testo": "   "}).status_code == 400


def test_invio_con_percorso_mostrato_spiega_il_cambio(cliente):
    operatore = [utente for utente in cliente.get("/api/utenti").json() if utente["ruolo"] == "operatore"][0]
    codici = {linea["nome"]: linea["route_id"] for linea in cliente.get("/api/linee").json()}
    mostrato = {"origine": "3171", "destinazione": "3634"}
    linea_usata = linee_del_percorso(cliente.get("/api/percorso", params=mostrato).json())[0]
    nuova = {"id_utente": operatore["id"], "caso": "guasto dei mezzi", "route_id": codici[linea_usata],
             "percorso": mostrato}
    salvata = cliente.post("/api/segnalazioni", json=nuova).json()
    # Con il modello spento la spiegazione è il testo di ripiego, con gli stessi fatti.
    assert not salvata["spiegazione_dal_modello"]
    assert salvata["spiegazione"].startswith("Segnalazione valida: esclude la linea " + linea_usata)
    elenco = cliente.get("/api/segnalazioni").json()
    assert any(len(segnalazione["indizi"]) > 0 for segnalazione in elenco if segnalazione["id"] == salvata["id"])
    chiusa = cliente.post(f"/api/segnalazioni/{salvata['id']}/chiudi",
                          json={"id_utente": operatore["id"], "percorso": mostrato}).json()
    assert chiusa["spiegazione"].startswith("Problema risolto: non esclude più la linea " + linea_usata)


def test_suggerimenti_con_le_linee_e_ascensore(cliente):
    import api
    fermate = cliente.get("/api/fermate", params={"testo": "vinzaglio"}).json()
    linee = {fermata["stop_id"]: fermata["linee"] for fermata in fermate}
    # Al bus 3171 passa il 68 (test_partenze); alla metro di Vinzaglio la M1.
    assert "68" in linee["3171"]
    assert linee["3632"] == ["M1"]
    for elenco in linee.values():
        assert elenco == sorted(elenco, key=api.chiave_di_ordine_della_linea)
    stato = cliente.get("/api/stato").json()
    assert stato["codici_senza_ascensore"] == ["8354"]


def test_lettura_propone_fermate_con_le_linee(cliente):
    import api
    spento = api.contesto_ai["modello_json"]
    api.contesto_ai["modello_json"] = ModelloCheTrovaVinzaglio()
    try:
        letta = cliente.post("/api/segnalazioni/leggi", json={"testo": "Lavori a Vinzaglio"}).json()
    finally:
        api.contesto_ai["modello_json"] = spento
    proposte = {fermata["stop_id"]: fermata["linee"] for fermata in letta["fermate_possibili"]}
    assert "68" in proposte["3171"]
    assert proposte["3632"] == ["M1"]


def test_altro_richiede_la_descrizione(cliente):
    cittadino = [utente for utente in cliente.get("/api/utenti").json() if utente["ruolo"] == "cittadino"][0]
    vuota = {"id_utente": cittadino["id"], "caso": "altro", "testo": "  "}
    risposta = cliente.post("/api/segnalazioni", json=vuota)
    assert risposta.status_code == 400
    assert risposta.json()["detail"] == "Per il caso altro serve la descrizione"
    descritta = {"id_utente": cittadino["id"], "caso": "altro", "testo": "Manca l'orario alla pensilina",
                 "fine_alle": "17:30"}
    salvata = cliente.post("/api/segnalazioni", json=descritta).json()
    assert salvata["stato"] == "da_validare"


def test_durata_delle_segnalazioni(cliente):
    utenti = cliente.get("/api/utenti").json()
    cittadino = [utente for utente in utenti if utente["ruolo"] == "cittadino"][0]
    operatore = [utente for utente in utenti if utente["ruolo"] == "operatore"][0]
    durate = cliente.get("/api/stato").json()["durate_previste"]
    assert durate["incidente"] == "fino alle 11:16"
    assert durate["lavori"] == "fino a fine giornata"
    assert durate["altro"] == ""

    # "altro" senza orario, o con un orario prima delle 10:16: rifiutato.
    altro = {"id_utente": cittadino["id"], "caso": "altro", "testo": "Pensilina rotta"}
    assert cliente.post("/api/segnalazioni", json=altro).json()["detail"] == "Per il caso altro serve l'orario di fine"
    assert cliente.post("/api/segnalazioni", json=dict(altro, fine_alle="09:00")).status_code == 400
    # Il cittadino non cambia la durata prevista degli altri casi.
    incidente = {"id_utente": cittadino["id"], "caso": "incidente", "stop_id": "3171"}
    assert cliente.post("/api/segnalazioni", json=dict(incidente, fine_alle="20:00")).status_code == 403

    salvata = cliente.post("/api/segnalazioni", json=incidente).json()
    def attiva(id_segnalazione):
        for segnalazione in cliente.get("/api/segnalazioni").json():
            if segnalazione["id"] == id_segnalazione:
                return segnalazione["attiva"]
    assert attiva(salvata["id"]) == "fino alle 11:16"
    # Validando, l'operatore corregge la fine; un orario non valido è rifiutato.
    decisione = {"id_utente": operatore["id"], "fine_alle": "25:00"}
    assert cliente.post(f"/api/segnalazioni/{salvata['id']}/valida", json=decisione).status_code == 400
    decisione["fine_alle"] = "18:00"
    assert cliente.post(f"/api/segnalazioni/{salvata['id']}/valida", json=decisione).json()["stato"] == "valida"
    assert attiva(salvata["id"]) == "fino alle 18:00"
    cliente.post(f"/api/segnalazioni/{salvata['id']}/chiudi", json={"id_utente": operatore["id"]})
