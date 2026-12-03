import pytest

import config
import rete as modulo_rete

# Coppie di fermate scelte sugli orari reali (tram 4, bus 2, metro), controllate sugli
# orari del 3/12/2026.
ULIVI = "2456"
LAURO_ROSSI = "1516"
CANELLI = "670"
TAZZOLI = "483"
METRO_FERMI = "3619"
METRO_PORTA_NUOVA = "3634"
METRO_BENGASI = "8648"
METRO_LINGOTTO = "3640"
SOFIA_CAPOLINEA = "3532"
# Coppie trovate in revisione: linee con varianti di percorso.
LINEA_10_DA = "2745"
LINEA_10_A = "2198"
LINEA_20_DA = "608"
LINEA_20_A = "8833"
LINEA_35_DA = "3031"
LINEA_35_A = "3738"


def test_orario_dopo_mezzanotte():
    assert modulo_rete.orario_in_secondi("25:10:00") == 25 * 3600 + 10 * 60


def test_dimensioni_della_rete(rete):
    # Valori misurati sulle corse del 3/12/2026.
    numero_tratte = 0
    for grafo in rete["grafi_per_linea"].values():
        numero_tratte = numero_tratte + grafo.number_of_edges()
    assert len(rete["grafi_per_linea"]) == 253
    assert numero_tratte == 8011


def test_tram_4(rete):
    percorsi = modulo_rete.trova_percorsi_diretti(rete, ULIVI, LAURO_ROSSI)
    assert percorsi[0]["route_id"] == "4U"
    assert len(percorsi[0]["fermate"]) == 9


def test_bus_2(rete):
    percorsi = modulo_rete.trova_percorsi_diretti(rete, CANELLI, TAZZOLI)
    assert percorsi[0]["route_id"] == "2U"


def test_metro_nei_due_sensi(rete):
    andata = modulo_rete.trova_percorsi_diretti(rete, METRO_FERMI, METRO_PORTA_NUOVA)
    ritorno = modulo_rete.trova_percorsi_diretti(rete, METRO_PORTA_NUOVA, METRO_FERMI)
    assert andata[0]["route_id"] == "METROU"
    assert ritorno[0]["route_id"] == "METROU"
    assert andata[0]["fermate"][0] == METRO_FERMI
    assert andata[0]["fermate"][-1] == METRO_PORTA_NUOVA
    assert len(andata[0]["fermate"]) == 15


def test_metro_tratto_breve(rete):
    percorsi = modulo_rete.trova_percorsi_diretti(rete, METRO_BENGASI, METRO_LINGOTTO)
    assert percorsi[0]["route_id"] == "METROU"
    assert len(percorsi[0]["fermate"]) == 3


def test_attesa_metro_realistica(rete):
    percorsi = modulo_rete.trova_percorsi_diretti(rete, METRO_FERMI, METRO_PORTA_NUOVA)
    attesa_in_minuti = percorsi[0]["attesa"] / 60
    # Se i due sensi di marcia si mescolassero, i passaggi conterebbero doppio e l'attesa si dimezzerebbe.
    assert 1.5 < attesa_in_minuti < 5


def test_nessun_giro_al_capolinea(rete):
    # Nel verso opposto la fermata di partenza è quella dall'altro lato della strada:
    # senza cambi l'unico modo sarebbe arrivare al capolinea e tornare indietro.
    assert modulo_rete.trova_percorsi_diretti(rete, LAURO_ROSSI, ULIVI) == []


def test_nessuna_linea_diretta(rete):
    assert modulo_rete.trova_percorsi_diretti(rete, METRO_FERMI, SOFIA_CAPOLINEA) == []


def test_stessa_fermata(rete):
    assert modulo_rete.trova_percorsi_diretti(rete, METRO_FERMI, METRO_FERMI) == []


def test_percorsi_ordinati_e_tempi_coerenti(rete):
    percorsi = modulo_rete.trova_percorsi_diretti(rete, ULIVI, LAURO_ROSSI)
    tempi_totali = [percorso["tempo_totale"] for percorso in percorsi]
    assert tempi_totali == sorted(tempi_totali)
    for percorso in percorsi:
        assert percorso["tempo_totale"] == percorso["attesa"] + percorso["tempo_viaggio"]


