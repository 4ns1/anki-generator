#!/usr/bin/env python3
"""
Anki-Lernkarten-Generator für Neuroanatomie (LMU München, 7M0211)
Kurs: Seminar Anatomie/Neuroanatomie, Sommersemester 2026
"""

import argparse
import json
import os
import re
import socket
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pdfplumber
import anthropic

OUTPUT_DIR = Path("./anki_output")

SYSTEM_PROMPT = """Du bist ein erfahrener Neuroanatomie-Dozent an der LMU München (Lehrstuhl \
Zellbiologie – Anatomie III). Du erstellst Anki-Lernkarten für einen \
Medizinstudenten im 2. Semester zur Vorbereitung auf eine mündliche Prüfung.

Die mündliche Prüfung testet:
- Verständnis von Strukturen und deren Funktionen
- Aufzählungen (z.B. Kerngebiete, Bahnsysteme, Qualitäten)
- Klinische Fälle und deren anatomische Grundlage

Regeln für die Karten:
- Fragen sind kurz und präzise (1 Satz, direkt)
- Antworten sind kompakt strukturiert, Bullet Points mit \\n• getrennt
- Fachbegriffe immer auf Latein/Griechisch (z.B. "Intumescentia cervicalis" \
  nicht "Halsverdickung")
- Keine Karten zu histologischen Präparatecodes (z.B. "1-004-rueckenmark-he")
- Klinische Bezüge als EIGENE Karten, Tag "klinik" hinzufügen
- So viele Karten wie sinnvoll – lieber mehr als zu wenig
- Keine redundanten Karten
- Wenn Seminarmitschriften vorhanden: priorisiere was der Dozent betont hat

Ausgabe NUR als valides JSON-Array, kein Text davor oder danach:
[
  {
    "front": "Frage",
    "back": "Antwort mit\\n• Bullet Points",
    "tags": ["neuroanatomie", "kurstag2", "rueckenmark"],
    "keep": true
  }
]"""


# ---------------------------------------------------------------------------
# PDF PARSING
# ---------------------------------------------------------------------------

def extract_pdf_chunks(pdf_path: Path) -> dict:
    """
    Extrahiert Text aus PDF und chunked nach Kurstagen.
    Returns: dict {kurstag_nr: (titel, text)}
    """
    if not pdf_path.exists():
        _die(f"PDF nicht gefunden: {pdf_path}")

    print(f"Lese PDF: {pdf_path}")
    full_text = ""
    try:
        with pdfplumber.open(pdf_path) as pdf:
            for page in pdf.pages:
                text = page.extract_text()
                if text:
                    full_text += text + "\n"
    except Exception as e:
        _die(f"Fehler beim Lesen des PDFs: {e}")

    if not full_text.strip():
        _die("PDF enthält keinen extrahierbaren Text.")

    # Chunk nach Kurstag-Überschriften
    # Matcht: "Kurstag 1", "Kurstag 2 und 3", "Kurstag 4-5" etc.
    pattern = r'(Kurstag\s+\d+(?:\s*(?:und|&|-)\s*\d+)?[^\n]*)'
    parts = re.split(pattern, full_text, flags=re.IGNORECASE)

    chunks = {}
    i = 1
    while i < len(parts) - 1:
        header = parts[i].strip()
        content = parts[i + 1] if i + 1 < len(parts) else ""
        num_match = re.search(r'Kurstag\s+(\d+)', header, re.IGNORECASE)
        if num_match:
            kt_num = int(num_match.group(1))
            chunks[kt_num] = (header, content.strip())
        i += 2

    if not chunks:
        # Fallback: kein Kurstag-Muster – gesamten Text als Kurstag 0 anbieten
        chunks[0] = ("Gesamtes Dokument", full_text.strip())
        print("  Warnung: Keine Kurstag-Überschriften gefunden. Verwende gesamten PDF-Text.")
    else:
        print(f"  → {len(chunks)} Kurstage gefunden: {sorted(chunks.keys())}")

    return chunks


# ---------------------------------------------------------------------------
# CLAUDE API
# ---------------------------------------------------------------------------

