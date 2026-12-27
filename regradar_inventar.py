"""
RegRadar - Schritt 1: Inventar der Schwyzer Gesetzsammlung (SRSZ)
Version 4: wie Version 3, zusätzlich Gliederung nach römischen Ziffern
(Beschlüsse) und Erkennung ungegliederter Texte (z. B. Bullen, Verträge).

Aufruf:   python regradar_inventar.py
Benötigt: requests, beautifulsoup4, pypdf (siehe requirements.txt)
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
DEBUG_DIR = Path("data/debug")
HEADERS = {"User-Agent": "Mozilla/5.0 (RegRadar-Inventar/0.4; privates Forschungsprojekt)"}
PAUSE_SEK = 1.0
ALT_JAHRE = 30            # Erlassdatum mindestens so alt
NIE_REVIDIERT_JAHRE = 20  # Stand mindestens so alt
KLEIN_BESTIMMUNGEN = 5
KLEIN_WOERTER = 800       # für ungegliederte Texte

NR_RE = re.compile(r"^\s*(\d{3}\.\d{3}(?:\.\d+)?)\s*$")
DATUM_RE = re.compile(r"[Vv]om\s+(\d{1,2})\.\s*([A-Za-zäöüÄÖÜ]+)\s+(\d{4})")
STAND_RE = re.compile(r"SRSZ\s+(\d{1,2})\.(\d{1,2})\.(\d{4})")
MONATE = {m: i + 1 for i, m in enumerate(
    ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli",
     "August", "September", "Oktober", "November", "Dezember"])}


def datum_aus_text(text):
    m = DATUM_RE.search(text or "")
    if not m or m.group(2) not in MONATE:
        return ""
    return date(int(m.group(3)), MONATE[m.group(2)], int(m.group(1))).isoformat()


def typ(titel):
    t = titel.lower()
    for stichwort, wert in [("vereinbarung", "Vereinbarung"), ("konkordat", "Vereinbarung"),
                            ("übereinkunft", "Vereinbarung"), ("verfassung", "Verfassung"),
                            ("regierungsratsbeschluss", "RRB"), ("kantonsratsbeschluss", "KRB"),
                            ("verordnung", "Verordnung"), ("reglement", "Reglement"),
                            ("tarif", "Tarif"), ("gesetz", "Gesetz")]:
        if stichwort in t:
            return wert
    return "Anderes"


def erlasse_aus_uebersicht(html):
    """Liest die Tabellen der Übersicht: Zeile = Nummer-Link | 'Titel, vom Datum'."""
    soup = BeautifulSoup(html, "html.parser")
    erlasse, rubrik = {}, ""
    for tr in soup.find_all("tr"):
        tds = tr.find_all("td")
        if len(tds) < 2:
            continue
        a = tds[0].find("a", href=True)
        text_links = " ".join(tds[0].get_text(" ").split())
        text_rechts = " ".join(tds[1].get_text(" ").split())
        if a is None or ".pdf" not in a["href"].lower():
            # Rubrikzeile (z. B. «40 Planungs- und Baurecht»)
            if text_rechts and text_links.isdigit():
                rubrik = f"{text_links} {text_rechts}"
            continue
        m = NR_RE.match(a.get_text())
        if not m:
            continue
        nr = m.group(1)
        titel = re.sub(r",?\s*vom\s+\d{1,2}\.\s*\S+\s+\d{4}\s*$", "", text_rechts).strip()
        erlasse.setdefault(nr, {
            "srsz_nr": nr, "titel": titel, "rubrik": rubrik,
            "erlassdatum": datum_aus_text(text_rechts),
            "pdf_url": urljoin(START_URL, a["href"]),
        })
    return list(erlasse.values())


def pdf_kennzahlen(pfad):
    reader = PdfReader(str(pfad))
    text = "\n".join((p.extract_text() or "") for p in reader.pages)
    paragraphen = set(re.findall(r"^\s*§\s*(\d+[a-z]?)\b", text, re.M))
    artikel = set(re.findall(r"^\s*Art\.\s*(\d+[a-z]?)\b", text, re.M))
    ziffern = set(re.findall(r"(?:^|\s)\**\s*([IVX]{1,5})\.\**\s", text, re.M))
    zaehlung = {"§": len(paragraphen), "Art.": len(artikel), "Ziffern": len(ziffern)}
    gliederung = max(zaehlung, key=zaehlung.get)
    if zaehlung[gliederung] == 0:
        gliederung = "keine"
    stand = STAND_RE.search(text)
    vom = re.search(r"\((Vom[^)]*)\)", text)
    return {
        "seiten": len(reader.pages),
        "woerter": len(text.split()),
        "bestimmungen": zaehlung.get(gliederung, 0),
        "gliederung": gliederung,
        "stand": date(int(stand.group(3)), int(stand.group(2)), int(stand.group(1))).isoformat() if stand else "",
        "datum_pdf": datum_aus_text(vom.group(1)) if vom else "",
    }


def jahre_seit(iso):
    return date.today().year - int(iso[:4]) if iso else ""


def main():
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    DEBUG_DIR.mkdir(parents=True, exist_ok=True)
    s = requests.Session()
    r = s.get(START_URL, headers=HEADERS, timeout=30)
    (DEBUG_DIR / "uebersicht.html").write_text(r.text, encoding="utf-8")
    erlasse = erlasse_aus_uebersicht(r.text)
    print(f"Übersicht: HTTP {r.status_code}, {len(erlasse)} Erlasse gefunden")
    if not erlasse:
        print("Abbruch: keine Erlasse gefunden. Bitte diese Ausgabe an Copilot senden.")
        return

    zeilen, fehler = [], []
    for i, e in enumerate(sorted(erlasse, key=lambda x: x["srsz_nr"]), 1):
        pfad = RAW_DIR / f"{e['srsz_nr']}.pdf"
        try:
            resp = s.get(e["pdf_url"], headers=HEADERS, timeout=60)
            resp.raise_for_status()
            pfad.write_bytes(resp.content)
            k = pdf_kennzahlen(pfad)
        except Exception as ex:
            fehler.append((e["srsz_nr"], str(ex)))
            continue
        datum = e["erlassdatum"] or k["datum_pdf"]
        alter, stand_alter = jahre_seit(datum), jahre_seit(k["stand"])
        zeilen.append({
            "srsz_nr": e["srsz_nr"], "titel": e["titel"], "typ": typ(e["titel"]),
            "rubrik": e["rubrik"], "erlassdatum": datum, "alter_jahre": alter,
            "stand": k["stand"], "jahre_seit_stand": stand_alter,
            "seiten": k["seiten"], "bestimmungen": k["bestimmungen"],
            "gliederung": k["gliederung"], "woerter": k["woerter"],
            "flag_alt": "x" if alter != "" and alter >= ALT_JAHRE else "",
            "flag_nie_revidiert": "x" if stand_alter != "" and stand_alter >= NIE_REVIDIERT_JAHRE else "",
            "flag_klein": "x" if (0 < k["bestimmungen"] <= KLEIN_BESTIMMUNGEN
                                 or k["woerter"] < KLEIN_WOERTER) else "",
            "sha256": hashlib.sha256(pfad.read_bytes()).hexdigest(),
            "pdf_url": e["pdf_url"], "abgerufen": date.today().isoformat(),
        })
        print(f"[{i}/{len(erlasse)}] {e['srsz_nr']}")
        time.sleep(PAUSE_SEK)

    if not zeilen:
        print("Keine PDFs verarbeitet. Fehler:", fehler[:5])
        return
    OUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    with OUT_CSV.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(zeilen[0].keys()), delimiter=";")
        w.writeheader(); w.writerows(zeilen)

    print("\n--- Kontrolle ---")
    print(f"Erlasse im Inventar: {len(zeilen)} | Fehler: {len(fehler)}")
    for feld in ["titel", "erlassdatum", "stand"]:
        print(f"Ohne {feld}: {sum(1 for z in zeilen if not z[feld])}")
    for g in ["§", "Art.", "Ziffern", "keine"]:
        print(f"Gliederung {g}: {sum(1 for z in zeilen if z['gliederung'] == g)}")
    for flag in ["flag_alt", "flag_nie_revidiert", "flag_klein"]:
        print(f"Markiert {flag[5:]}: {sum(1 for z in zeilen if z[flag])}")
    for nr, msg in fehler[:10]:
        print("Fehler:", nr, msg)
    print(f"\nGespeichert: {OUT_CSV}")


if __name__ == "__main__":
    main()