def test_nessun_percorso_tra_varianti_diverse(rete):
    # Nel grafo del 10 le due fermate sono collegate, ma stanno su varianti diverse:
    # nessuna corsa del giorno simulato passa da entrambe.
    assert modulo_rete.trova_percorsi_diretti(rete, LINEA_10_DA, LINEA_10_A) == []


def test_attesa_sulle_sole_corse_utili(rete):
    # Il 20 passa spesso da 608, ma solo 2 corse arrivano fino a 8833:
    # l'attesa va calcolata su quelle 2, non su tutte le partenze.
    percorsi = modulo_rete.trova_percorsi_diretti(rete, LINEA_20_DA, LINEA_20_A)
    assert percorsi[0]["route_id"] == "20U"
    assert percorsi[0]["corse_utili"] == 2
    assert percorsi[0]["attesa"] / 60 > 60


def test_fermate_dalla_partenza_all_arrivo(rete):
    for origine, destinazione in [(ULIVI, LAURO_ROSSI), (CANELLI, TAZZOLI), (METRO_BENGASI, METRO_LINGOTTO)]:
        for percorso in modulo_rete.trova_percorsi_diretti(rete, origine, destinazione):
            assert percorso["fermate"][0] == origine
            assert percorso["fermate"][-1] == destinazione


def test_fermate_della_corsa_tipica(rete):
    # Sul 35 da 3031 a 3738 alcune corse possono fare un giro più lungo: si mostrano le
    # fermate della corsa dal tempo mediano, non quelle della prima.
    percorsi = modulo_rete.trova_percorsi_diretti(rete, LINEA_35_DA, LINEA_35_A)
    percorso_35 = [percorso for percorso in percorsi if percorso["route_id"] == "35U"][0]
    assert percorso_35["corse_utili"] == 79
    assert len(percorso_35["fermate"]) == 10


BUS_VINZAGLIO = "3171"
METRO_VINZAGLIO = "3632"
METRO_PORTA_SUSA = "3631"
BUS_VALENZA = "3402"
METRO_ITALIA_61 = "8354"


def linee_del_percorso(percorso):
    return [tratto["route_id"] for tratto in percorso["tratti"] if tratto["tipo"] == "mezzo"]


def fermate_di_salita_e_discesa(percorso):
    fermate = set()
    for tratto in percorso["tratti"]:
        fermate.add(tratto["fermate"][0])
        fermate.add(tratto["fermate"][-1])
    return fermate


def test_distanza_in_metri():
    # Un grado di latitudine misura circa 111 km.
    assert round(modulo_rete.distanza_in_metri(45.0, 7.0, 46.0, 7.0)) == 111195


def test_percorso_con_un_cambio(rete):
    percorso = modulo_rete.trova_percorso(rete, METRO_FERMI, SOFIA_CAPOLINEA)
    assert percorso["cambi"] == 1
    assert linee_del_percorso(percorso) == ["METROU", "2U"]


def test_percorso_diretto_uguale_ai_percorsi_diretti(rete):
    percorso = modulo_rete.trova_percorso(rete, ULIVI, LAURO_ROSSI)
    assert percorso["cambi"] == 0
    assert linee_del_percorso(percorso) == ["4U"]
    assert len(percorso["tratti"][0]["fermate"]) == 9


def test_variante_raggiunta_a_piedi(rete):
    # Nessuna corsa del 10 va da 2745 a 2198 (percorsi diretti): si cammina fino a 2746.
    percorso = modulo_rete.trova_percorso(rete, LINEA_10_DA, LINEA_10_A)
    assert percorso["tratti"][0]["tipo"] == "a_piedi"
    assert percorso["tratti"][0]["fermate"] == [LINEA_10_DA, "2746"]
    assert linee_del_percorso(percorso) == ["10U"]


def test_stessa_fermata_nessun_percorso(rete):
    assert modulo_rete.trova_percorso(rete, ULIVI, ULIVI) is None


