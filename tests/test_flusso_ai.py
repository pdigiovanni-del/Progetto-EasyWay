import json
from types import SimpleNamespace

import pytest

import db
import flusso_ai


class ModelloFinto:
    # Sostituisce Ollama nei test: restituisce sempre la stessa risposta, o un errore.
    def __init__(self, risposta):
        self.risposta = risposta
        self.chiamate = 0

    def invoke(self, messaggi):
        self.chiamate = self.chiamate + 1
        if isinstance(self.risposta, Exception):
            raise self.risposta
        return SimpleNamespace(content=self.risposta)


@pytest.fixture(scope="module")
def contesto(rete):
    import api
    return api.contesto_ai


def leggi(contesto, risposta_del_modello, testo="testo di prova"):
    contesto_di_prova = dict(contesto, modello_json=ModelloFinto(risposta_del_modello))
    return flusso_ai.grafo_lettura.invoke({"contesto": contesto_di_prova, "testo": testo, "problemi": []})


def test_lettura_collega_linea_e_fermata(contesto):
    risposta = json.dumps({"caso": "lavori", "linea": "4", "fermata": "Vinzaglio"})
    letta = leggi(contesto, risposta)
    assert letta["proposta"]["caso"] == "lavori"
    assert letta["proposta"]["route_id"] == "4U"
    # "Vinzaglio" è il nome di più fermate: si propongono tutte e si chiede di scegliere.
    assert {"3171", "3172", "3632"} <= set(letta["proposta"]["fermate_possibili"])
    assert any("Più fermate" in problema for problema in letta["problemi"])


def test_lettura_di_una_via_e_di_una_linea_inesistente(contesto):
    risposta = json.dumps({"caso": "guasto dei mezzi", "linea": "linea 999", "fermata": "corso Vinzaglio"})
    letta = leggi(contesto, risposta)
    assert letta["proposta"]["route_id"] == ""
    assert any("Linea linea 999 non trovata" in problema for problema in letta["problemi"])
    # Senza "corso" il nome si trova tra le fermate GTT.
    assert "3171" in letta["proposta"]["fermate_possibili"]
    # Il guasto senza linea non si può salvare: lo si dice.
    assert any("serve la linea" in problema for problema in letta["problemi"])


def test_lettura_della_linea_con_le_parole_davanti(contesto):
    # Il modello copia la linea come è scritta nel testo.
    for scritta in ["il 4", "il tram 4", "Linea 4", "4"]:
        letta = leggi(contesto, json.dumps({"caso": "guasto dei mezzi", "linea": scritta, "fermata": ""}))
        assert letta["proposta"]["route_id"] == "4U"


def test_lettura_caso_maiuscolo_metro_e_sciopero(contesto):
    letta = leggi(contesto, json.dumps({"caso": "Guasto dei mezzi", "linea": "la metro", "fermata": ""}))
    assert letta["proposta"]["caso"] == "guasto dei mezzi"
    assert letta["proposta"]["route_id"] == "METROU"
    # Per lo sciopero solo gli avvisi aziendali che parlano di sciopero. Titoli inventati per
    # la prova: nel feed del 3/12/2026 nessun titolo aziendale contiene la parola.
    titoli_di_prova = ["Sciopero nazionale di 24 ore", "Torna il festival dei tram storici"]
    contesto_di_prova = dict(contesto, avvisi_aziendali=titoli_di_prova)
    indizi = flusso_ai.trova_indizi(contesto_di_prova, "sciopero", "")
    assert indizi == ["Avviso GTT per tutta l'azienda: Sciopero nazionale di 24 ore"]


def test_lettura_con_caso_inventato_dal_modello(contesto):
    letta = leggi(contesto, json.dumps({"caso": "frana", "linea": "", "fermata": ""}))
    assert letta["proposta"]["caso"] == ""
    assert any("Caso non riconosciuto" in problema for problema in letta["problemi"])


def test_lettura_senza_modello(contesto):
    letta = leggi(contesto, ConnectionError("Ollama spento"))
    assert letta["proposta"] == {"caso": "", "route_id": "", "fermate_possibili": []}
    assert "compila il modulo a mano" in letta["problemi"][0]
    assert leggi(contesto, "non è un JSON")["problemi"][0].startswith("Risposta del modello non valida")


