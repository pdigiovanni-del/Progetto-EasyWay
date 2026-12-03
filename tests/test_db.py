import sqlite3

import db


def test_utenti_di_prova_creati_una_volta(tmp_path):
    percorso_database = tmp_path / "prova.db"
    db.crea_database(percorso_database)
    # Creare il database una seconda volta non deve duplicare gli utenti.
    db.crea_database(percorso_database)
    utenti = db.elenca_utenti(percorso_database)
    assert [utente["ruolo"] for utente in utenti] == ["cittadino", "cittadino", "operatore"]
    assert db.trova_utente(percorso_database, 999) is None


def test_stato_iniziale_dipende_dal_ruolo(tmp_path):
    percorso_database = tmp_path / "prova.db"
    db.crea_database(percorso_database)
    cittadino, _, operatore = db.elenca_utenti(percorso_database)
    da_cittadino = db.salva_segnalazione(percorso_database, cittadino, "lavori", "", "3171", "Cantiere davanti", 1440)
    da_operatore = db.salva_segnalazione(percorso_database, operatore, "guasto dei mezzi", "4U", "", "", 1070)
    assert db.trova_segnalazione(percorso_database, da_cittadino)["stato"] == "da_validare"
    assert db.trova_segnalazione(percorso_database, da_operatore)["stato"] == "valida"
    assert db.trova_segnalazione(percorso_database, da_operatore)["gestita_da"] == operatore["id"]
    assert db.trova_segnalazione(percorso_database, da_cittadino)["creata_alle"] == "03/12/2026 10:16"


def test_cambio_di_stato_e_filtro(tmp_path):
    percorso_database = tmp_path / "prova.db"
    db.crea_database(percorso_database)
    cittadino, _, operatore = db.elenca_utenti(percorso_database)
    id_segnalazione = db.salva_segnalazione(percorso_database, cittadino, "lavori", "", "3171", "", 1440)
    assert db.elenca_segnalazioni(percorso_database, ["valida"]) == []
    # Validando, l'operatore cambia la fine: da fine giornata alle 18:00.
    db.cambia_stato(percorso_database, id_segnalazione, "valida", operatore["id"], 18 * 60)
    assert db.trova_segnalazione(percorso_database, id_segnalazione)["fine_in_minuti"] == 18 * 60
    # Senza una fine nuova resta quella di prima.
    db.cambia_stato(percorso_database, id_segnalazione, "valida", operatore["id"])
    assert db.trova_segnalazione(percorso_database, id_segnalazione)["fine_in_minuti"] == 18 * 60
    valide = db.elenca_segnalazioni(percorso_database, ["valida"])
    assert [segnalazione["id"] for segnalazione in valide] == [id_segnalazione]
    assert valide[0]["nome_utente"] == cittadino["nome"]


def test_database_creato_prima_della_durata(tmp_path):
    # Un easyway.db creato con una versione precedente non ha la colonna della fine: si aggiunge
    # all'avvio senza perdere le segnalazioni già salvate.
    percorso_database = tmp_path / "vecchio.db"
    connessione = sqlite3.connect(percorso_database)
    connessione.execute("CREATE TABLE utenti (id INTEGER PRIMARY KEY, nome TEXT NOT NULL, ruolo TEXT NOT NULL)")
    connessione.execute("""CREATE TABLE segnalazioni (id INTEGER PRIMARY KEY, id_utente INTEGER NOT NULL,
        caso TEXT NOT NULL, route_id TEXT NOT NULL, stop_id TEXT NOT NULL, testo TEXT NOT NULL,
        creata_alle TEXT NOT NULL, stato TEXT NOT NULL, gestita_da INTEGER)""")
    connessione.execute("INSERT INTO utenti (nome, ruolo) VALUES ('Operatore di prova', 'operatore')")
    connessione.execute("INSERT INTO segnalazioni (id_utente, caso, route_id, stop_id, testo, creata_alle, stato)"
                        " VALUES (1, 'sciopero', '4U', '', '', '03/12/2026 09:00', 'valida')")
    connessione.commit()
    connessione.close()
    db.crea_database(percorso_database)
    vecchia = db.trova_segnalazione(percorso_database, 1)
    assert vecchia["caso"] == "sciopero"
    assert vecchia["fine_in_minuti"] is None
