import sqlite3
from pathlib import Path

import config

PERCORSO_DATABASE = Path(__file__).parent / "easyway.db"
# Utenti inventati per la demo, dichiarati come tali: niente dati personali reali.
UTENTI_DI_PROVA = [
    ("Cittadino di prova 1", "cittadino"),
    ("Cittadino di prova 2", "cittadino"),
    ("Operatore di prova", "operatore"),
]
# La segnalazione dell'operatore vale subito; quella del cittadino aspetta un operatore.
STATO_INIZIALE = {"operatore": "valida", "cittadino": "da_validare"}


def apri(percorso_database):
    connessione = sqlite3.connect(percorso_database)
    # Le righe si leggono per nome di colonna, come un dizionario.
    connessione.row_factory = sqlite3.Row
    return connessione


def crea_database(percorso_database):
    connessione = apri(percorso_database)
    try:
        connessione.execute("""
            CREATE TABLE IF NOT EXISTS utenti (
                id INTEGER PRIMARY KEY,
                nome TEXT NOT NULL,
                ruolo TEXT NOT NULL
            )""")
        connessione.execute("""
            CREATE TABLE IF NOT EXISTS segnalazioni (
                id INTEGER PRIMARY KEY,
                id_utente INTEGER NOT NULL REFERENCES utenti(id),
                caso TEXT NOT NULL,
                route_id TEXT NOT NULL,
                stop_id TEXT NOT NULL,
                testo TEXT NOT NULL,
                creata_alle TEXT NOT NULL,
                stato TEXT NOT NULL,
                gestita_da INTEGER REFERENCES utenti(id),
                fine_in_minuti INTEGER
            )""")
        colonne = [riga["name"] for riga in connessione.execute("PRAGMA table_info(segnalazioni)").fetchall()]
        if "fine_in_minuti" not in colonne:
            # Database creati con una versione precedente: si aggiunge la colonna senza perdere le segnalazioni.
            connessione.execute("ALTER TABLE segnalazioni ADD COLUMN fine_in_minuti INTEGER")
        numero_utenti = connessione.execute("SELECT COUNT(*) FROM utenti").fetchone()[0]
        if numero_utenti == 0:
            connessione.executemany("INSERT INTO utenti (nome, ruolo) VALUES (?, ?)", UTENTI_DI_PROVA)
        connessione.commit()
    finally:
        connessione.close()


def elenca_utenti(percorso_database):
    connessione = apri(percorso_database)
    try:
        righe = connessione.execute("SELECT id, nome, ruolo FROM utenti ORDER BY id").fetchall()
    finally:
        connessione.close()
    return [dict(riga) for riga in righe]


def trova_utente(percorso_database, id_utente):
    # Restituisce il dizionario dell'utente, oppure None se non esiste.
    connessione = apri(percorso_database)
    try:
        riga = connessione.execute("SELECT id, nome, ruolo FROM utenti WHERE id = ?", (id_utente,)).fetchone()
    finally:
        connessione.close()
    if riga is None:
        return None
    return dict(riga)


def salva_segnalazione(percorso_database, utente, caso, route_id, stop_id, testo, fine_in_minuti):
    stato = STATO_INIZIALE[utente["ruolo"]]
    gestita_da = utente["id"] if stato == "valida" else None
    # L'app vive all'orologio simulato: anche le segnalazioni hanno quell'ora.
    creata_alle = config.ISTANTE_SIMULATO.strftime("%d/%m/%Y %H:%M")
    connessione = apri(percorso_database)
    try:
        cursore = connessione.execute(
            "INSERT INTO segnalazioni (id_utente, caso, route_id, stop_id, testo, creata_alle, stato, gestita_da,"
            " fine_in_minuti) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (utente["id"], caso, route_id, stop_id, testo, creata_alle, stato, gestita_da, fine_in_minuti),
        )
        connessione.commit()
        nuovo_id = cursore.lastrowid
    finally:
        connessione.close()
    return nuovo_id


def elenca_segnalazioni(percorso_database, stati):
    segnaposti = ", ".join("?" for _ in stati)
    connessione = apri(percorso_database)
    try:
        righe = connessione.execute(
            "SELECT segnalazioni.*, utenti.nome AS nome_utente, utenti.ruolo AS ruolo_utente"
            " FROM segnalazioni JOIN utenti ON utenti.id = segnalazioni.id_utente"
            f" WHERE stato IN ({segnaposti}) ORDER BY segnalazioni.id",
            list(stati),
        ).fetchall()
    finally:
        connessione.close()
    return [dict(riga) for riga in righe]


def trova_segnalazione(percorso_database, id_segnalazione):
    connessione = apri(percorso_database)
    try:
        riga = connessione.execute("SELECT * FROM segnalazioni WHERE id = ?", (id_segnalazione,)).fetchone()
    finally:
        connessione.close()
    if riga is None:
        return None
    return dict(riga)


def cambia_stato(percorso_database, id_segnalazione, nuovo_stato, id_operatore, fine_in_minuti=None):
    # fine_in_minuti None vuol dire: la fine resta quella che c'era.
    connessione = apri(percorso_database)
    try:
        connessione.execute("UPDATE segnalazioni SET stato = ?, gestita_da = ? WHERE id = ?",
                            (nuovo_stato, id_operatore, id_segnalazione))
        if fine_in_minuti is not None:
            connessione.execute("UPDATE segnalazioni SET fine_in_minuti = ? WHERE id = ?",
                                (fine_in_minuti, id_segnalazione))
        connessione.commit()
    finally:
        connessione.close()