def test_mai_due_camminate_di_fila(rete):
    # Prima della correzione, senza cambi, qui si camminava per 15 tratti di fila.
    for meno_cambi in (False, True):
        percorso = modulo_rete.trova_percorso(rete, "601", "1256", meno_cambi=meno_cambi)
        tipi = [tratto["tipo"] for tratto in percorso["tratti"]]
        for tipo, tipo_dopo in zip(tipi[:-1], tipi[1:]):
            assert not (tipo == "a_piedi" and tipo_dopo == "a_piedi")


def test_meno_cambi(rete):
    # Qui il percorso più veloce ha più cambi di quello scelto con il criterio meno cambi.
    veloce = modulo_rete.trova_percorso(rete, "1622", "1451")
    con_meno_cambi = modulo_rete.trova_percorso(rete, "1622", "1451", meno_cambi=True)
    assert con_meno_cambi["cambi"] < veloce["cambi"]
    assert con_meno_cambi["tempo_totale"] >= veloce["tempo_totale"]


def test_accessibile_evita_vinzaglio(rete):
    # Ascensore di Vinzaglio indicato a mano, come se fosse fuori servizio.
    veloce = modulo_rete.trova_percorso(rete, BUS_VINZAGLIO, METRO_PORTA_NUOVA)
    assert METRO_VINZAGLIO in fermate_di_salita_e_discesa(veloce)
    accessibile = modulo_rete.trova_percorso(rete, BUS_VINZAGLIO, METRO_PORTA_NUOVA, accessibile=True,
                                             fermate_senza_ascensore=[METRO_VINZAGLIO])
    assert METRO_VINZAGLIO not in fermate_di_salita_e_discesa(accessibile)
    assert METRO_PORTA_SUSA in fermate_di_salita_e_discesa(accessibile)
    assert accessibile["tempo_totale"] > veloce["tempo_totale"]


def test_accessibile_evita_italia_61(rete):
    # Con la fotografia del 3/12/2026 l'ascensore esterno di Italia 61 è fuori servizio.
    # Da VALENZA il più veloce va a piedi alla metro di Italia 61.
    import api
    assert api.fermate_senza_ascensore == [METRO_ITALIA_61]
    veloce = modulo_rete.trova_percorso(rete, BUS_VALENZA, METRO_PORTA_NUOVA)
    assert METRO_ITALIA_61 in fermate_di_salita_e_discesa(veloce)
    accessibile = modulo_rete.trova_percorso(rete, BUS_VALENZA, METRO_PORTA_NUOVA, accessibile=True,
                                             fermate_senza_ascensore=api.fermate_senza_ascensore)
    assert METRO_ITALIA_61 not in fermate_di_salita_e_discesa(accessibile)
    assert accessibile["tempo_totale"] > veloce["tempo_totale"]


def test_accessibile_da_fermata_senza_ascensore(rete):
    percorso = modulo_rete.trova_percorso(rete, METRO_VINZAGLIO, METRO_LINGOTTO, accessibile=True,
                                          fermate_senza_ascensore=[METRO_VINZAGLIO])
    assert percorso is None


def test_limite_attesa_per_sequenza(rete):
    # Limite noto del grafo con i cambi: l'attesa si calcola sulla sola sequenza di fermate,
    # quindi sulle linee con varianti è più alta di quella dei percorsi diretti (qui il 20 da
    # 1629 a 658). Se questo test fallisce, il limite è stato risolto.
    diretto = modulo_rete.trova_percorsi_diretti(rete, "1629", "658")[0]
    con_cambi = modulo_rete.trova_percorso(rete, "1629", "658")
    assert diretto["route_id"] == "20U"
    assert con_cambi["tempo_totale"] > diretto["tempo_totale"]


def test_partenza_da_fermata_senza_corse(rete):
    # La fermata 211 non ha corse nel giorno simulato: si raggiunge a piedi una fermata servita vicina.
    percorso = modulo_rete.trova_percorso(rete, "211", "658")
    assert percorso is not None
    assert percorso["tratti"][0]["tipo"] == "a_piedi"


@pytest.fixture(scope="module")
def ritardi_misurati(rete):
    # api.py li ha già calcolati all'avvio (la fixture rete lo importa): si riusano.
    import api
    return api.ritardi_misurati


def test_orario_mostrato_dopo_mezzanotte():
    assert modulo_rete.secondi_in_orario(25 * 3600 + 10 * 60) == "01:10"


