from datetime import datetime

import networkx as nx
import numpy as np
import pandas as pd

import config
import dati_gtfs


def orario_in_secondi(orario):
    # Gli orari GTFS possono superare le 24: "25:10:00" è l'1:10 della notte dopo.
    ore, minuti, secondi = orario.split(":")
    return int(ore) * 3600 + int(minuti) * 60 + int(secondi)


def prepara_orari_del_giorno(rete_urbana, data):
    corse_del_giorno = dati_gtfs.filtra_corse_del_giorno(rete_urbana["corse"], data)
    filtro_del_giorno = rete_urbana["orari"]["trip_id"].isin(corse_del_giorno["trip_id"])
    orari = rete_urbana["orari"][filtro_del_giorno]
    colonne_corse = ["trip_id", "route_id", "direction_id", "wheelchair_accessible", "trip_headsign", "shape_id"]
    orari = orari.merge(corse_del_giorno[colonne_corse], on="trip_id")
    orari["arrivo"] = orari["arrival_time"].apply(orario_in_secondi)
    orari["partenza"] = orari["departure_time"].apply(orario_in_secondi)
    orari = orari.sort_values(["trip_id", "stop_sequence"]).reset_index(drop=True)
    return orari


def calcola_tratte(orari):
    # Per ogni corsa, la riga successiva è la fermata dopo: insieme formano una tratta.
    # L'ultima fermata di ogni corsa non ha una fermata dopo e non diventa una tratta.
    fermata_dopo = orari.groupby("trip_id").shift(-1)
    tratte = pd.DataFrame({
        "route_id": orari["route_id"],
        "direction_id": orari["direction_id"],
        "da_fermata": orari["stop_id"],
        "a_fermata": fermata_dopo["stop_id"],
        "tempo": fermata_dopo["arrivo"] - orari["partenza"],
    })
    tratte = tratte.dropna(subset=["a_fermata"])
    return tratte.reset_index(drop=True)


def costruisci_grafi_per_linea(tratte):
    # Un grafo per linea e senso di marcia: un percorso dentro un solo grafo è senza cambi
    # e non può girare al capolinea per tornare indietro sulla stessa linea.
    # La stessa tratta è percorsa da molte corse: si tiene il tempo medio.
    tratte_medie = tratte.groupby(["route_id", "direction_id", "da_fermata", "a_fermata"], as_index=False)["tempo"].mean()
    grafi_per_linea = {}
    for (codice_linea, senso_di_marcia), tratte_della_linea in tratte_medie.groupby(["route_id", "direction_id"]):
        grafo = nx.DiGraph()
        for tratta in tratte_della_linea.itertuples():
            grafo.add_edge(tratta.da_fermata, tratta.a_fermata, tempo=tratta.tempo)
        grafi_per_linea[(codice_linea, senso_di_marcia)] = grafo
    return grafi_per_linea


def costruisci_rete(istante):
    # La rete è quella del giorno dell'istante; le attese contano le partenze da lì in poi.
    data = istante.date()
    rete_urbana = dati_gtfs.carica_rete_urbana()
    orari = prepara_orari_del_giorno(rete_urbana, data)
    # Le sequenze servono al grafo con i cambi e agli orari veri del percorso.
    orari = aggiungi_sequenze(orari)
    tratte = calcola_tratte(orari)
    rete = {
        "linee": rete_urbana["linee"],
        "fermate": rete_urbana["fermate"],
        "orari": orari,
        "grafi_per_linea": costruisci_grafi_per_linea(tratte),
        "grafo_con_cambi": costruisci_grafo_con_cambi(orari, rete_urbana["fermate"], secondi_dalla_mezzanotte(istante)),
        "tracciati": prepara_tracciati(orari, rete_urbana["fermate"]),
    }
    return rete


def trova_corse_utili(orari, codice_linea, senso_di_marcia, origine, destinazione):
    # Le corse del giorno che passano prima dall'origine e poi dalla destinazione.
    # Serve perché il grafo unisce le varianti della linea (deviazioni, corse limitate):
    # nel grafo un collegamento può esistere anche se nessuna corsa lo fa davvero.
    della_linea = orari[(orari["route_id"] == codice_linea) & (orari["direction_id"] == senso_di_marcia)]
    partenze = della_linea[della_linea["stop_id"] == origine][["trip_id", "stop_sequence", "partenza"]]
    arrivi = della_linea[della_linea["stop_id"] == destinazione][["trip_id", "stop_sequence", "arrivo"]]
    coppie = partenze.merge(arrivi, on="trip_id", suffixes=("_origine", "_destinazione"))
    coppie = coppie[coppie["stop_sequence_origine"] < coppie["stop_sequence_destinazione"]].copy()
    coppie["tempo"] = coppie["arrivo"] - coppie["partenza"]
    # Nelle linee circolari una corsa può passare due volte da una fermata: si tiene il tratto più breve.
    coppie = coppie.sort_values("tempo").drop_duplicates("trip_id")
    return coppie.sort_values("partenza").reset_index(drop=True)