def test_lettura_mostra_la_causa_dell_errore(contesto):
    # Come l'errore di Ollama quando il modello non è installato con quel nome.
    letta = leggi(contesto, RuntimeError("model 'x' not found (status code: 404)"))
    assert "model 'x' not found (status code: 404)" in letta["problemi"][0]
    # Un errore senza messaggio mostra almeno il nome.
    assert "(TimeoutError)" in leggi(contesto, TimeoutError())["problemi"][0]


def test_indizi_dagli_avvisi_e_dal_real_time(contesto):
    indizi = flusso_ai.trova_indizi(contesto, "guasto dei mezzi", "68U")
    assert "Avviso GTT attivo sulla linea 68: Linea 68 deviata in entrambe le direzioni." in indizi
    assert any("mezzi in servizio" in indizio for indizio in indizi)
    # La metro non ha dati real-time nella fotografia del 3/12/2026.
    assert any("nessun mezzo" in indizio for indizio in flusso_ai.trova_indizi(contesto, "guasto dei mezzi", "METROU"))
    assert flusso_ai.trova_indizi(contesto, "altro", "") == []


def invia(contesto, percorso_database, modello_testo, utente, richiesta, route_id, nome_linea):
    contesto_di_prova = dict(contesto, modello_testo=modello_testo)
    return flusso_ai.grafo_invio.invoke({
        "contesto": contesto_di_prova,
        "percorso_database": str(percorso_database),
        "azione": "nuova",
        "utente": utente,
        "campi": {"caso": "guasto dei mezzi", "route_id": route_id, "stop_id": "", "testo": "", "fine_in_minuti": 1070},
        "testo_effetto": "esclude la linea " + nome_linea,
        "richiesta_percorso": richiesta,
    })


def test_invio_con_spiegazione_e_ripiego(contesto, tmp_path):
    percorso_database = tmp_path / "prova.db"
    db.crea_database(percorso_database)
    cittadino, _, operatore = db.elenca_utenti(percorso_database)
    richiesta = {"origine": "3171", "destinazione": "3634", "meno_cambi": False, "accessibile": False}
    # La prima linea del percorso più veloce è quella che si segnala guasta.
    nome_linea = flusso_ai.riassumi_percorso(contesto, richiesta, [])["linee"][0]
    route_id = contesto["codici_per_nome"][nome_linea.lower()]

    da_validare = invia(contesto, percorso_database, ModelloFinto("non usato"), cittadino, richiesta, route_id,
                        nome_linea)
    assert da_validare["stato_segnalazione"] == "da_validare"
    # Da validare non cambia i percorsi: niente da spiegare e niente ricalcolo.
    assert da_validare["spiegazione"] == ""
    assert da_validare["percorso_dopo"] is None

    con_modello = invia(contesto, percorso_database, ModelloFinto("La linea è guasta: si usa un'altra linea."),
                        operatore, richiesta, route_id, nome_linea)
    assert con_modello["percorso_prima"] != con_modello["percorso_dopo"]
    assert nome_linea not in con_modello["percorso_dopo"]["linee"]
    assert con_modello["spiegazione"] == "La linea è guasta: si usa un'altra linea."
    assert con_modello["spiegazione_dal_modello"]

    db.cambia_stato(percorso_database, con_modello["id_segnalazione"], "chiusa", operatore["id"])
    senza_modello = invia(contesto, percorso_database, ModelloFinto(TimeoutError("lento")), operatore, richiesta,
                          route_id, nome_linea)
    assert not senza_modello["spiegazione_dal_modello"]
    inizio_atteso = "Segnalazione valida: esclude la linea " + nome_linea + ". Percorso prima: linee " + nome_linea
    assert senza_modello["spiegazione"].startswith(inizio_atteso)


def test_fermata_generica_non_propone_fermate(contesto):
    for scritta in ["fermata", "Fermata", "a", "corso a"]:
        letta = leggi(contesto, json.dumps({"caso": "altro", "linea": "", "fermata": scritta}))
        assert letta["proposta"]["fermate_possibili"] == []