def test_ritardo_alla_fermata():
    # Misure inventate per la prova: la corsa ha ritardi alle fermate 5 (60 s) e 8 (120 s).
    misure = modulo_rete.pd.DataFrame({"stop_sequence": [5, 8], "ritardo": [60, 120]})
    assert modulo_rete.ritardo_alla_fermata(misure.iloc[0:0], 3) is None
    assert modulo_rete.ritardo_alla_fermata(misure, 3) == "passata"
    assert modulo_rete.ritardo_alla_fermata(misure, 6) == 60
    assert modulo_rete.ritardo_alla_fermata(misure, 10) == 120


def test_attesa_di_una_sequenza_solo_serale():
    # Orari inventati per la prova: due corse alle 22:00 e alle 22:10, orologio alle 15:50.
    orari = modulo_rete.pd.DataFrame({
        "id_sequenza": ["S", "S"],
        "posizione": [0, 0],
        "partenza": [22 * 3600, 22 * 3600 + 600],
    })
    attese = modulo_rete.calcola_attese(orari, 15 * 3600 + 50 * 60)
    assert attese.iloc[0] == 6 * 3600 + 10 * 60


def test_prima_corsa_che_arriva_prima():
    # Corse inventate per la prova, stessa linea e senso da A a B: T1 parte alle 16:00 ma
    # fa il giro lungo e arriva alle 17:00; T2 parte alle 16:02 e arriva alle 16:12.
    righe = []
    for codice_corsa, passaggi in [("T1", [("A", 57600), ("X", 59000), ("B", 61200)]),
                                   ("T2", [("A", 57720), ("B", 58320)])]:
        for sequenza, (fermata, secondi) in enumerate(passaggi, start=1):
            righe.append({"trip_id": codice_corsa, "route_id": "L", "direction_id": "0", "stop_id": fermata,
                          "stop_sequence": sequenza, "arrivo": secondi, "partenza": secondi,
                          "wheelchair_accessible": "1"})
    rete_di_prova = {"orari": modulo_rete.pd.DataFrame(righe)}
    senza_ritardi = modulo_rete.pd.DataFrame({"trip_id": [], "stop_sequence": [], "ritardo": []})
    tratto = {"route_id": "L", "direction_id": "0", "fermate": ["A", "B"]}
    scelta = modulo_rete.prima_corsa_dopo(rete_di_prova, senza_ritardi, tratto, 57000, False)
    assert scelta["partenza"] == 57720
    assert scelta["arrivo"] == 58320


def test_ritardi_misurati_tutti_calcolati(ritardi_misurati):
    # Le 2.383 righe del feed del 3/12/2026 hanno tutte una fermata in stop_times e un ritardo.
    assert len(ritardi_misurati) == 2383
    assert ritardi_misurati["ritardo"].notna().all()


def test_prossime_partenze_a_vinzaglio(rete, ritardi_misurati):
    partenze = modulo_rete.prossime_partenze(rete, ritardi_misurati, BUS_VINZAGLIO, config.ISTANTE_SIMULATO)
    adesso = modulo_rete.secondi_dalla_mezzanotte(config.ISTANTE_SIMULATO)
    assert len(partenze) == 5
    secondi = [partenza["secondi_previsti"] for partenza in partenze]
    assert secondi == sorted(secondi)
    assert min(secondi) >= adesso
    # Il 68 delle 10:17 è in ritardo di 2 minuti: è comunque il primo a passare.
    assert (partenze[0]["linea"], partenze[0]["programmata"], partenze[0]["prevista"]) == ("68", "10:17", "10:19")
    assert partenze[0]["tempo_reale"]


def test_metro_senza_tempo_reale(rete, ritardi_misurati):
    partenze = modulo_rete.prossime_partenze(rete, ritardi_misurati, METRO_PORTA_NUOVA, config.ISTANTE_SIMULATO)
    assert len(partenze) == 5
    assert not any(partenza["tempo_reale"] for partenza in partenze)