def call_claude_api(lernziel_text: str, kurstag_nr: int,
                    kurstag_titel: str, notizen: str = None) -> list:
    """Ruft Claude API auf und gibt Karten-Liste zurück."""
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        _die(
            "ANTHROPIC_API_KEY nicht gesetzt.\n"
            "  Setze ihn mit: export ANTHROPIC_API_KEY='sk-ant-...'"
        )

    client = anthropic.Anthropic(api_key=api_key)

    user_message = (
        f"Erstelle Anki-Lernkarten für {kurstag_titel}.\n\n"
        f"## Lernzielkatalog:\n{lernziel_text}"
    )
    if notizen:
        user_message += f"\n\n## Seminarmitschriften (vom Dozenten betont):\n{notizen}"

    print(f"\nRufe Claude API auf für Kurstag {kurstag_nr}...")
    print("  Warte auf Antwort", end="", flush=True)

    try:
        response = client.messages.create(
            model="claude-sonnet-4-5",
            max_tokens=8192,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": user_message}],
        )
        print(" ✓")
    except anthropic.AuthenticationError:
        print()
        _die("API-Key ungültig. Prüfe ANTHROPIC_API_KEY.")
    except anthropic.RateLimitError:
        print()
        _die("API Rate Limit erreicht. Bitte kurz warten und erneut versuchen.")
    except anthropic.APIConnectionError:
        print()
        _die("Keine Verbindung zur API. Internetverbindung prüfen.")
    except Exception as e:
        print()
        _die(f"Unerwarteter API-Fehler: {e}")

    raw = response.content[0].text.strip()

    # JSON-Array robust aus Antwort extrahieren
    json_match = re.search(r'\[.*\]', raw, re.DOTALL)
    if not json_match:
        _die(
            "API-Antwort enthält kein valides JSON-Array.\n"
            f"  Erste 500 Zeichen der Antwort:\n  {raw[:500]}"
        )

    try:
        karten = json.loads(json_match.group())
    except json.JSONDecodeError as e:
        _die(f"JSON-Parsefehler: {e}\n  Rohtext: {json_match.group()[:300]}")

    # Sicherstellen dass alle Karten "keep": true haben
    for k in karten:
        k.setdefault("keep", True)

    print(f"  → {len(karten)} Karten generiert.")
    return karten


# ---------------------------------------------------------------------------
# JSON / TSV I/O
# ---------------------------------------------------------------------------

def save_json(karten: list, kurstag_nr: int) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUTPUT_DIR / f"karten_kt{kurstag_nr}.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(karten, f, ensure_ascii=False, indent=2)
    print(f"JSON gespeichert: {path}")
    return path


def export_tsv(kurstag_nr: int):
    """Exportiert alle Karten mit keep=true als Anki-TSV."""
    json_path = OUTPUT_DIR / f"karten_kt{kurstag_nr}.json"
    if not json_path.exists():
        _die(
            f"JSON nicht gefunden: {json_path}\n"
            "  Führe zuerst die Generierung aus: python generator.py --pdf ... --kurstag ..."
        )

    with open(json_path, "r", encoding="utf-8") as f:
        karten = json.load(f)

    kept = [k for k in karten if k.get("keep", True)]

    if not kept:
        print("Keine Karten zum Exportieren (alle deaktiviert).")
        return

    # Deck-Namen aus Tags ableiten
    deck_name = _derive_deck_name_from_cards(kept, kurstag_nr)

    tsv_path = OUTPUT_DIR / f"anki_kt{kurstag_nr}.tsv"
    with open(tsv_path, "w", encoding="utf-8") as f:
        f.write(f"#deck:{deck_name}\n")
        f.write("#separator:tab\n")
        f.write("#html:true\n")
        f.write("#notetype:Basic\n")
        for karte in kept:
            front = _escape_tsv(karte.get("front", ""))
            back = _escape_tsv_back(karte.get("back", ""))
            tags = " ".join(karte.get("tags", []))
            f.write(f"{front}\t{back}\t{tags}\n")

    print(f"\n✓ Export abgeschlossen!")
    print(f"  {len(kept)} von {len(karten)} Karten exportiert")
    print(f"  Deck: {deck_name}")
    print(f"  Datei: {tsv_path}")
    print()
    print("Anki-Import:")
    print(f"  1. Datei → Importieren → {tsv_path.name} auswählen")
    print("  2. Trennzeichen: Tab (wird automatisch erkannt)")
    print("  3. Felder: Vorderseite | Rückseite | Tags")


def _derive_deck_name_from_cards(karten: list, kurstag_nr: int) -> str:
    """Leitet Deck-Namen aus den Tags der Karten ab."""
    thema = None
    for karte in karten:
        for tag in karte.get("tags", []):
            # Tags wie "rueckenmark", "meningen", "basalganglien"
            if not tag.startswith("kurstag") and tag != "neuroanatomie" and tag != "klinik":
                thema = tag.capitalize()
                break
        if thema:
            break
    if thema:
        return f"Neuroanatomie::Kurstag{kurstag_nr}::{thema}"
    return f"Neuroanatomie::Kurstag{kurstag_nr}"


