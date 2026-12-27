"""
RegRadar - Schritt 1: Inventar der Schwyzer Gesetzsammlung (SRSZ)
Version 2: folgt auch Links auf Detailseiten und gibt eine Diagnose aus.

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
HEADERS = {"User-Agent": "Mozilla/5.0 (RegRadar-Inventar/0.2; privates Forschungsprojekt)"}
PAUSE_SEK = 1.0
ALT_JAHRE = 30
KLEIN_PARAGRAPHEN = 5

NR_RE = re.compile(r"\b(\d{3}\.\d{3}(?:\.\d+)?)\b")
DATUM_RE = re.compile(r"vom\s+(\d{1,2})\.\s*([A-Za-zäöüÄÖÜ]+)\s+(\d{4})")
MONATE = {m: i + 1 for i, m in enumerate(
    ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli",
     "August", "September", "Oktober", "November", "Dezember"])}


def erlass_datum(text):
    m = DATUM_RE.search(text or "")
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


def pdf_link_auf_seite(session, url):
    html = session.get(url, headers=HEADERS, timeout=30).text
    soup = BeautifulSoup(html, "html.parser")
    for a in soup.find_all("a", href=True):
        if ".pdf" in a["href"].lower():
            return urljoin(url, a["href"])
    return ""


def erlasse_aus_uebersicht(session):
    r = session.get(START_URL, headers=HEADERS, timeout=30)
    html = r.text
    DEBUG_DIR.mkdir(parents=True, exist_ok=True)
    (DEBUG_DIR / "uebersicht.html").write_text(html, encoding="utf-8")
    soup = BeautifulSoup(html, "html.parser")
    links = soup.find_all("a", href=True)
    print(f"Übersicht: HTTP {r.status_code}, {len(html)} Zeichen, {len(links)} Links")

    gefunden = {}
    for a in links:
        href = a["href"]
        text = " ".join(a.get_text(" ").split())
        m = NR_RE.search(text) or NR_RE.search(href.split("/")[-1].replace("_", "."))
        if not m:
            continue
        nr = m.group(1)
        umgebung = " ".join(a.parent.get_text(" ").split()) if a.parent else text
        titel = text if len(text) > 12 else umgebung
        titel = NR_RE.sub("", titel, count=1).strip(" -–")
        gefunden.setdefault(nr, {"srsz_nr": nr, "titel": titel,
                                 "link": urljoin(START_URL, href)})

    print(f"{len(gefunden)} Links mit SRSZ-Nummer gefunden")
    if not gefunden:
        print("Kommt die Nummer im HTML überhaupt vor?",
              "ja" if "140.610" in html else "nein")
        print("Beispiele der gefundenen Links:")
        for a in links[:40]:
            print("  ", " ".join(a.get_text(" ").split())[:60], "->", a["href"][:100])
        return []

    for e in gefunden.values():
        if ".pdf" in e["link"].lower():
            e["pdf_url"] = e["link"]
        else:
            try:
                e["pdf_url"] = pdf_link_auf_seite(session, e["link"])
            except Exception:
                e["pdf_url"] = ""
            time.sleep(PAUSE_SEK)
    ohne = [e["srsz_nr"] for e in gefunden.values() if not e["pdf_url"]]
    if ohne:
        print(f"{len(ohne)} Erlasse ohne PDF-Link, z. B.: {ohne[:5]}")
    return [e for e in gefunden.values() if e["pdf_url"]]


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
    print(f"{len(erlasse)} Erlasse mit PDF-Link")
    if not erlasse:
        print("Abbruch: keine Erlasse gefunden. Bitte diese Ausgabe an Copilot senden.")
        return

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

    if not zeilen:
        print("Keine PDFs verarbeitet. Fehler:", fehler[:5])
        return
    OUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    with OUT_CSV.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(zeilen[0].keys()), delimiter=";")
        w.writeheader(); w.writerows(zeilen)

    print("\n--- Kontrolle ---")
    print(f"Erlasse im Inventar: {len(zeilen)} | Fehler: {len(fehler)}")
    for feld in ["erlassdatum", "stand_pdf", "paragraphen"]:
        print(f"Ohne {feld}: {sum(1 for z in zeilen if not z[feld])}")
    print(f"Markiert alt: {sum(1 for z in zeilen if z['flag_alt'])}")
    print(f"Markiert klein: {sum(1 for z in zeilen if z['flag_klein'])}")
    for nr, msg in fehler[:10]:
        print("Fehler:", nr, msg)
    print(f"\nGespeichert: {OUT_CSV}")


if __name__ == "__main__":
    main()
