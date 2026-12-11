"""Consumi dichiarati dal provider, senza stime ricavate dal testo generato."""

KEYS = ("prompt_tokens", "completion_tokens", "total_tokens")


# Valida i contatori del provider; il totale è la somma esatta di input e output, quando presenti.
def normalize_usage(value):
    if not isinstance(value, dict):
        return None
    measured = {key: value[key] for key in KEYS if type(value.get(key)) is int and value[key] >= 0}
    if "prompt_tokens" in measured and "completion_tokens" in measured:
        measured["total_tokens"] = measured["prompt_tokens"] + measured["completion_tokens"]
    return measured or None


# Somma le iterazioni dell'harness solo per i contatori disponibili in tutti i passaggi.
# Un dato mancante non diventa zero e non invalida gli altri contatori misurati.
def add_usage(previous, current):
    previous, current = normalize_usage(previous), normalize_usage(current)
    if previous is None or current is None:
        return None
    return {key: previous[key] + current[key] for key in KEYS if key in previous and key in current} or None