def test_ritardo_mostrato_uguale_alla_differenza_degli_orari(rete, ritardi_misurati):
    # Prima della correzione alla 3172 si leggeva "16:28 -> 16:25 (-2 min)".
    def in_minuti(orario):
        ore, minuti = orario.split(":")
        return int(ore) * 60 + int(minuti)

    controllate = 0
    for fermata in [BUS_VINZAGLIO, "3172", LAURO_ROSSI]:
        partenze = modulo_rete.prossime_partenze(rete, ritardi_misurati, fermata, config.ISTANTE_SIMULATO, quante=20)
        for partenza in partenze:
            if partenza["tempo_reale"]:
                differenza = in_minuti(partenza["prevista"]) - in_minuti(partenza["programmata"])
                assert partenza["ritardo_minuti"] == differenza
                controllate = controllate + 1
    # Senza partenze in tempo reale il test passerebbe senza controllare niente.
    assert controllate > 0


def test_orari_veri_del_percorso(rete, ritardi_misurati):
    percorso = modulo_rete.trova_percorso(rete, BUS_VINZAGLIO, METRO_PORTA_NUOVA)
    orari = modulo_rete.calcola_orari_del_percorso(rete, ritardi_misurati, percorso, config.ISTANTE_SIMULATO)
    adesso = modulo_rete.secondi_dalla_mezzanotte(config.ISTANTE_SIMULATO)
    # Ogni tratto parte quando finisce il precedente, o dopo: si aspetta, non si torna indietro.
    for orario in orari["tratti"]:
        assert orario["partenza"] >= adesso
        assert orario["arrivo"] >= orario["partenza"]
        adesso = orario["arrivo"]
    assert orari["arrivo"] == adesso


def test_nessun_percorso_con_corse_solo_del_mattino(rete, ritardi_misurati):
    # Prima della correzione da Fermi a Sofia si sceglieva un 2 che passa solo dalle 4:13
    # alle 6:17, perché l'attesa media su tutta la giornata sembrava bassa.
    percorso = modulo_rete.trova_percorso(rete, METRO_FERMI, SOFIA_CAPOLINEA)
    orari = modulo_rete.calcola_orari_del_percorso(rete, ritardi_misurati, percorso, config.ISTANTE_SIMULATO)
    assert orari is not None


def test_mai_salire_e_scendere_alla_stessa_fermata(rete):
    # Prima della correzione Dijkstra saliva e scendeva subito per camminare di nuovo.
    for origine, destinazione in [("504", "2820"), ("2269", "7927"), ("166", "8947")]:
        percorso = modulo_rete.trova_percorso(rete, origine, destinazione)
        for tratto in percorso["tratti"]:
            assert len(tratto["fermate"]) >= 2


def test_abbinamento_in_ordine_su_andata_e_ritorno():
    # Tracciato inventato per la prova, in metri: andata verso est sulla riga y=0 in due
    # segmenti, giro, ritorno verso ovest sulla riga y=10. La terza fermata è sul ritorno ma
    # è più vicina all'andata (4 m contro 6 m): il segmento più vicino da solo la metterebbe
    # prima della seconda fermata, l'abbinamento in ordine la mette sul ritorno.
    # L'ordine vale tra segmenti: con l'andata in un solo segmento le due fermate potrebbero
    # stare sullo stesso segmento invertite (taglia_tracciato lo controlla).
    tracciato = modulo_rete.np.array([[0.0, 0.0], [60.0, 0.0], [100.0, 0.0], [100.0, 10.0], [0.0, 10.0]])
    fermate = modulo_rete.np.array([[10.0, 1.0], [90.0, 2.0], [50.0, 4.0]])
    distanze, posizioni = modulo_rete.abbina_fermate_al_tracciato(fermate, tracciato)
    assert list(posizioni) == pytest.approx([1 / 6, 1.75, 3.5])
    assert list(distanze) == pytest.approx([1, 2, 6])