def _escape_tsv(text: str) -> str:
    """Bereinigt Text für TSV-Felder (kein Tab, kein Zeilenumbruch)."""
    return text.replace("\t", " ").replace("\r\n", " ").replace("\n", " ")


def _escape_tsv_back(text: str) -> str:
    """Konvertiert Bullet-Point-Antworten in HTML für Anki."""
    # Ersetze \n• durch <br>•
    text = text.replace("\t", " ")
    text = text.replace("\n•", "<br>&bull;")
    text = text.replace("\n", "<br>")
    return text


# ---------------------------------------------------------------------------
# HTML PREVIEW
# ---------------------------------------------------------------------------

def generate_html_preview(karten: list, kurstag_nr: int, kurstag_titel: str) -> Path:
    """Generiert eine interaktive HTML-Vorschau."""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    html_path = OUTPUT_DIR / f"vorschau_kt{kurstag_nr}.html"
    json_filename = f"karten_kt{kurstag_nr}.json"

    cards_html = _render_cards_html(karten)
    karten_json = json.dumps(karten, ensure_ascii=False)

    html = f"""<!DOCTYPE html>
<html lang="de">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Anki Vorschau – {kurstag_titel}</title>
  <style>
    *, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
      background: #f0f2f5;
      color: #1a1a2e;
      min-height: 100vh;
      padding: 28px 20px 60px;
    }}
    header {{
      max-width: 820px;
      margin: 0 auto 20px;
    }}
    h1 {{ font-size: 1.35rem; font-weight: 700; color: #111; }}
    .subtitle {{ color: #666; font-size: 0.88rem; margin-top: 4px; }}
    .toolbar {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 10px;
      max-width: 820px;
      margin: 0 auto 22px;
      padding: 13px 16px;
      background: #fff;
      border-radius: 10px;
      box-shadow: 0 1px 4px rgba(0,0,0,.09);
    }}
    .btn {{
      padding: 7px 16px;
      border: none;
      border-radius: 7px;
      font-size: 0.875rem;
      font-weight: 500;
      cursor: pointer;
      transition: background .15s, opacity .15s;
      white-space: nowrap;
    }}
    .btn:disabled {{ opacity: .6; cursor: default; }}
    .btn-primary {{ background: #2563eb; color: #fff; }}
    .btn-primary:hover:not(:disabled) {{ background: #1d4ed8; }}
    .btn-ghost {{ background: #f1f3f5; color: #444; }}
    .btn-ghost:hover {{ background: #e2e5e8; }}
    .counter {{
      margin-left: auto;
      font-size: 0.85rem;
      color: #555;
      font-weight: 500;
    }}
    #save-status {{ font-size: 0.83rem; font-weight: 500; color: #16a34a; }}
    .cards-container {{
      display: flex;
      flex-direction: column;
      gap: 14px;
      max-width: 820px;
      margin: 0 auto;
    }}
    .card {{
      background: #fff;
      border-radius: 10px;
      padding: 16px 20px;
      box-shadow: 0 1px 3px rgba(0,0,0,.07);
      border-left: 4px solid #3b82f6;
      transition: opacity .2s;
    }}
    .card.klinik {{ border-left-color: #ef4444; background: #fffafa; }}
    .card.deselected {{ opacity: .38; }}
    .card-header {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      margin-bottom: 12px;
      gap: 10px;
    }}
    .cb-label {{
      display: flex;
      align-items: center;
      gap: 7px;
      cursor: pointer;
      flex-shrink: 0;
    }}
    .cb-label input {{ width: 15px; height: 15px; cursor: pointer; accent-color: #2563eb; }}
    .cb-text {{ font-size: 0.82rem; color: #666; }}
    .tags {{ display: flex; flex-wrap: wrap; gap: 5px; }}
    .tag {{
      padding: 2px 8px;
      border-radius: 4px;
      font-size: 0.72rem;
      font-weight: 600;
      letter-spacing: .02em;
      background: #e8edf5;
      color: #3b5080;
    }}
    .tag.klinik-tag {{ background: #fee2e2; color: #b91c1c; }}
    .section-label {{
      font-size: 0.68rem;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: .06em;
      color: #9ca3af;
      margin-bottom: 5px;
    }}
    .card-front .content {{
      font-size: 0.97rem;
      font-weight: 600;
      line-height: 1.55;
    }}
    hr.divider {{ border: none; border-top: 1px solid #f0f0f0; margin: 12px 0; }}
    .card-back .content {{
      font-size: 0.89rem;
      line-height: 1.75;
      color: #374151;
      white-space: pre-line;
    }}
  </style>
</head>
<body>
  <header>
    <h1>Anki Vorschau – {kurstag_titel}</h1>
    <p class="subtitle">{len(karten)} Karten generiert &middot; Deaktiviere Karten, die du nicht importieren möchtest</p>
  </header>

  <div class="toolbar">
    <button class="btn btn-primary" id="saveBtn" onclick="saveSelection()">Auswahl speichern</button>
    <button class="btn btn-ghost" onclick="selectAll(true)">Alle auswählen</button>
    <button class="btn btn-ghost" onclick="selectAll(false)">Alle abwählen</button>
    <span class="counter" id="counter">–</span>
    <span id="save-status"></span>
  </div>

  <div class="cards-container">
    {cards_html}
  </div>

  <script>
    const JSON_FILE = '{json_filename}';
    let cardData = {karten_json};

    function updateCounter() {{
      const kept = cardData.filter(c => c.keep !== false).length;
      document.getElementById('counter').textContent = kept + '\u202f/\u202f' + cardData.length + ' ausgewählt';
    }}

    function updateKeep(i, val) {{
      cardData[i].keep = val;
      document.getElementById('card-' + i).classList.toggle('deselected', !val);
      updateCounter();
    }}

    function selectAll(val) {{
      cardData.forEach((_, i) => {{
        cardData[i].keep = val;
        document.getElementById('cb-' + i).checked = val;
        document.getElementById('card-' + i).classList.toggle('deselected', !val);
      }});
      updateCounter();
    }}

    async function saveSelection() {{
      const btn = document.getElementById('saveBtn');
      const status = document.getElementById('save-status');
      btn.disabled = true;
      btn.textContent = 'Speichert…';
      status.textContent = '';

      try {{
        const res = await fetch('/save-json', {{
          method: 'POST',
          headers: {{'Content-Type': 'application/json'}},
          body: JSON.stringify({{filename: JSON_FILE, data: cardData}})
        }});
        if (!res.ok) throw new Error('HTTP ' + res.status);
        status.style.color = '#16a34a';
        status.textContent = '✓ Gespeichert';
      }} catch(e) {{
        // Fallback: JSON-Download
        const blob = new Blob([JSON.stringify(cardData, null, 2)], {{type: 'application/json'}});
        const a = Object.assign(document.createElement('a'), {{
          href: URL.createObjectURL(blob),
          download: JSON_FILE
        }});
        a.click();
        status.style.color = '#d97706';
        status.textContent = '⬇ JSON heruntergeladen – ersetze Datei in anki_output/';
      }}

      btn.disabled = false;
      btn.textContent = 'Auswahl speichern';
      setTimeout(() => status.textContent = '', 5000);
    }}

    updateCounter();
  </script>
</body>
</html>"""

    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html)

    print(f"HTML-Vorschau gespeichert: {html_path}")
    return html_path


