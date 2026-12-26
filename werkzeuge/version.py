#!/usr/bin/env python3
"""Versionsnummer und Änderungsliste aus den zusammengeführten Änderungen, ohne GitHub Actions.

  version.py [REPO]                  Trockenlauf: zeigt die nächste Nummer und die Liste, schreibt nichts
  version.py [REPO] --schreiben      trägt beides im Arbeitsbaum ein (kein Commit, kein Tag, kein Netz)
  version.py --pruefen REPO [REPO…]  meldet je Repo, was fehlt

Liest dieselben Dateien wie release-please: .release-please-manifest.json (Nummer) und release-please-config.json
(Abschnitte, extra-files). Geschrieben wird nur in Repos mit Manifest; alle anderen haben einen eigenen Weg oder keinen.

Eine Zeile je zusammengeführtem PR, Text ist der PR-Titel. feat hebt die mittlere Stelle, alles andere Wirksame die letzte,
ein Bruch (`feat!:`, `BREAKING CHANGE:`) die erste (vor 1.0 die mittlere). chore, docs, test, ci, build und style allein
ergeben keine Version. Jeder Abschnitt nennt seinen Stand, der nächste Lauf zählt genau ab dort weiter.

Exit: 0 in Ordnung · 1 es fehlt etwas (nur --pruefen) · 2 Fehler, nichts geschrieben
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys

MANIFEST, CONFIG, LISTE = ".release-please-manifest.json", "release-please-config.json", "CHANGELOG.md"
STANDARD = [("feat", "Neu"), ("fix", "Behoben"), ("security", "Sicherheit"), ("perf", "Schneller"), ("refactor", "Umbau"),
            ("docs", "Dokumentation")]
OHNE_VERSION = {"chore", "docs", "test", "ci", "build", "style"}
BRUCH, REST = "Bricht Bestehendes", "Weitere Änderungen"
SEMVER = re.compile(r"(\d+)\.(\d+)\.(\d+)")
TITEL = re.compile(r"([a-z]+)(?:\(([^)]*)\))?(!)?:\s+(.+)")
KOPF = re.compile(r"^## .*$", re.M)
KOPF_NUMMER = re.compile(r"^## \[?v?(\d+\.\d+\.\d+)(?![\w.])", re.M)
VON_HAND = re.compile(r"^## \[?(Unveröffentlicht|Unreleased)\b", re.M | re.I)
MARKE = "x-release-please-version"
# Grobe Erkennung, nur für einen Hinweis: kein Umlaut, kein häufiges deutsches Wort, mindestens drei klein geschriebene Wörter.
DEUTSCH = re.compile(r"[äöüßÄÖÜ]|\b(der|die|das|den|dem|des|ein|eine|einen|und|oder|mit|ohne|für|von|vom|zu|zum|zur|im|in|am|"
                     r"an|auf|aus|bei|nach|vor|nur|nicht|nie|noch|mehr|kein|keine|ist|sind|wird|als|wie|je|bis|statt|wieder)\b")


class Fehler(Exception):
    pass


def git(repo, *args):
    lauf = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, encoding="utf-8")
    if lauf.returncode:
        raise Fehler(f"git {args[0]}: {lauf.stderr.strip() or 'fehlgeschlagen'}")
    return lauf.stdout


def git_ja(repo, *args):
    return subprocess.run(["git", "-C", repo, *args], capture_output=True).returncode == 0


def datei(repo, name, ref=None):
    """Inhalt aus dem Arbeitsbaum oder aus einem Git-Stand, None wenn es die Datei nicht gibt."""
    if ref:
        return git(repo, "show", f"{ref}:{name}") if git_ja(repo, "cat-file", "-e", f"{ref}:{name}") else None
    pfad = os.path.join(repo, name)
    # Alles Geschriebene wird vorher hier gelesen: Ein Verweis (Datei oder Ordner) führt nie aus dem Repo hinaus.
    if os.path.realpath(pfad) != os.path.join(os.path.realpath(repo), os.path.normpath(name)):
        raise Fehler(f"{name} ist ein Verweis oder liegt außerhalb des Repos")
    if not os.path.isfile(pfad):
        return None
    with open(pfad, encoding="utf-8", newline="") as f:
        return f.read()


def als_json(text, name):
    try:
        wert = json.loads(text)
    except ValueError as e:
        raise Fehler(f"{name} ist kein gültiges JSON: {e}") from None
    if not isinstance(wert, dict):
        raise Fehler(f"{name}: Objekt erwartet")
    return wert


def manifest_nummer(text):
    nummer = als_json(text, MANIFEST).get(".")
    if not isinstance(nummer, str) or not SEMVER.fullmatch(nummer):
        raise Fehler(f"{MANIFEST}: unter \".\" steht keine Nummer der Form X.Y.Z")
    return nummer


# --- Geschichte lesen ---------------------------------------------------------------------------------------------------

def protokoll(repo, *args):
    felder = git(repo, "log", "-z", "--format=%H%x00%P%x00%s%x00%b", *args).split("\0")
    return [tuple(felder[i:i + 4]) for i in range(0, len(felder) - 3, 4)]


def deute(titel, typen):
    """(typ, bereich, bruch, text). Unbekannte Wörter vor dem Doppelpunkt gehören zum Text („Auth: …“)."""
    m = TITEL.match(titel)
    if m and m[1] in typen:
        return m[1], m[2] or "", bool(m[3]), m[4]
    return "", "", False, titel


def stufe(typ, bruch):
    return 3 if bruch else 2 if typ == "feat" else 0 if typ in OHNE_VERSION else 1


def eintraege(repo, von, bis, typen):
    ergebnis = []
    for sha, eltern, betreff, text in protokoll(repo, "--first-parent", f"{von}..{bis}"):
        eltern, pr = eltern.split(), None
        if len(eltern) > 1:
            innen = protokoll(repo, "--no-merges", f"{eltern[0]}..{sha}")
            m, titel = re.match(r"Merge pull request #(\d+) ", betreff), text.strip().split("\n")[0].strip()
            if not (m and titel):   # von Hand zusammengeführt: jede Änderung einzeln, sonst ginge sie verloren
                gruppen = [(s, None, t, b, []) for s, _, t, b in innen]
            else:
                gruppen = [(sha, m[1], titel, text, [(t, b) for _, _, t, b in innen])]
        else:
            m = re.search(r"\s*\(#(\d+)\)$", betreff)
            zeilen = [(z[2:], "") for z in text.split("\n") if z.startswith("* ")]   # Commits eines Squash-PRs
            gruppen = [(sha, m and m[1], betreff[:m.start()] if m else betreff, text, zeilen)]
        for sha_, pr, titel, rumpf, innen in gruppen:
            typ, bereich, bruch, satz = deute(titel, typen)
            gedeutet = [deute(t, typen) for t, _ in innen]
            bruch = bruch or any(g[2] for g in gedeutet) or any(
                re.search(r"^BREAKING[ -]CHANGE:", b, re.M) for b in [rumpf] + [b for _, b in innen])
            if not typ:   # Titel ohne Typ: der wirksamste Commit des PRs entscheidet
                typ = max((g[0] for g in gedeutet if g[0]), key=lambda t: stufe(t, False), default="")
            ergebnis.append({"typ": typ, "bereich": bereich, "text": satz, "pr": pr and int(pr), "commit": sha_,
                             "bruch": bruch, "stufe": stufe(typ, bruch)})
    return ergebnis


def ganz(repo):
    if git(repo, "rev-parse", "--is-shallow-repository").strip() == "true":
        raise Fehler("unvollständiger Klon (shallow), Änderungen würden fehlen: erst git fetch --unshallow")


def hauptstand(repo):
    """Gemeinsamer Stand mit dem Hauptzweig. Eigene Commits eines Zweigs zählen nicht: Beim Squash gäbe es sie nicht mehr."""
    ganz(repo)
    if "origin" not in git(repo, "remote").split():
        return git(repo, "rev-parse", "HEAD").strip()
    for ref in ("origin/HEAD", "origin/main", "origin/master"):
        if git_ja(repo, "rev-parse", "-q", "--verify", f"{ref}^{{commit}}"):
            return git(repo, "merge-base", "HEAD", ref).strip()
    raise Fehler("Hauptzweig von origin unbekannt: erst git fetch origin")


def abschnitt(liste, nummer):
    """Text des Abschnitts einer Nummer in der Änderungsliste, sonst leer."""
    for m in KOPF_NUMMER.finditer(liste):
        if m[1] == nummer:
            ende = KOPF.search(liste, m.end())
            return liste[m.start():ende.start() if ende else len(liste)]
    return ""


def letzter_stand(repo, haupt, nummer, liste):
    m = re.search(r"^Stand: `([0-9a-f]{7,40})`", abschnitt(liste, nummer), re.M)
    if m:
        if not git_ja(repo, "merge-base", "--is-ancestor", m[1], haupt):
            raise Fehler(f"Stand {m[1]} von {nummer} liegt nicht auf dem Hauptzweig: Klon veraltet oder Geschichte umgeschrieben")
        return git(repo, "rev-parse", m[1]).strip()
    # Noch kein Abschnitt dieses Werkzeugs: ab dem Commit, der die Nummer zuletzt gesetzt hat.
    sha = git(repo, "log", "-1", "--first-parent", "--format=%H", haupt, "--", MANIFEST).strip()
    if not sha:
        raise Fehler(f"{MANIFEST} liegt noch nicht auf dem Hauptzweig")
    return sha


# --- Rechnen und Schreiben ----------------------------------------------------------------------------------------------

def naechste(alt, hoch, config):
    a, b, c = map(int, SEMVER.fullmatch(alt).groups())
    if hoch == 3 and a == 0 and config.get("bump-minor-pre-major", True):
        hoch = 2
    return {0: alt, 1: f"{a}.{b}.{c + 1}", 2: f"{a}.{b + 1}.0", 3: f"{a + 1}.0.0"}[hoch]


def abschnitte(config):
    """[(typ, Überschrift)] der sichtbaren Typen und alle bekannten Typen."""
    eigene = config.get("changelog-sections")
    paare = [(s["type"], s["section"]) for s in eigene if not s.get("hidden")] if eigene else STANDARD
    return paare, {t for t, _ in paare} | OHNE_VERSION | {"feat", "fix", "perf", "refactor", "revert"}


def netzadresse(repo):
    try:
        m = re.search(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?$", git(repo, "remote", "get-url", "origin").strip())
    except Fehler:
        return None
    return m and f"https://github.com/{m[1]}"


def klartext(titel):
    """PR-Titel als reiner Text: keine Verweise, Bilder oder HTML-Stellen. Einfache `Code-Stellen` bleiben lesbar."""
    teile = [titel] if "``" in titel or "\\" in titel else re.split(r"(`[^`]+`)", titel)
    return "".join(t if i % 2 else re.sub(r"([\\`<\[\]])", r"\\\1", t) for i, t in enumerate(teile))


def als_markdown(neu, alt, datum, stand, alle, paare, adresse):
    titel = dict(paare)
    gruppen = {}
    for e in alle:
        kopf = BRUCH if e["bruch"] else titel.get(e["typ"]) or (REST if e["stufe"] else None)
        if kopf:
            gruppen.setdefault(kopf, []).append(e)
    intern = len(alle) - sum(map(len, gruppen.values()))
    zeilen = [f"## {neu} ({datum})", "",
              f"Stand: `{stand[:12]}` · {len(alle)} {'Änderung' if len(alle) == 1 else 'Änderungen'} seit {alt}"
              + (f", davon {intern} intern (Pflege, Prüfungen) und nicht einzeln genannt" if intern else ""), ""]
    for kopf in dict.fromkeys([BRUCH, *(k for _, k in paare), REST]):
        if kopf in gruppen:
            zeilen += [f"### {kopf}", ""]
            for e in sorted(gruppen[kopf], key=lambda e: (not e["bereich"], e["bereich"].lower())):
                ort, pfad = (f"#{e['pr']}", f"pull/{e['pr']}") if e["pr"] else (e["commit"][:7], f"commit/{e['commit']}")
                zeilen.append("* " + (f"**{klartext(e['bereich'])}:** " if e["bereich"] else "") + klartext(e["text"])
                              + (f" ([{ort}]({adresse}/{pfad}))" if adresse else f" ({ort})"))
            zeilen.append("")
    return "\n".join(zeilen) + "\n", intern


def extra_dateien(config):
    """[(Pfad, ist_json)] der Dateien, in denen das Programm seine eigene Nummer führt."""
    ergebnis = []
    for e in config.get("packages", {}).get(".", {}).get("extra-files", []):
        if isinstance(e, str):
            ergebnis.append((e, False))
        elif e.get("type") == "generic":
            ergebnis.append((e["path"], False))
        elif e.get("type") == "json" and e.get("jsonpath") == "$.version":
            ergebnis.append((e["path"], True))
        else:
            raise Fehler(f"{CONFIG}: extra-files kennt hier nur einfache Pfade und json mit $.version")
        if os.path.normpath(ergebnis[-1][0]).lower().split(os.sep)[0] in ("", "..", ".git"):
            raise Fehler(f"{CONFIG}: {ergebnis[-1][0]} liegt außerhalb des Repos")
    return ergebnis


def programmnummer(pfad, ist_json, text, neu=None):
    """(Nummer in der Datei, Text mit neuer Nummer)."""
    if text is None:
        raise Fehler(f"{pfad} fehlt, steht aber in {CONFIG}")
    if ist_json:
        # Nur die oberste Ebene: der erste Schlüssel "version", geprüft am gelesenen Wert.
        m = re.search(r'("version"\s*:\s*")([^"]*)(")', text)
        if not m or als_json(text, pfad).get("version") != m[2]:
            raise Fehler(f"{pfad}: \"version\" nicht eindeutig gefunden")
        ort = m.span(2)
    else:
        # Genau eine Zeile mit Marke, oder die Datei besteht nur aus der Nummer (version.txt).
        marken = [z for z in re.finditer(r"^.*$", text, re.M) if MARKE in z[0] or SEMVER.fullmatch(text.strip()) and z[0]]
        m = SEMVER.search(marken[0][0]) if len(marken) == 1 else None
        if not m:
            raise Fehler(f"{pfad}: genau eine Zeile mit Nummer und {MARKE} erwartet")
        ort = (marken[0].start() + m.start(), marken[0].start() + m.end())
    return text[slice(*ort)], text[:ort[0]] + (neu or "") + text[ort[1]:]


def sperrdatei(repo, alt, neu):
    """Cargo.lock nennt die Nummer jeder eigenen Kiste; ohne Nachziehen scheitert cargo --locked."""
    text = datei(repo, "Cargo.lock")
    if text is None:
        return {}
    for pfad in git(repo, "ls-files", "--", "Cargo.toml", "*/Cargo.toml").splitlines():
        kiste = datei(repo, pfad) or ""
        name = re.search(r'^\[package\][^\[]*?^name\s*=\s*"([^"]+)"', kiste, re.M | re.S)
        if name and (pfad == "Cargo.toml" or re.search(r"^version\.workspace\s*=\s*true", kiste, re.M)):
            text, n = re.subn(rf'(^name = "{re.escape(name[1])}"\nversion = "){re.escape(alt)}(")', rf"\g<1>{neu}\2", text,
                              flags=re.M)
            if n != 1:
                raise Fehler(f"Cargo.lock: {name[1]} {alt} nicht eindeutig gefunden")
    return {"Cargo.lock": text}


def lauf(repo, schreiben=False, nummer=None, datum=None):
    manifest = datei(repo, MANIFEST)
    if manifest is None:
        raise Fehler(f"kein {MANIFEST}: Dieses Repo ist nicht für das Werkzeug eingerichtet")
    alt = manifest_nummer(manifest)
    config = als_json(datei(repo, CONFIG) or "{}", CONFIG)
    liste = datei(repo, LISTE) or "# Changelog\n"
    if VON_HAND.search(liste):
        raise Fehler(f"{LISTE} hat einen Abschnitt „Unveröffentlicht“ und wird von Hand gepflegt")
    paare, typen = abschnitte(config)
    haupt = hauptstand(repo)
    seit = letzter_stand(repo, haupt, alt, liste)
    alle = eintraege(repo, seit, haupt, typen)
    neu = naechste(alt, max((e["stufe"] for e in alle), default=0), config)
    if nummer:
        if not SEMVER.fullmatch(nummer) or [int(x) for x in nummer.split(".")] <= [int(x) for x in alt.split(".")]:
            raise Fehler(f"--nummer {nummer}: Form X.Y.Z und größer als {alt} erwartet")
        neu = nummer
    antwort = {"repo": os.path.basename(os.path.abspath(repo)), "alt": alt, "neu": neu, "faellig": neu != alt, "seit": seit,
               "stand": haupt, "anzahl": len(alle), "intern": 0, "eintraege": alle, "liste": "", "hinweise": [],
               "dateien": [], "geschrieben": False}
    if neu == alt:
        return antwort
    if abschnitt(liste, neu):
        raise Fehler(f"{LISTE} hat schon einen Abschnitt {neu}, das Manifest steht auf {alt}")
    text, antwort["intern"] = als_markdown(neu, alt, datum or datetime.date.today().isoformat(), haupt, alle, paare,
                                           netzadresse(repo))
    antwort["liste"] = text
    antwort["hinweise"] = [f"klingt englisch, vor dem Zusammenführen übersetzen: {e['text']}" for e in alle
                           if klartext(e["text"]) in text and not DEUTSCH.search(e["text"])
                           and len(re.findall(r"(?<![\w-])[a-z]{3,}(?![\w-])", e["text"])) >= 3]
    erster = KOPF.search(liste)
    ort = erster.start() if erster else len(liste)
    neue = {MANIFEST: re.sub(r'("\."\s*:\s*")[^"]*', rf"\g<1>{neu}", manifest, count=1),
            LISTE: liste[:ort] + ("" if liste[:ort].endswith("\n\n") else "\n") + text + liste[ort:]}
    for pfad, ist_json in extra_dateien(config):
        vorher, neue[pfad] = programmnummer(pfad, ist_json, datei(repo, pfad), neu)
        if pfad == "Cargo.toml":
            neue.update(sperrdatei(repo, vorher, neu))
    antwort["dateien"] = list(neue)
    if schreiben:
        if git(repo, "status", "--porcelain", "--", *neue).strip():
            raise Fehler("ungesicherte Änderungen in " + ", ".join(neue) + ": erst sichern oder verwerfen")
        for pfad, inhalt in neue.items():
            with open(os.path.join(repo, pfad), "w", encoding="utf-8", newline="") as f:
                f.write(inhalt)
        antwort["geschrieben"] = True
    return antwort


# --- Prüfen -------------------------------------------------------------------------------------------------------------

def pruefe(repo, ref):
    """Was fehlt diesem Repo? Liest nur den Git-Stand, nie den Arbeitsbaum."""
    fehlt, nummer, quelle, offen, eigene = [], None, None, None, {}
    name = os.path.basename(os.path.abspath(repo))
    try:
        ref = git(repo, "rev-parse", "--verify", f"{ref}^{{commit}}").strip()
        for quelle, muster in ((MANIFEST, None), ("VERSION", r"\s*v?(\d+\.\d+\.\d+\S*)\s*$"), ("package.json", None),
                               ("Cargo.toml", r'(?s).*?^\[(?:workspace\.)?package\][^\[]*?^version\s*=\s*"([^"]+)"'),
                               ("project.yml", r'(?s).*?^\s*MARKETING_VERSION:\s*"?(\d+(?:\.\d+)+)')):
            text = datei(repo, quelle, ref)
            if text is None:
                continue
            if muster:
                m = re.match(muster, text, re.M)
                nummer = m and m[1]
            else:
                nummer = manifest_nummer(text) if quelle == MANIFEST else als_json(text, quelle).get("version")
            if nummer and nummer != "0.0.0":
                break
            nummer = None
        # Im Wurzelordner oder als Datei der Oberfläche; Listen mitgelieferter fremder Bausteine zählen nicht.
        listen = [p for p in git(repo, "-c", "core.quotepath=off", "ls-tree", "-r", "--name-only", ref).splitlines()
                  if re.fullmatch(r"changelog(\.(md|txt))?|(?!vendor/|.*node_modules/)(.*/)?changelog\.(ts|json)", p, re.I)]
        liste = min(listen, key=lambda p: (p.count("/"), p), default=None)
        if not nummer:
            quelle = None
            fehlt.append("keine Versionsnummer")
        if not liste:
            fehlt.append("keine Änderungsliste")
        elif nummer and liste.lower().endswith(".md"):
            oben = KOPF_NUMMER.search(datei(repo, liste, ref))
            if not oben:
                fehlt.append(f"{liste} hat keinen Eintrag mit Nummer")
            elif oben[1] != nummer:
                fehlt.append(f"{liste} endet bei {oben[1]}, die Nummer ist {nummer}")
        if quelle == MANIFEST:
            ganz(repo)
            config = als_json(datei(repo, CONFIG, ref) or "{}", CONFIG)
            for pfad, ist_json in extra_dateien(config):
                eigene[pfad] = programmnummer(pfad, ist_json, datei(repo, pfad, ref))[0]
                if eigene[pfad] != nummer:
                    fehlt.append(f"{pfad} nennt {eigene[pfad]}, die Nummer ist {nummer}")
            seit = letzter_stand(repo, ref, nummer, datei(repo, LISTE, ref) or "")
            offen = sum(1 for e in eintraege(repo, seit, ref, abschnitte(config)[1]) if e["stufe"])
    except Fehler as e:
        fehlt.append(str(e))
        liste = None
    return {"repo": name, "nummer": nummer, "quelle": quelle, "liste": liste, "offen": offen, "fehlt": fehlt}


def main(argv=None):
    p = argparse.ArgumentParser(prog="version.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("repos", nargs="*", default=["."], metavar="REPO")
    p.add_argument("--schreiben", action="store_true", help="Nummer und Liste eintragen; ohne diese Angabe nur anzeigen")
    p.add_argument("--nummer", help="Nummer selbst bestimmen, z. B. 1.0.0")
    p.add_argument("--pruefen", action="store_true", help="melden, was fehlt (Exit 1)")
    p.add_argument("--stand", default="HEAD", help="Git-Stand für --pruefen, z. B. origin/main (Standard: HEAD)")
    p.add_argument("--json", action="store_true", help="maschinenlesbare Ausgabe")
    a = p.parse_args(argv)
    if a.pruefen and (a.schreiben or a.nummer):
        p.error("--pruefen schreibt nie")
    if not a.pruefen and len(a.repos) != 1:
        p.error("Mehrere Repos nur mit --pruefen")
    if a.pruefen:
        alle = [pruefe(r, a.stand) for r in a.repos]
        if a.json:
            print(json.dumps(alle, ensure_ascii=False, indent=1))
        else:
            for e in alle:
                offen = f" · {e['offen']} Änderungen warten auf eine Version" if e["offen"] else ""
                print(f"{'FEHLT' if e['fehlt'] else 'ok   '} {e['repo']}: {e['nummer'] or '–'}"
                      f"{' aus ' + e['quelle'] if e['quelle'] else ''}{offen}"
                      + "".join(f"\n        - {f}" for f in e["fehlt"]))
        return 1 if any(e["fehlt"] for e in alle) else 0
    try:
        e = lauf(a.repos[0], a.schreiben, a.nummer)
    except Fehler as f:
        print(json.dumps({"fehler": str(f)}, ensure_ascii=False) if a.json else f"version.py: {f}",
              file=sys.stdout if a.json else sys.stderr)
        return 2
    if a.json:
        print(json.dumps(e, ensure_ascii=False, indent=1))
    elif not e["faellig"]:
        print(f"{e['repo']} bleibt bei {e['alt']}: {e['anzahl']} Änderungen seither, keine braucht eine Version.")
    else:
        print(f"{e['repo']}: {e['alt']} → {e['neu']} ({'geschrieben' if e['geschrieben'] else 'Trockenlauf, nichts geschrieben'}:"
              f" {', '.join(e['dateien'])})\n\n{e['liste']}" + "".join(f"Hinweis: {h}\n" for h in e["hinweise"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