def test_taglio_del_tracciato_e_ripiego():
    # Dati inventati per la prova: una corsa C con tre fermate su un tracciato F di quattro punti.
    orari = modulo_rete.pd.DataFrame({
        "trip_id": ["C", "C", "C"],
        "stop_sequence": [1, 2, 3],
        "posizione": [0, 1, 2],
        "shape_id": ["F", "F", "F"],
    })
    tracciato = {
        "punti": modulo_rete.np.array([[0.0, 0.0], [0.0, 10.0], [10.0, 10.0], [10.0, 0.0]]),
        "posizioni": modulo_rete.np.array([0.5, 1.5, 2.5]),
        "distanze": modulo_rete.np.array([3.0, 80.0, 5.0]),
    }
    rete_di_prova = {"orari": orari, "tracciati": {"F": tracciato}}
    tagliato = modulo_rete.taglia_tracciato(rete_di_prova, "C", 1, 3)
    assert tagliato == [[0.0, 5.0], [0.0, 10.0], [10.0, 10.0], [10.0, 5.0]]
    # La seconda fermata dista 80 m dal tracciato: si ripiega sulle linee dritte.
    assert modulo_rete.taglia_tracciato(rete_di_prova, "C", 1, 2) is None
    rete_senza_tracciato = {"orari": orari, "tracciati": {}}
    assert modulo_rete.taglia_tracciato(rete_senza_tracciato, "C", 1, 3) is None
    # Fermate invertite sullo stesso segmento (il secondo): la discesa risulta prima della salita.
    invertito = dict(tracciato, posizioni=modulo_rete.np.array([1.7, 1.5, 1.2]))
    rete_invertita = {"orari": orari, "tracciati": {"F": invertito}}
    assert modulo_rete.taglia_tracciato(rete_invertita, "C", 1, 3) is None
    # Una corsa con più fermate di quelle abbinate al tracciato: ripiego, non errore.
    corto = dict(tracciato, posizioni=tracciato["posizioni"][:2], distanze=tracciato["distanze"][:2])
    rete_corta = {"orari": orari, "tracciati": {"F": corto}}
    assert modulo_rete.taglia_tracciato(rete_corta, "C", 1, 3) is None


def test_tracciato_vero_del_percorso(rete, ritardi_misurati):
    percorso = modulo_rete.trova_percorso(rete, BUS_VINZAGLIO, METRO_PORTA_NUOVA)
    orari = modulo_rete.calcola_orari_del_percorso(rete, ritardi_misurati, percorso, config.ISTANTE_SIMULATO)
    fermate = rete["fermate"].set_index("stop_id")
    controllati = 0
    for tratto, orario in zip(percorso["tratti"], orari["tratti"]):
        if tratto["tipo"] != "mezzo":
            continue
        punti = modulo_rete.tracciato_del_tratto(rete, tratto, orario["corsa"])
        assert punti is not None
        # Il pezzo disegnato inizia alla fermata di salita e finisce a quella di discesa.
        for punto, codice in [(punti[0], tratto["fermate"][0]), (punti[-1], tratto["fermate"][-1])]:
            distanza = modulo_rete.distanza_in_metri(punto[0], punto[1], fermate.loc[codice, "stop_lat"],
                                                     fermate.loc[codice, "stop_lon"])
            assert distanza <= modulo_rete.DISTANZA_MASSIMA_DAL_TRACCIATO_METRI
        controllati = controllati + 1
    assert controllati > 0


def test_regola_delle_segnalazioni():
    assert modulo_rete.effetto_della_segnalazione("guasto dei mezzi", "4U", "") == ("linea", "4U")
    assert modulo_rete.effetto_della_segnalazione("sciopero", "4U", "3171") == ("linea", "4U")
    assert modulo_rete.effetto_della_segnalazione("lavori", "4U", "3171") == ("fermata", "3171")
    assert modulo_rete.effetto_della_segnalazione("incidente", "4U", "3171") == ("fermata", "3171")
    assert modulo_rete.effetto_della_segnalazione("incidente", "4U", "") == ("linea", "4U")
    assert modulo_rete.effetto_della_segnalazione("altro", "4U", "3171") is None
    assert modulo_rete.controlla_segnalazione("guasto dei mezzi", "", "3171", "") is not None
    assert modulo_rete.controlla_segnalazione("lavori", "4U", "", "") is not None
    assert modulo_rete.controlla_segnalazione("incidente", "", "", "") is not None
    assert modulo_rete.controlla_segnalazione("frana", "4U", "", "") is not None
    assert modulo_rete.controlla_segnalazione("altro", "", "", "Manca l'orario alla pensilina") is None
    # Con "altro" la descrizione è obbligatoria; spazi soli non contano.
    assert modulo_rete.controlla_segnalazione("altro", "", "", "   ") is not None
    assert modulo_rete.controlla_segnalazione("guasto dei mezzi", "4U", "", "") is None