def _render_cards_html(karten: list) -> str:
    """Rendert alle Karten als HTML-Strings."""
    out = []
    for i, k in enumerate(karten):
        is_klinik = "klinik" in k.get("tags", [])
        card_class = "card klinik" if is_klinik else "card"
        if not k.get("keep", True):
            card_class += " deselected"
        checked = "checked" if k.get("keep", True) else ""

        tags_html = "".join(
            f'<span class="tag{"klinik-tag" if t == "klinik" else ""}">{t}</span>'
            for t in k.get("tags", [])
        )

        back_html = (
            k.get("back", "")
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
        )

        out.append(f"""    <div class="{card_class}" id="card-{i}">
      <div class="card-header">
        <label class="cb-label">
          <input type="checkbox" id="cb-{i}" {checked} onchange="updateKeep({i}, this.checked)">
          <span class="cb-text">Behalten</span>
        </label>
        <div class="tags">{tags_html}</div>
      </div>
      <div class="card-front">
        <div class="section-label">Frage</div>
        <div class="content">{k.get("front", "")}</div>
      </div>
      <hr class="divider">
      <div class="card-back">
        <div class="section-label">Antwort</div>
        <div class="content">{back_html}</div>
      </div>
    </div>""")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# LOCAL PREVIEW SERVER
