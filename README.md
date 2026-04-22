# Anki-Generator – Neuroanatomie LMU München
Kurs 7M0211 · Seminar Anatomie/Neuroanatomie · SoSe 2026

Generiert Anki-Lernkarten aus dem Lernzielkatalog per Claude API.

---

## Setup

### 1. Python-Umgebung
```bash
cd anki-generator
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. API-Key setzen (macOS)

**Für die aktuelle Terminal-Session:**
```bash
export ANTHROPIC_API_KEY='sk-ant-...'
```

**Dauerhaft (empfohlen) – in `~/.zshrc` eintragen:**
```bash
echo 'export ANTHROPIC_API_KEY="sk-ant-..."' >> ~/.zshrc
source ~/.zshrc
```

API-Key erhältst du unter: https://console.anthropic.com/

---

## Verwendung

### Erster Durchlauf (nur PDF)
```bash
python generator.py --pdf lernziele.pdf --kurstag 2
```

### Mit Seminarmitschriften (nach dem Seminar)
```bash
python generator.py --pdf lernziele.pdf --kurstag 2 \
  --notizen "Intumescentia cervicalis C4-T1 wichtig für Plexus brachialis. \
  Laminae Rexed I-X: I=Schmerzafferenzen, V=breite Dynamik..."
```

### Export nach Review
```bash
python generator.py --export --kurstag 2
```

---

## Workflow

```
1. generator.py --pdf --kurstag N
        ↓
2. Browser öffnet Vorschau (vorschau_ktN.html)
        ↓
3. Karten reviewen, unerwünschte deaktivieren
        ↓
4. "Auswahl speichern" klicken  →  karten_ktN.json wird aktualisiert
        ↓
5. Ctrl+C  →  Server beenden
        ↓
6. generator.py --export --kurstag N
        ↓
7. anki_ktN.tsv importieren
```

---

## Anki-Import

1. Anki öffnen
2. **Datei → Importieren** → `anki_output/anki_ktN.tsv` auswählen
3. Einstellungen:
   - **Trennzeichen:** Tab (wird automatisch erkannt via `#separator:tab`)
   - **Notiztyp:** Basic (wird automatisch erkannt via `#notetype:Basic`)
   - **Deck:** wird automatisch aus `#deck:...` in der Datei gesetzt
4. **Importieren** klicken

Das Deck wird automatisch angelegt, z.B.:
`Neuroanatomie::Kurstag2::Rueckenmark`

---

## Ausgabedateien

Alle Dateien landen in `./anki_output/`:

| Datei | Beschreibung |
|-------|-------------|
| `karten_ktN.json` | Generierte Karten (editierbar, `keep: false` zum Deaktivieren) |
| `vorschau_ktN.html` | Browser-Vorschau mit Checkboxen |
| `anki_ktN.tsv` | Import-Datei für Anki |

---

## Manuelle JSON-Bearbeitung

Du kannst `karten_ktN.json` direkt bearbeiten:
- `"keep": false` → Karte wird beim Export übersprungen
- Antworten anpassen
- Tags ergänzen (z.B. `"wichtig"`, `"klausur"`)

```json
[
  {
    "front": "Welche Segmente bilden die Intumescentia cervicalis?",
    "back": "• C4 – T1\n• Enthält Motoneurone für obere Extremität\n• Plexus brachialis entspringt hier",
    "tags": ["neuroanatomie", "kurstag2", "rueckenmark"],
    "keep": true
  }
]
```

---

## Kosten

Pro Kurstag ca. **$0.01–0.05** (Claude Sonnet, ~2k–8k Input-Tokens).