def test_linea_esclusa_cambia_il_percorso(rete):
    # Da Ulivi a Lauro Rossi il percorso più veloce usa il tram 4 (test_tram_4).
    veloce = modulo_rete.trova_percorso(rete, ULIVI, LAURO_ROSSI)
    assert "4U" in [tratto["route_id"] for tratto in veloce["tratti"] if tratto["tipo"] == "mezzo"]
    senza_il_4 = modulo_rete.trova_percorso(rete, ULIVI, LAURO_ROSSI, linee_escluse={"4U"})
    assert senza_il_4 is not None
    assert "4U" not in [tratto["route_id"] for tratto in senza_il_4["tratti"] if tratto["tipo"] == "mezzo"]


def test_fermata_esclusa_non_si_usa_per_salire_o_scendere(rete):
    veloce = modulo_rete.trova_percorso(rete, BUS_VINZAGLIO, METRO_PORTA_NUOVA)
    prima_discesa = veloce["tratti"][0]["fermate"][-1]
    evitata = modulo_rete.trova_percorso(rete, BUS_VINZAGLIO, METRO_PORTA_NUOVA, fermate_segnalate={prima_discesa})
    assert evitata is not None
    for tratto in evitata["tratti"]:
        assert tratto["fermate"][0] != prima_discesa
        assert tratto["fermate"][-1] != prima_discesa


def test_partenza_segnalata_si_raggiunge_a_piedi(rete):
    # Con i lavori proprio alla fermata di partenza si cammina fino a una fermata vicina.
    percorso = modulo_rete.trova_percorso(rete, BUS_VINZAGLIO, METRO_PORTA_NUOVA, fermate_segnalate={BUS_VINZAGLIO})
    assert percorso is not None
    assert percorso["tratti"][0]["tipo"] == "a_piedi"
    for tratto in percorso["tratti"]:
        if tratto["tipo"] == "mezzo":
            assert BUS_VINZAGLIO not in (tratto["fermate"][0], tratto["fermate"][-1])


def test_arrivo_segnalato_si_raggiunge_a_piedi(rete):
    # Con i lavori alla fermata di arrivo si scende a una fermata vicina e si cammina.
    percorso = modulo_rete.trova_percorso(rete, BUS_VINZAGLIO, METRO_PORTA_NUOVA, fermate_segnalate={METRO_PORTA_NUOVA})
    assert percorso is not None
    assert percorso["tratti"][-1]["tipo"] == "a_piedi"
    assert percorso["tratti"][-1]["fermate"][-1] == METRO_PORTA_NUOVA


def test_durata_delle_segnalazioni():
    adesso = 15 * 60 + 50
    assert modulo_rete.fine_prevista("incidente", adesso) == 16 * 60 + 50
    assert modulo_rete.fine_prevista("guasto dei mezzi", adesso) == 17 * 60 + 50
    assert modulo_rete.fine_prevista("lavori", adesso) == modulo_rete.FINE_GIORNATA_MINUTI
    assert modulo_rete.fine_prevista("sciopero", adesso) == modulo_rete.FINE_GIORNATA_MINUTI
    assert modulo_rete.fine_prevista("altro", adesso) is None
    assert modulo_rete.minuti_in_orario(16 * 60 + 50) == "16:50"
    assert modulo_rete.minuti_in_orario(modulo_rete.FINE_GIORNATA_MINUTI) == "fine giornata"
    assert modulo_rete.controlla_orario_di_fine("17:30", adesso) == (17 * 60 + 30, None)
    # Prima o uguale all'orologio simulato, o non un orario: rifiutato.
    # "24:00" è la fine giornata, scelta anche a mano.
    assert modulo_rete.controlla_orario_di_fine("24:00", adesso) == (modulo_rete.FINE_GIORNATA_MINUTI, None)
    for orario in ["15:00", "15:50", "25:00", "24:30", "17:61", "17", "ab:cd", "", "²:30", "17:³", "١٧:٣٠"]:
        minuti, errore = modulo_rete.controlla_orario_di_fine(orario, adesso)
        assert minuti is None and errore is not None