# ---------------------------------------------------------------------------

def _find_free_port(start: int = 8765) -> int:
    """Findet einen freien TCP-Port ab start."""
    for port in range(start, start + 20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("", port))
                return port
            except OSError:
                continue
    return start  # Fallback – Server wird dann mit Fehler starten


def start_preview_server(kurstag_nr: int):
    """Startet einen lokalen HTTP-Server mit /save-json Endpoint."""
    html_filename = f"vorschau_kt{kurstag_nr}.html"
    port = _find_free_port()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.lstrip("/") or html_filename
            file_path = OUTPUT_DIR / path
            if not file_path.exists() or not file_path.is_file():
                self.send_response(404)
                self.end_headers()
                return
            mime = "text/html; charset=utf-8" if path.endswith(".html") else "application/octet-stream"
            data = file_path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            if self.path != "/save-json":
                self.send_response(404)
                self.end_headers()
                return
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length)
            try:
                payload = json.loads(body)
                fname = payload.get("filename", "")
                # Sicherheitscheck: nur eigene Karten-JSONs erlaubt
                if not re.fullmatch(r"karten_kt\d+\.json", fname):
                    self.send_response(400)
                    self.end_headers()
                    return
                data = payload.get("data", [])
                save_path = OUTPUT_DIR / fname
                with open(save_path, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
                print(f"\n  JSON aktualisiert: {save_path}")
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"OK")
            except Exception as e:
                print(f"\n  Fehler beim Speichern: {e}")
                self.send_response(500)
                self.end_headers()

        def log_message(self, fmt, *args):
            pass  # HTTP-Logs unterdrücken

    url = f"http://localhost:{port}/{html_filename}"
    print(f"\nVorschau-Server läuft: {url}")
    print("→ Reviewe die Karten im Browser, dann 'Auswahl speichern' klicken.")
    print("→ Danach: python generator.py --export --kurstag {}\n".format(kurstag_nr))
    print("Beende mit Ctrl+C\n")

    webbrowser.open(url)

    try:
        with HTTPServer(("", port), Handler) as httpd:
            httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nServer beendet.")


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------

def _die(msg: str):
    print(f"Fehler: {msg}", file=sys.stderr)
    sys.exit(1)


# ---------------------------------------------------------------------------
# MAIN
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        prog="generator.py",
        description="Anki-Lernkarten-Generator – Neuroanatomie LMU München 7M0211",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""Beispiele:
  # Erster Durchlauf (nur PDF):
  python generator.py --pdf lernziele.pdf --kurstag 2

  # Mit Seminarmitschriften:
  python generator.py --pdf lernziele.pdf --kurstag 2 --notizen "Wichtig: Laminae nach Rexed..."

  # Export nach Review:
  python generator.py --export --kurstag 2
""",
    )
    parser.add_argument("--pdf", type=Path, metavar="DATEI",
                        help="Pfad zur Lernzielkatalog-PDF")
    parser.add_argument("--kurstag", type=int, required=True, metavar="N",
                        help="Kurstag-Nummer (z.B. 2)")
    parser.add_argument("--notizen", type=str, metavar="TEXT",
                        help="Seminarmitschriften als Plaintext")
    parser.add_argument("--export", action="store_true",
                        help="TSV-Export (nach manuellem Review der JSON)")

    args = parser.parse_args()

    # ── EXPORT-MODUS ──────────────────────────────────────────────────────
    if args.export:
        export_tsv(args.kurstag)
        return

    # ── GENERIERUNGS-MODUS ────────────────────────────────────────────────
    if not args.pdf:
        parser.error("--pdf ist erforderlich (außer bei --export)")

    chunks = extract_pdf_chunks(args.pdf)

    if args.kurstag not in chunks:
        available = sorted(chunks.keys())
        _die(
            f"Kurstag {args.kurstag} nicht im PDF gefunden.\n"
            f"  Verfügbare Kurstage: {available}"
        )

    kurstag_titel, kurstag_text = chunks[args.kurstag]
    print(f"\nVerarbeite: {kurstag_titel}")
    print(f"  Textlänge: {len(kurstag_text):,} Zeichen")

    karten = call_claude_api(kurstag_text, args.kurstag, kurstag_titel, args.notizen)
    save_json(karten, args.kurstag)
    generate_html_preview(karten, args.kurstag, kurstag_titel)
    start_preview_server(args.kurstag)


if __name__ == "__main__":
    main()
