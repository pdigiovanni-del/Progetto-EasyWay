from datetime import datetime, timedelta, timezone

# Orologio simulato: la demo si ferma all'istante della fotografia dei feed real-time,
# così orari, ritardi e avvisi raccontano lo stesso momento.
# A dicembre Torino è all'ora solare, cioè UTC+1.
# Fotografia dei feed scaricata il 3/12/2026 alle 10:16 (orario nell'intestazione dei feed).
ORA_ITALIANA = timezone(timedelta(hours=1))
ISTANTE_SIMULATO = datetime(2026, 12, 3, 10, 16, tzinfo=ORA_ITALIANA)
DATA_SIMULATA = ISTANTE_SIMULATO.date()

# Modello locale con Ollama. Sulla CPU la prima chiamata carica il modello
# e dura circa un minuto, le altre pochi secondi: il limite di attesa ne tiene conto.
MODELLO_AI = "Jadio/Qwen3_4b_instruct_q4km"
INDIRIZZO_OLLAMA = "http://127.0.0.1:11434"
SECONDI_MASSIMI_MODELLO = 120