# Test con il modello vero: segnalazioni inventate per la prova,
# non segnalazioni reali. Per ognuna: caso atteso, linea attesa, fermata attesa.
# Fermata: un codice che deve stare tra le possibili; "" se nel testo non c'è una fermata
# (allora non se ne deve proporre nessuna); None se non si controlla.
SEGNALAZIONI_DI_PROVA = [
    ("Il tram 4 è fermo da mezz'ora, credo sia guasto", "guasto dei mezzi", "4U", ""),
    ("Lavori davanti alla fermata Vinzaglio, non si riesce a salire", "lavori", "", "3171"),
    ("Oggi sciopero, il 68 non passa", "sciopero", "68U", ""),
    ("Incidente tra un'auto e il 10 vicino a Porta Susa", "incidente", "10U", None),
    ("Il bus 13 ha la porta rotta e non parte", "guasto dei mezzi", "13U", ""),
    ("Cantiere alla fermata Vinzaglio, marciapiede chiuso", "lavori", "", "3171"),
    ("C'è un incidente alla fermata Porta Nuova", "incidente", "", "1676"),
    ("Sciopero dei mezzi, la linea 15 è ferma", "sciopero", "15U", ""),
    ("Il 2 si è rotto e siamo scesi tutti", "guasto dei mezzi", "2U", ""),
    ("Alla fermata c'è molta gente e fa freddo", "altro", "", ""),
]
# Frasi nuove scritte dopo aver sistemato le istruzioni, e mai usate per
# ritoccarle: misurano se il modello generalizza. Anche queste inventate per la prova.
SEGNALAZIONI_NUOVE = [
    ("Sciopero oggi: il 42 non si è visto", "sciopero", "42U", ""),
    ("Guasto al tram 15 in piazza Castello, tutti a piedi", "guasto dei mezzi", "15U", None),
    ("Lavori alla fermata Carducci, recinzione davanti alla pensilina", "lavori", "", "1771"),
    ("Incidente sul 18 all'altezza di Porta Palazzo", "incidente", "18U", None),
    ("La metro è ferma per un guasto", "guasto dei mezzi", "METROU", ""),
    ("Cantiere alla fermata Porta Susa, non si può salire", "lavori", "", "346"),
    ("Il 3 oggi non circola per lo sciopero", "sciopero", "3U", ""),
    ("C'è stato un incidente alla fermata Bengasi", "incidente", "", "1652"),
    ("Il bus 18 si è fermato con il motore in fumo", "guasto dei mezzi", "18U", ""),
    ("Alla pensilina manca l'orario esposto", "altro", "", ""),
]


def controlla_estrazione(contesto, testo, caso, route_id, fermata):
    contesto_vero = dict(contesto, modello_json=flusso_ai.crea_modello("json"))
    letta = flusso_ai.grafo_lettura.invoke({"contesto": contesto_vero, "testo": testo, "problemi": []})
    # Il modello ha risposto con un JSON valido: nessun problema di risposta.
    assert not any("Il modello non ha risposto" in problema for problema in letta["problemi"])
    assert letta["proposta"]["caso"] == caso
    assert letta["proposta"]["route_id"] == route_id
    if fermata == "":
        assert letta["proposta"]["fermate_possibili"] == []
    elif fermata is not None:
        assert fermata in letta["proposta"]["fermate_possibili"]


@pytest.mark.modello
@pytest.mark.parametrize("testo, caso, route_id, fermata", SEGNALAZIONI_DI_PROVA)
def test_estrazione_con_il_modello_vero(contesto, testo, caso, route_id, fermata):
    controlla_estrazione(contesto, testo, caso, route_id, fermata)


@pytest.mark.modello
@pytest.mark.parametrize("testo, caso, route_id, fermata", SEGNALAZIONI_NUOVE)
def test_estrazione_su_frasi_nuove(contesto, testo, caso, route_id, fermata):
    controlla_estrazione(contesto, testo, caso, route_id, fermata)
