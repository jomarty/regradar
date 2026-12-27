"""
RegRadar - Schritt 1: Inventar der Schwyzer Gesetzsammlung (SRSZ)

Liest die Übersichtsseite der SRSZ, lädt alle verlinkten Erlass-PDFs
und erstellt daraus eine Inventartabelle (CSV).

Aufruf:   python regradar_inventar.py
Benötigt: pip install requests beautifulsoup4 pypdf

Hinweis: Der Aufbau der Webseite und der PDFs ist noch nicht geprüft.
Das Skript gibt deshalb am Ende eine Kontrolle aus. Bitte Ergebnis
stichprobenweise prüfen.
"""
import csv, hashlib, re, time
from datetime import date
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
from pypdf import PdfReader

START_URL = "https://www.sz.ch/kanton/gesetze/systematische-gesetzsammlung.html/8756-8757-10021-11689"
RAW_DIR = Path("data/raw/sz")
OUT_CSV = Path("data/inventar_sz.csv")
HEADERS = {"User-Agent": "RegRadar-Inventar/0.1 (privates Forschungsprojekt)"}
PAUSE_SEK = 1.0          # schonender Abruf
ALT_JAHRE = 30           # Schwellenwert «alt»
KLEIN_PARAGRAPHEN = 5    # Schwellenwert «klein»

NR_RE = re.compile(r"\b(\d{3}\.\d{3}(?:\.\d+)?)\b")
DATUM_RE = re.compile(r"vom\s+(\d{1,2})\.\s*([A-Za-zäöüÄÖÜ]+)\s+(\d{4})")
MONATE = {m: i + 1 for i, m in enumerate(
    ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli",
     "August", "September", "Oktober", "November", "Dezember"])}


def erlass_datum(text):
    m = DATUM_RE.search(text)
    if not m or m.group(2) not in MONATE:
        return ""
    return date(int(m.group(3)), MONATE[m.group(2)], int(m.group(1))).isoformat()


def typ(titel):
    t = titel.lower()
    for stichwort, wert in [("vereinbarung", "Vereinbarung"), ("konkordat", "Vereinbarung"),
                            ("verfassung", "Verfassung"), ("regierungsratsbeschluss", "RRB"),
                            ("kantonsratsbeschluss", "KRB"), ("verordnung", "Verordnung"),
                            ("reglement", "Reglement"), ("gesetz", "Gesetz")]:
        if stichwort in t:
            return wert
    return "Anderes"


def erlasse_aus_uebersicht(session):
    html = session.get(START_URL, headers=HEADERS, timeout=30).text
    soup = BeautifulSoup(html, "html.parser")
    gefunden = {}
    for a in soup.find_all("a", href=True):
        href = a["href"]
        text = " ".join(a.get_text(" ").split())
        if not href.lower().endswith(".pdf"):
            continue
        # Nummer aus Linktext oder Dateiname (z. B. 140_610.pdf)
        m = NR_RE.search(text) or NR_RE.search(href.split("/")[-1].replace("_", "."))
        if not m:
            continue
        nr = m.group(1)
        # Titel: Linktext, sonst Text des umgebenden Elements
        umgebung = " ".join(a.parent.get_text(" ").split()) if a.parent else text
        titel = text if len(text) > 12 else umgebung
        titel = NR_RE.sub("", titel, count=1).strip(" -–")
        gefunden.setdefault(nr, {"srsz_nr": nr, "titel": titel,
                                 "pdf_url": urljoin(START_URL, href)})
    return list(gefunden.values())


def pdf_kennzahlen(pfad):
    reader = PdfReader(str(pfad))
    text = "\n".join((p.extract_text() or "") for p in reader.pages)
    paragraphen = set(re.findall(r"^\s*§\s*(\d+[a-z]?)", text, re.M))
    stand = re.search(r"Stand[^\d]{0,20}(\d{1,2}\.\s*\d{1,2}\.\s*\d{4})", text)
    return {
        "seiten": len(reader.pages),
        "woerter": len(text.split()),
        "paragraphen": len(paragraphen),
        "stand_pdf": stand.group(1).replace(" ", "") if stand else "",
        "erste_zeilen": " ".join(text.split()[:40]),
    }


def main():
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    s = requests.Session()
    erlasse = erlasse_aus_uebersicht(s)
    print(f"{len(erlasse)} Erlasse mit PDF-Link gefunden")

    zeilen, fehler = [], []
    for i, e in enumerate(sorted(erlasse, key=lambda x: x["srsz_nr"]), 1):
        pfad = RAW_DIR / f"{e['srsz_nr']}.pdf"
        try:
            r = s.get(e["pdf_url"], headers=HEADERS, timeout=60)
            r.raise_for_status()
            pfad.write_bytes(r.content)
            k = pdf_kennzahlen(pfad)
        except Exception as ex:
            fehler.append((e["srsz_nr"], str(ex)))
            continue
        datum = erlass_datum(e["titel"]) or erlass_datum(k["erste_zeilen"])
        alter = date.today().year - int(datum[:4]) if datum else ""
        zeilen.append({
            "srsz_nr": e["srsz_nr"], "titel": e["titel"], "typ": typ(e["titel"]),
            "erlassdatum": datum, "alter_jahre": alter,
            "stand_pdf": k["stand_pdf"], "seiten": k["seiten"],
            "paragraphen": k["paragraphen"], "woerter": k["woerter"],
            "flag_alt": "x" if alter != "" and alter >= ALT_JAHRE else "",
            "flag_klein": "x" if k["paragraphen"] and k["paragraphen"] <= KLEIN_PARAGRAPHEN else "",
            "sha256": hashlib.sha256(pfad.read_bytes()).hexdigest(),
            "pdf_url": e["pdf_url"], "abgerufen": date.today().isoformat(),
        })
        print(f"[{i}/{len(erlasse)}] {e['srsz_nr']}")
        time.sleep(PAUSE_SEK)

    OUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    with OUT_CSV.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(zeilen[0].keys()), delimiter=";")
        w.writeheader(); w.writerows(zeilen)

    # Kontrolle
    print("\n--- Kontrolle ---")
    print(f"Erlasse im Inventar: {len(zeilen)} | Fehler: {len(fehler)}")
    for feld in ["erlassdatum", "stand_pdf", "paragraphen"]:
        leer = sum(1 for z in zeilen if not z[feld])
        print(f"Ohne {feld}: {leer}")
    print(f"Markiert alt (>= {ALT_JAHRE} J.): {sum(1 for z in zeilen if z['flag_alt'])}")
    print(f"Markiert klein (<= {KLEIN_PARAGRAPHEN} §): {sum(1 for z in zeilen if z['flag_klein'])}")
    for nr, msg in fehler[:10]:
        print("Fehler:", nr, msg)
    print(f"\nGespeichert: {OUT_CSV}")


if __name__ == "__main__":
    main()