def fermate_della_corsa(orari, corsa_utile):
    della_corsa = orari[orari["trip_id"] == corsa_utile["trip_id"]]
    dopo_origine = della_corsa["stop_sequence"] >= corsa_utile["stop_sequence_origine"]
    prima_della_destinazione = della_corsa["stop_sequence"] <= corsa_utile["stop_sequence_destinazione"]
    return list(della_corsa[dopo_origine & prima_della_destinazione]["stop_id"])


def trova_percorsi_diretti(rete, origine, destinazione):
    # Restituisce tutte le linee che vanno da origine a destinazione senza cambi,
    # dalla più veloce alla più lenta. Lista vuota se non ce n'è nessuna.
    percorsi = []
    if origine == destinazione:
        return percorsi
    for (codice_linea, senso_di_marcia), grafo in rete["grafi_per_linea"].items():
        # Il grafo scarta subito le linee che non possono collegare le due fermate.
        if origine not in grafo or destinazione not in grafo:
            continue
        if not nx.has_path(grafo, origine, destinazione):
            continue
        corse_utili = trova_corse_utili(rete["orari"], codice_linea, senso_di_marcia, origine, destinazione)
        # Con meno di due corse utili non c'è un intervallo da cui stimare l'attesa.
        if len(corse_utili) < 2:
            continue
        # Attesa media = metà dell'intervallo medio tra due corse utili.
        # Semplificazione: media su tutta la giornata.
        intervallo_medio = (corse_utili["partenza"].max() - corse_utili["partenza"].min()) / (len(corse_utili) - 1)
        attesa = intervallo_medio / 2
        tempo_viaggio = corse_utili["tempo"].mean()
        # Le fermate da mostrare sono quelle della corsa dal tempo mediano, la più tipica:
        # la prima corsa del giorno può essere una variante con un giro più lungo.
        ordinate_per_tempo = corse_utili.sort_values("tempo").reset_index(drop=True)
        corsa_tipica = ordinate_per_tempo.iloc[len(ordinate_per_tempo) // 2]
        percorsi.append({
            "route_id": codice_linea,
            "direction_id": senso_di_marcia,
            "fermate": fermate_della_corsa(rete["orari"], corsa_tipica),
            "corse_utili": len(corse_utili),
            "attesa": attesa,
            "tempo_viaggio": tempo_viaggio,
            "tempo_totale": attesa + tempo_viaggio,
        })
    percorsi.sort(key=lambda percorso: percorso["tempo_totale"])
    return percorsi


# Cambi a piedi e criteri: valori scelti dal gruppo, non dati GTT.
RAGGIO_A_PIEDI_METRI = 300
VELOCITA_A_PIEDI = 1.0
PENALITA_CAMBIO_SECONDI = 900
RAGGIO_TERRA_METRI = 6371000


def distanza_in_metri(lat_1, lon_1, lat_2, lon_2):
    # Formula dell'emisenoverso: distanza in linea d'aria sulla sfera terrestre.
    lat_1, lon_1, lat_2, lon_2 = np.radians(lat_1), np.radians(lon_1), np.radians(lat_2), np.radians(lon_2)
    termine = np.sin((lat_2 - lat_1) / 2) ** 2 + np.cos(lat_1) * np.cos(lat_2) * np.sin((lon_2 - lon_1) / 2) ** 2
    return 2 * RAGGIO_TERRA_METRI * np.arcsin(np.sqrt(termine))


def aggiungi_sequenze(orari):
    # Corse con la stessa linea, lo stesso senso e le stesse fermate formano una sequenza.
    orari = orari.copy()
    fermate_per_corsa = orari.groupby("trip_id")["stop_id"].apply(lambda fermate: "-".join(fermate))
    chiavi = orari.groupby("trip_id")[["route_id", "direction_id"]].first()
    chiavi["fermate"] = fermate_per_corsa
    chiavi["id_sequenza"] = chiavi["route_id"] + "|" + chiavi["direction_id"] + "|" + chiavi["fermate"]
    orari = orari.merge(chiavi[["id_sequenza"]], left_on="trip_id", right_index=True)
    # La posizione distingue le due fermate uguali di una linea circolare.
    orari["posizione"] = orari.groupby("trip_id").cumcount()
    return orari


def calcola_attese(orari, dalle_secondi):
    # Attesa = metà dell'intervallo medio tra le corse della sequenza a quella fermata,
    # contando solo le partenze dall'orologio simulato in poi: una sequenza che circola
    # solo la mattina non deve sembrare comoda nel pomeriggio.
    # Se la prima partenza è lontana (una sequenza che circola solo la sera), l'attesa è
    # almeno il tempo che manca a quella partenza.
    # Con meno di due corse l'attesa non si può stimare e resta vuota (NaN).
    tutte_le_chiavi = orari.groupby(["id_sequenza", "posizione"]).size().index
    da_adesso = orari[orari["partenza"] >= dalle_secondi]
    passaggi = da_adesso.groupby(["id_sequenza", "posizione"])["partenza"].agg(["min", "max", "count"])
    meta_intervallo = (passaggi["max"] - passaggi["min"]) / (passaggi["count"] - 1) / 2
    attesa_prima_partenza = passaggi["min"] - dalle_secondi
    attese = np.maximum(meta_intervallo, attesa_prima_partenza)
    attese[passaggi["count"] < 2] = np.nan
    # Le fermate senza partenze da adesso in poi restano, con attesa vuota.
    return attese.reindex(tutte_le_chiavi)


def calcola_archi_a_piedi(fermate):
    latitudini = fermate["stop_lat"].astype(float).to_numpy()
    longitudini = fermate["stop_lon"].astype(float).to_numpy()
    codici = list(fermate["stop_id"])
    archi = []
    for i in range(len(codici)):
        distanze = distanza_in_metri(latitudini[i], longitudini[i], latitudini, longitudini)
        for j in np.where(distanze <= RAGGIO_A_PIEDI_METRI)[0]:
            if i != j:
                archi.append((codici[i], codici[j], distanze[j] / VELOCITA_A_PIEDI))
    return archi


def costruisci_grafo_con_cambi(orari, fermate, dalle_secondi):
    # Nodi "fermata": dove si sale, si scende e si parte a piedi.
    # Nodi "a_piedi": si arriva in una fermata camminando; da qui si sale soltanto, così
    # tra due mezzi c'è al massimo una camminata e non una catena di camminate.
    # Nodi "corsa": una fermata dentro una sequenza; si passa da uno all'altro viaggiando.
    # Nodi "salita": appena saliti; da qui si può solo viaggiare fino alla fermata dopo.
    # Così non si può salire e scendere subito alla stessa fermata: sarebbe un modo di
    # trasformare un arrivo a piedi in un arrivo in fermata e camminare ancora.
    # Gli orari devono già avere le colonne di aggiungi_sequenze.
    grafo = nx.DiGraph()

    fermata_dopo = orari.groupby("trip_id").shift(-1)
    viaggi = pd.DataFrame({
        "id_sequenza": orari["id_sequenza"],
        "posizione": orari["posizione"],
        "tempo": fermata_dopo["arrivo"] - orari["partenza"],
    }).dropna(subset=["tempo"])
    tempi_medi = viaggi.groupby(["id_sequenza", "posizione"])["tempo"].mean()
    for (id_sequenza, posizione), tempo in tempi_medi.items():
        nodo_dopo = ("corsa", id_sequenza, posizione + 1)
        grafo.add_edge(("corsa", id_sequenza, posizione), nodo_dopo, tipo="viaggio", tempo=tempo)
        grafo.add_edge(("salita", id_sequenza, posizione), nodo_dopo, tipo="viaggio", tempo=tempo)

    attese = calcola_attese(orari, dalle_secondi)
    attese_accessibili = calcola_attese(orari[orari["wheelchair_accessible"] == "1"], dalle_secondi)
    passaggi = orari.drop_duplicates(["id_sequenza", "posizione"])
    for passaggio in passaggi.itertuples():
        nodo_fermata = ("fermata", passaggio.stop_id)
        nodo_corsa = ("corsa", passaggio.id_sequenza, passaggio.posizione)
        grafo.add_node(nodo_corsa, stop_id=passaggio.stop_id)
        chiave = (passaggio.id_sequenza, passaggio.posizione)
        attesa = attese[chiave]
        attesa_accessibile = attese_accessibili.get(chiave, np.nan)
        nodo_salita = ("salita", passaggio.id_sequenza, passaggio.posizione)
        for nodo_di_partenza in (nodo_fermata, ("a_piedi", passaggio.stop_id)):
            grafo.add_edge(nodo_di_partenza, nodo_salita, tipo="salita", route_id=passaggio.route_id,
                           attesa=attesa, attesa_accessibile=attesa_accessibile)
        grafo.add_edge(nodo_corsa, nodo_fermata, tipo="discesa", tempo=0)

    # Si cammina anche da e verso le fermate senza corse in quel giorno: da lì si può
    # comunque raggiungere a piedi una fermata servita vicina.
    for da_fermata, a_fermata, tempo in calcola_archi_a_piedi(fermate):
        grafo.add_edge(("fermata", da_fermata), ("a_piedi", a_fermata), tipo="a_piedi", tempo=tempo)
    return grafo


def ricostruisci_tratti(grafo, nodi, accessibile):
    tratti = []
    for nodo_da, nodo_a in zip(nodi[:-1], nodi[1:]):
        arco = grafo.edges[nodo_da, nodo_a]
        if arco["tipo"] == "a_piedi":
            tratti.append({"tipo": "a_piedi", "fermate": [nodo_da[1], nodo_a[1]], "tempo": arco["tempo"]})
        elif arco["tipo"] == "salita":
            attesa = arco["attesa_accessibile"] if accessibile else arco["attesa"]
            # Il senso di marcia è il secondo pezzo dell'id della sequenza (linea|senso|fermate):
            # serve poi a cercare le corse vere (calcola_orari_del_percorso).
            senso_di_marcia = nodo_a[1].split("|")[1]
            tratti.append({"tipo": "mezzo", "route_id": arco["route_id"], "direction_id": senso_di_marcia,
                           "fermate": [nodo_da[1]], "attesa": attesa, "tempo": 0})
        elif arco["tipo"] == "viaggio":
            tratti[-1]["fermate"].append(grafo.nodes[nodo_a]["stop_id"])
            tratti[-1]["tempo"] = tratti[-1]["tempo"] + arco["tempo"]
    return tratti


def trova_percorso(rete, origine, destinazione, meno_cambi=False, accessibile=False, fermate_senza_ascensore=(),
                   fermate_segnalate=(), linee_escluse=()):
    # Restituisce il percorso migliore secondo i criteri scelti, oppure None.
    # fermate_segnalate e linee_escluse vengono dalle segnalazioni valide.
    if origine == destinazione:
        return None
    grafo = rete["grafo_con_cambi"]
    # Una fermata segnalata blocca solo salita e discesa: chi è lì può camminare a quella
    # vicina (scelta del gruppo). Per l'accessibilità invece la
    # fermata si evita del tutto, anche a piedi.
    fermate_segnalate = set(fermate_segnalate)
    linee_da_evitare = set(linee_escluse)
    fermate_da_evitare = set()
    if accessibile:
        non_accessibili = rete["fermate"][rete["fermate"]["wheelchair_boarding"] == "2"]["stop_id"]
        fermate_da_evitare = set(non_accessibili) | set(fermate_senza_ascensore)
    # La penalità colpisce ogni salita, anche la prima: tra percorsi con i mezzi è uguale per
    # tutti, ma avvantaggia un percorso fatto solo a piedi (limite noto, al massimo 300 m).
    penalita = PENALITA_CAMBIO_SECONDI if meno_cambi else 0

    def peso(nodo_da, nodo_a, arco):
        # Restituire None vuol dire "questo arco non si può usare".
        # Una fermata da evitare blocca salita, discesa e camminate; a bordo ci si passa.
        for nodo in (nodo_da, nodo_a):
            if nodo[0] in ("fermata", "a_piedi") and nodo[1] in fermate_da_evitare:
                return None
        if arco["tipo"] == "salita" and (nodo_da[1] in fermate_segnalate or arco["route_id"] in linee_da_evitare):
            return None
        if arco["tipo"] == "discesa" and nodo_a[1] in fermate_segnalate:
            return None
        if arco["tipo"] == "salita":
            attesa = arco["attesa_accessibile"] if accessibile else arco["attesa"]
            if pd.isna(attesa):
                return None
            return attesa + penalita
        return arco["tempo"]

    if ("fermata", origine) not in grafo:
        return None
    costi, cammini = nx.single_source_dijkstra(grafo, ("fermata", origine), weight=peso)
    # Alla destinazione si arriva scendendo da un mezzo oppure a piedi: si tiene il meno costoso.
    arrivi = [nodo for nodo in (("fermata", destinazione), ("a_piedi", destinazione)) if nodo in costi]
    if not arrivi:
        return None
    arrivo_migliore = min(arrivi, key=lambda nodo: costi[nodo])
    nodi = cammini[arrivo_migliore]

    tratti = ricostruisci_tratti(grafo, nodi, accessibile)
    tratti_in_mezzo = [tratto for tratto in tratti if tratto["tipo"] == "mezzo"]
    attesa = sum(tratto["attesa"] for tratto in tratti_in_mezzo)
    tempo_in_movimento = sum(tratto["tempo"] for tratto in tratti)
    return {
        "tratti": tratti,
        "cambi": max(len(tratti_in_mezzo) - 1, 0),
        "attesa": attesa,
        "tempo_totale": attesa + tempo_in_movimento,
    }


# Prossime partenze.
# Una corsa partita fino a 30 minuti prima può essere ancora in arrivo, se è in ritardo.
FINESTRA_RITARDO_SECONDI = 1800


def secondi_dalla_mezzanotte(istante):
    return istante.hour * 3600 + istante.minute * 60 + istante.second


def secondi_in_orario(secondi):
    # 25:10 diventa 01:10: nella pagina si mostra l'ora dell'orologio.
    ore = (secondi // 3600) % 24
    minuti = (secondi % 3600) // 60
    return f"{ore:02d}:{minuti:02d}"


def calcola_ritardi_misurati(orari, ritardi, data):
    # Il feed dà il ritardo in due forme: in secondi, oppure come orario previsto (POSIX).
    # Nel secondo caso il ritardo è l'orario previsto meno quello programmato.
    mezzanotte = datetime(data.year, data.month, data.day, tzinfo=config.ORA_ITALIANA)
    mezzanotte_posix = int(mezzanotte.timestamp())
    misurati = ritardi.merge(orari[["trip_id", "stop_sequence", "arrivo"]], on=["trip_id", "stop_sequence"])
    dal_orario_previsto = misurati["arrival_timestamp"] - mezzanotte_posix - misurati["arrivo"]
    misurati["ritardo"] = misurati["arrival_delay"].fillna(dal_orario_previsto)
    return misurati[["trip_id", "stop_sequence", "ritardo"]]


def ritardo_alla_fermata(ritardi_della_corsa, sequenza_fermata):
    # Restituisce il ritardo in secondi, None se la corsa non ha dati in tempo reale,
    # oppure "passata" se le misure riguardano solo fermate dopo questa.
    if len(ritardi_della_corsa) == 0:
        return None
    misure_prima = ritardi_della_corsa[ritardi_della_corsa["stop_sequence"] <= sequenza_fermata]
    if len(misure_prima) == 0:
        return "passata"
    # Regola GTFS-Realtime: il ritardo misurato vale anche per le fermate successive.
    ultima_misura = misure_prima.sort_values("stop_sequence").iloc[-1]
    return int(ultima_misura["ritardo"])


def prossime_partenze(rete, ritardi_misurati, fermata, istante, quante=5):
    adesso = secondi_dalla_mezzanotte(istante)
    orari = rete["orari"]
    ultima_fermata = orari.groupby("trip_id")["stop_sequence"].transform("max")
    # Al capolinea di arrivo una corsa non parte: si tolgono quelle righe.
    della_fermata = orari[(orari["stop_id"] == fermata) & (orari["stop_sequence"] < ultima_fermata)]
    candidate = della_fermata[della_fermata["partenza"] >= adesso - FINESTRA_RITARDO_SECONDI]
    nomi_linee = rete["linee"].set_index("route_id")["route_short_name"]

    partenze = []
    for corsa in candidate.itertuples():
        ritardi_della_corsa = ritardi_misurati[ritardi_misurati["trip_id"] == corsa.trip_id]
        ritardo = ritardo_alla_fermata(ritardi_della_corsa, corsa.stop_sequence)
        if ritardo == "passata":
            continue
        prevista = corsa.partenza if ritardo is None else corsa.partenza + ritardo
        if prevista < adesso:
            continue
        partenze.append({
            "route_id": corsa.route_id,
            "linea": nomi_linee[corsa.route_id],
            "destinazione": corsa.trip_headsign,
            "programmata": secondi_in_orario(corsa.partenza),
            "prevista": secondi_in_orario(prevista),
            "secondi_previsti": prevista,
            # Differenza tra i minuti mostrati, così orario e ritardo tornano sempre tra loro.
            "ritardo_minuti": None if ritardo is None else int(prevista // 60 - corsa.partenza // 60),
            "tempo_reale": ritardo is not None,
        })
    partenze.sort(key=lambda partenza: partenza["secondi_previsti"])
    return partenze[:quante]


def prima_corsa_dopo(rete, ritardi_misurati, tratto, adesso, accessibile):
    # Tra le corse che partono dalla fermata di salita non prima di "adesso", quella che
    # arriva prima alla fermata di discesa, con orari previsti (ritardo compreso): una
    # variante lunga che parte un minuto prima non conviene. A parità di arrivo si prende
    # quella che parte più tardi, perché si aspetta meno. Si guardano tutte le corse
    # della linea e del senso, non solo la sequenza scelta da Dijkstra: anche un'altra
    # variante va bene, se passa dalle due fermate.
    orari = rete["orari"]
    corse = trova_corse_utili(orari, tratto["route_id"], tratto["direction_id"],
                              tratto["fermate"][0], tratto["fermate"][-1])
    if accessibile:
        corse_accessibili = orari.loc[orari["wheelchair_accessible"] == "1", "trip_id"].unique()
        corse = corse[corse["trip_id"].isin(corse_accessibili)]

    migliore = None
    for corsa in corse.itertuples():
        ritardi_della_corsa = ritardi_misurati[ritardi_misurati["trip_id"] == corsa.trip_id]
        ritardo_salita = ritardo_alla_fermata(ritardi_della_corsa, corsa.stop_sequence_origine)
        if ritardo_salita == "passata":
            continue
        partenza = corsa.partenza + (ritardo_salita or 0)
        if partenza < adesso:
            continue
        # La discesa viene dopo la salita, quindi qui non può risultare "passata".
        ritardo_discesa = ritardo_alla_fermata(ritardi_della_corsa, corsa.stop_sequence_destinazione)
        arrivo = corsa.arrivo + (ritardo_discesa or 0)
        if migliore is not None:
            if arrivo > migliore["arrivo"]:
                continue
            if arrivo == migliore["arrivo"] and partenza <= migliore["partenza"]:
                continue
        migliore = {
            "partenza": int(partenza),
            "arrivo": int(arrivo),
            "tempo_reale": ritardo_salita is not None,
            # Servono per disegnare il tracciato di questa corsa (taglia_tracciato).
            "trip_id": corsa.trip_id,
            "stop_sequence_origine": int(corsa.stop_sequence_origine),
            "stop_sequence_destinazione": int(corsa.stop_sequence_destinazione),
        }
    return migliore


def calcola_orari_del_percorso(rete, ritardi_misurati, percorso, istante, accessibile=False):
    # Il percorso è scelto con le attese medie; qui lo si percorre dall'istante dato,
    # prendendo a ogni salita la prima corsa vera. None se una corsa non c'è più.
    adesso = secondi_dalla_mezzanotte(istante)
    orari_dei_tratti = []
    for tratto in percorso["tratti"]:
        if tratto["tipo"] == "a_piedi":
            corsa = None
            partenza = adesso
            arrivo = adesso + int(round(tratto["tempo"]))
            tempo_reale = False
        else:
            corsa = prima_corsa_dopo(rete, ritardi_misurati, tratto, adesso, accessibile)
            if corsa is None:
                return None
            partenza = corsa["partenza"]
            arrivo = corsa["arrivo"]
            tempo_reale = corsa["tempo_reale"]
        orari_dei_tratti.append({
            "partenza": partenza,
            "arrivo": arrivo,
            "attesa": partenza - adesso,
            "tempo_reale": tempo_reale,
            "corsa": corsa,
        })
        adesso = arrivo
    return {
        "tratti": orari_dei_tratti,
        "arrivo": adesso,
        "durata": adesso - secondi_dalla_mezzanotte(istante),
    }


# Tracciati sulla mappa (shapes.txt). Soglia proposta da Claude e approvata dal gruppo, non dato GTT:
# in una misura sui dati GTT il 95% delle fermate dista dal tracciato meno di 12 m.
DISTANZA_MASSIMA_DAL_TRACCIATO_METRI = 50
# Vicino a Torino un grado di longitudine è più corto di uno di latitudine: per distanze
# di pochi metri basta trasformare i gradi in metri con questi due fattori.
METRI_PER_GRADO_LAT = 111320
METRI_PER_GRADO_LON = 111320 * np.cos(np.radians(45.07))


def in_metri(latitudini_longitudini):
    return latitudini_longitudini * np.array([METRI_PER_GRADO_LAT, METRI_PER_GRADO_LON])


def distanze_dai_segmenti(punto, tracciato):
    # Distanza del punto da ogni segmento del tracciato e posizione del punto più vicino
    # lungo il tracciato: numero del segmento più la frazione percorsa (2.5 = metà del terzo).
    inizio = tracciato[:-1]
    direzione = tracciato[1:] - inizio
    lunghezza_quadra = (direzione ** 2).sum(axis=1)
    # Due punti uguali di fila fanno un segmento lungo zero: si evita la divisione per zero.
    lunghezza_quadra[lunghezza_quadra == 0] = 1e-9
    frazione = np.clip(((punto - inizio) * direzione).sum(axis=1) / lunghezza_quadra, 0, 1)
    proiezione = inizio + direzione * frazione[:, None]
    distanze = np.sqrt(((punto - proiezione) ** 2).sum(axis=1))
    return distanze, np.arange(len(frazione)) + frazione


def abbina_fermate_al_tracciato(punti_fermate, tracciato):
    # Programmazione dinamica: a ogni fermata un segmento, mai prima di quello della
    # fermata precedente, con la somma delle distanze più piccola possibile. Il segmento
    # più vicino da solo sbaglia dove il mezzo ripassa vicino a sé stesso (andata e
    # ritorno sulla stessa strada, anelli).
    distanze = []
    posizioni = []
    for punto in punti_fermate:
        distanze_del_punto, posizioni_del_punto = distanze_dai_segmenti(punto, tracciato)
        distanze.append(distanze_del_punto)
        posizioni.append(posizioni_del_punto)
    distanze = np.array(distanze)
    posizioni = np.array(posizioni)

    costo = distanze[0].copy()
    scelte_precedenti = []
    for numero_fermata in range(1, len(distanze)):
        # Per ogni segmento: il segmento fino a questo compreso dove la fermata precedente costa meno.
        dove = np.zeros(len(costo), dtype=int)
        for numero_segmento in range(1, len(costo)):
            if costo[numero_segmento] < costo[dove[numero_segmento - 1]]:
                dove[numero_segmento] = numero_segmento
            else:
                dove[numero_segmento] = dove[numero_segmento - 1]
        scelte_precedenti.append(dove)
        costo = distanze[numero_fermata] + costo[dove]

    # Si parte dall'ultima fermata e si torna indietro seguendo le scelte salvate.
    segmento = int(costo.argmin())
    scelti = [segmento]
    for dove in reversed(scelte_precedenti):
        segmento = int(dove[segmento])
        scelti.append(segmento)
    scelti.reverse()
    righe = np.arange(len(scelti))
    return distanze[righe, scelti], posizioni[righe, scelti]


def prepara_tracciati(orari, fermate):
    # Per ogni tracciato delle corse del giorno: i punti (lat, lon) e, per ogni fermata
    # nell'ordine della corsa, la posizione lungo il tracciato e la distanza.
    # Misura sui dati GTT: tutte le corse urbane con lo stesso shape_id hanno le stesse
    # fermate, quindi basta abbinare una corsa per tracciato.
    con_tracciato = orari[orari["shape_id"] != ""]
    una_per_tracciato = con_tracciato.drop_duplicates("shape_id")["trip_id"]
    righe = con_tracciato[con_tracciato["trip_id"].isin(una_per_tracciato)]
    coordinate = fermate.set_index("stop_id")[["stop_lat", "stop_lon"]]
    punti_dei_tracciati = dati_gtfs.carica_tracciati(righe["shape_id"].unique())
    fermate_per_tracciato = {}
    for codice, gruppo in righe.groupby("shape_id"):
        fermate_per_tracciato[codice] = gruppo.sort_values("posizione")

    tracciati = {}
    for codice, punti in punti_dei_tracciati.groupby("shape_id"):
        punti = punti[["shape_pt_lat", "shape_pt_lon"]].to_numpy()
        if len(punti) < 2:
            continue
        punti_fermate = coordinate.loc[fermate_per_tracciato[codice]["stop_id"]].to_numpy()
        distanze, posizioni = abbina_fermate_al_tracciato(in_metri(punti_fermate), in_metri(punti))
        tracciati[codice] = {"punti": punti, "posizioni": posizioni, "distanze": distanze}
    return tracciati


def punto_alla_posizione(punti, posizione):
    # L'ultima posizione possibile è la fine dell'ultimo segmento (frazione 1).
    segmento = min(int(posizione), len(punti) - 2)
    frazione = posizione - segmento
    return punti[segmento] + (punti[segmento + 1] - punti[segmento]) * frazione


def taglia_tracciato(rete, trip_id, sequenza_salita, sequenza_discesa):
    # Il pezzo di tracciato della corsa dalla fermata di salita a quella di discesa,
    # come lista di [lat, lon]. None se non c'è il tracciato o se una delle due fermate
    # è troppo lontana: allora la pagina disegna le linee dritte tra le fermate.
    orari = rete["orari"]
    della_corsa = orari[orari["trip_id"] == trip_id]
    tracciato = rete["tracciati"].get(della_corsa["shape_id"].iloc[0])
    if tracciato is None:
        return None
    salita = della_corsa.loc[della_corsa["stop_sequence"] == sequenza_salita, "posizione"].iloc[0]
    discesa = della_corsa.loc[della_corsa["stop_sequence"] == sequenza_discesa, "posizione"].iloc[0]
    # Le fermate del tracciato sono quelle di un'altra corsa con lo stesso shape_id: se un
    # feed futuro avesse corse con più fermate, si ripiega invece di dare errore.
    if discesa >= len(tracciato["distanze"]):
        return None
    for posizione_fermata in (salita, discesa):
        if tracciato["distanze"][posizione_fermata] > DISTANZA_MASSIMA_DAL_TRACCIATO_METRI:
            return None
    inizio = tracciato["posizioni"][salita]
    fine = tracciato["posizioni"][discesa]
    # Due fermate sullo stesso segmento possono risultare invertite: sui segmenti lunghi
    # anche di centinaia di metri (sui tracciati del 3/12/2026: 6 coppie, la peggiore di 248 m).
    if fine < inizio:
        return None
    punti = tracciato["punti"]
    scelti = [punto_alla_posizione(punti, inizio)]
    scelti.extend(punti[int(inizio) + 1:int(fine) + 1])
    scelti.append(punto_alla_posizione(punti, fine))
    return [[round(float(lat), 6), round(float(lon), 6)] for lat, lon in scelti]


def tracciato_del_tratto(rete, tratto, corsa=None):
    # Si disegna la corsa vera del ricalcolo; senza orari veri, la prima corsa del giorno
    # della stessa linea e dello stesso senso che passa dalle due fermate.
    if corsa is None:
        corse = trova_corse_utili(rete["orari"], tratto["route_id"], tratto["direction_id"],
                                  tratto["fermate"][0], tratto["fermate"][-1])
        if len(corse) == 0:
            return None
        corsa = corse.iloc[0]
    return taglia_tracciato(rete, corsa["trip_id"], corsa["stop_sequence_origine"], corsa["stop_sequence_destinazione"])


# Effetto delle segnalazioni. Regola proposta da Claude e approvata dal gruppo. Nel
# database si salva il caso, non l'effetto: per cambiare la regola basta
# cambiare queste righe.
CASI = ["incidente", "lavori", "sciopero", "guasto dei mezzi", "altro"]
CASI_CHE_ESCLUDONO_LA_LINEA = ["sciopero", "guasto dei mezzi"]


def controlla_segnalazione(caso, route_id, stop_id, testo):
    # Restituisce il motivo per cui la segnalazione non si può salvare, oppure None.
    if caso not in CASI:
        return "Caso non valido: " + caso
    if caso in CASI_CHE_ESCLUDONO_LA_LINEA and route_id == "":
        return "Per il caso " + caso + " serve la linea"
    if caso == "lavori" and stop_id == "":
        return "Per il caso lavori serve la fermata"
    if caso == "incidente" and route_id == "" and stop_id == "":
        return "Per il caso incidente serve la linea o la fermata"
    # "altro" non cambia i percorsi: senza descrizione la segnalazione non direbbe niente
    # (richiesta del gruppo).
    if caso == "altro" and testo.strip() == "":
        return "Per il caso altro serve la descrizione"
    return None


# Durata delle segnalazioni (scelta del gruppo): la fine si
# mostra soltanto, perché l'orologio simulato è fermo; chiude sempre l'operatore. Valori
# proposti da Claude e approvati dal gruppo, non dati GTT. None = fine giornata;
# per "altro" l'orario lo sceglie chi segnala.
MINUTI_DI_DURATA = {"incidente": 60, "guasto dei mezzi": 120, "lavori": None, "sciopero": None}
FINE_GIORNATA_MINUTI = 24 * 60


def solo_cifre(testo):
    # isdigit() accetta anche "²" (che int() rifiuta) e le cifre di altri alfabeti: qui solo 0-9.
    if testo == "":
        return False
    for carattere in testo:
        if carattere not in "0123456789":
            return False
    return True


def orario_in_minuti(orario):
    # "17:30" diventa 1050 (minuti dalla mezzanotte); None se il testo non è un orario.
    # "24:00" vuol dire fine giornata, così l'operatore può sceglierla anche a mano.
    parti = orario.strip().split(":")
    if len(parti) != 2 or not solo_cifre(parti[0]) or not solo_cifre(parti[1]):
        return None
    ore = int(parti[0])
    minuti = int(parti[1])
    if ore == 24 and minuti == 0:
        return FINE_GIORNATA_MINUTI
    if ore > 23 or minuti > 59:
        return None
    return ore * 60 + minuti


def minuti_in_orario(minuti):
    if minuti >= FINE_GIORNATA_MINUTI:
        return "fine giornata"
    return f"{minuti // 60:02d}:{minuti % 60:02d}"


def fine_prevista(caso, adesso_minuti):
    # I minuti dalla mezzanotte in cui la segnalazione smette di valere; None per "altro".
    if caso not in MINUTI_DI_DURATA:
        return None
    if MINUTI_DI_DURATA[caso] is None:
        return FINE_GIORNATA_MINUTI
    return adesso_minuti + MINUTI_DI_DURATA[caso]


def controlla_orario_di_fine(orario, adesso_minuti):
    # Restituisce (minuti, None) se l'orario va bene, altrimenti (None, motivo).
    minuti = orario_in_minuti(orario)
    if minuti is None:
        return None, "Orario di fine non valido: scrivilo come 17:30"
    if minuti <= adesso_minuti:
        return None, "L'orario di fine deve venire dopo l'orologio simulato (" + minuti_in_orario(adesso_minuti) + ")"
    return minuti, None


def effetto_della_segnalazione(caso, route_id, stop_id):
    # ("linea", route_id), ("fermata", stop_id) oppure None se non cambia il percorso.
    if caso in CASI_CHE_ESCLUDONO_LA_LINEA:
        return ("linea", route_id)
    if caso == "lavori":
        return ("fermata", stop_id)
    if caso == "incidente":
        if stop_id != "":
            return ("fermata", stop_id)
        return ("linea", route_id)
    return None


def cerca_fermate_per_nome(fermate, testo, massimo):
    # Quasi tutti i nomi iniziano con "Fermata NNN - ": si ordina sulla parte dopo il
    # trattino, mettendo prima i nomi che iniziano con il testo cercato.
    # n=1: si taglia solo al primo trattino ("Fermata 243 - DUOMO - MUSEI REALI").
    nomi = fermate["stop_name"]
    trovate = fermate[nomi.str.contains(testo, case=False, regex=False)].copy()
    trovate["nome_breve"] = trovate["stop_name"].str.split(" - ", n=1).str[-1]
    trovate["inizia_col_testo"] = trovate["nome_breve"].str.lower().str.startswith(testo.lower())
    trovate = trovate.sort_values(["inizia_col_testo", "nome_breve"], ascending=[False, True])
    return list(trovate.head(massimo)["stop_id"])


def esclusioni_dalle_segnalazioni(segnalazioni_valide):
    fermate_segnalate = set()
    linee_escluse = set()
    for segnalazione in segnalazioni_valide:
        effetto = effetto_della_segnalazione(segnalazione["caso"], segnalazione["route_id"], segnalazione["stop_id"])
        if effetto is None:
            continue
        if effetto[0] == "linea":
            linee_escluse.add(effetto[1])
        else:
            fermate_segnalate.add(effetto[1])
    return fermate_segnalate, linee_escluse


if __name__ == "__main__":
    rete = costruisci_rete(config.ISTANTE_SIMULATO)
    numero_tratte = 0
    for grafo in rete["grafi_per_linea"].values():
        numero_tratte = numero_tratte + grafo.number_of_edges()
    print("grafi (linea e senso di marcia)", len(rete["grafi_per_linea"]))
    print("tratte", numero_tratte)
    grafo_con_cambi = rete["grafo_con_cambi"]
    print("grafo con i cambi: nodi", grafo_con_cambi.number_of_nodes(), "archi", grafo_con_cambi.number_of_edges())
    print("tracciati", len(rete["tracciati"]))
