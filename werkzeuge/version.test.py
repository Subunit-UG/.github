#!/usr/bin/env python3
"""Prüfungen für version.py an echten Wegwerf-Repos. Aufruf: python3 werkzeuge/version.test.py"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

WERKZEUG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "version.py")
UMGEBUNG = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "PYTHONDONTWRITEBYTECODE": "1",
            **{f"GIT_{r}_{f}": w for r in ("AUTHOR", "COMMITTER") for f, w in (("NAME", "Test"), ("EMAIL", "test@example.org"))}}
CONFIG = {"bump-minor-pre-major": True, "packages": {".": {}}, "changelog-sections": [
    {"type": "feat", "section": "Neu"}, {"type": "fix", "section": "Behoben"},
    {"type": "docs", "section": "Dokumentation"}, {"type": "chore", "section": "Pflege", "hidden": True}]}
ALTE_LISTE = "# Changelog\n\n## [0.2.0](https://example.org) (2026-01-01)\n\n\n### Neu\n\n* alt\n\n## Änderungen\n\nFußtext.\n"


class Fall(unittest.TestCase):
    def setUp(self):
        ordner = tempfile.TemporaryDirectory()
        self.addCleanup(ordner.cleanup)
        self.repo = os.path.join(ordner.name, "probe")
        os.mkdir(self.repo)
        self.git("init", "-q", "-b", "main")
        self.anlegen()

    def anlegen(self, nummer="0.2.0", config=CONFIG, liste=ALTE_LISTE, **dateien):
        self.datei(".release-please-manifest.json", json.dumps({".": nummer}) + "\n")
        self.datei("release-please-config.json", json.dumps(config))
        self.datei("CHANGELOG.md", liste)
        for name, inhalt in dateien.items():
            self.datei(name, inhalt)
        self.commit("chore: Anfang")

    def git(self, *args):
        return subprocess.run(["git", "-C", self.repo, *args], check=True, capture_output=True, text=True, env=UMGEBUNG).stdout

    def datei(self, name, inhalt=None):
        pfad = os.path.join(self.repo, name)
        if inhalt is None:
            with open(pfad, encoding="utf-8") as f:
                return f.read()
        os.makedirs(os.path.dirname(pfad), exist_ok=True)
        with open(pfad, "w", encoding="utf-8") as f:
            f.write(inhalt)

    def commit(self, *text):
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", *[a for t in text for a in ("-m", t)])
        return self.git("rev-parse", "HEAD").strip()

    def pr(self, nr, titel, *commits):
        """PR wie bei GitHub mit Merge-Commit: Der Titel steht im Rumpf."""
        self.git("switch", "-q", "-c", f"zweig-{nr}")
        for c in commits:
            self.commit(c)
        self.git("switch", "-q", "main")
        self.git("merge", "-q", "--no-ff", f"zweig-{nr}", "-m", f"Merge pull request #{nr} from firma/zweig-{nr}", "-m", titel)

    def ruf(self, *args, code=0):
        lauf = subprocess.run([sys.executable, WERKZEUG, *(args if "--pruefen" in args else (self.repo, *args)), "--json"],
                              capture_output=True, text=True, env=UMGEBUNG)
        self.assertEqual(lauf.returncode, code, lauf.stdout + lauf.stderr)
        return json.loads(lauf.stdout)

    def fehler(self, text, *args):
        self.assertIn(text, self.ruf(*args, code=2)["fehler"])

    def pruefe(self, code=0):
        return self.ruf("--pruefen", self.repo, code=code)[0]


class Nummer(Fall):
    def test_stufen(self):
        for betreff, neu in (("docs: Anleitung", "0.2.0"), ("fix: Absturz", "0.2.1"), ("feat: Suche", "0.3.0"),
                             ("fix: noch einer", "0.3.0"), ("feat!: neuer Vertrag", "0.3.0")):
            self.commit(betreff)
            self.assertEqual(self.ruf()["neu"], neu, betreff)

    def test_bruch_ab_eins(self):
        self.anlegen(nummer="1.4.2")
        self.commit("fix: Feld heißt anders", "BREAKING CHANGE: altes Feld entfällt")
        e = self.ruf()
        self.assertEqual(e["neu"], "2.0.0")
        self.assertIn("### Bricht Bestehendes\n\n* Feld heißt anders", e["liste"])

    def test_nichts_faellig(self):
        self.commit("chore: Aufräumen (#4)")
        e = self.ruf("--schreiben")
        self.assertEqual((e["faellig"], e["geschrieben"], e["anzahl"]), (False, False, 1))
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_nummer_selbst_bestimmen(self):
        self.commit("fix: Absturz")
        self.assertEqual(self.ruf("--nummer", "1.0.0")["neu"], "1.0.0")
        for falsch in ("0.2.0", "0.1.9", "1.0", "1.0.0-beta"):
            self.fehler("--nummer", "--nummer", falsch)


class Liste(Fall):
    def test_pr_titel_statt_einzelner_commits(self):
        self.pr(7, "feat(suche): Treffer mit Vorschau", "wip: eins", "fix: zwei")
        self.commit("fix(start): kein Absturz (#8)", "* fix(start): erster Versuch")
        e = self.ruf()
        self.assertIn("### Neu\n\n* **suche:** Treffer mit Vorschau (#7)\n", e["liste"])
        self.assertIn("### Behoben\n\n* **start:** kein Absturz (#8)\n", e["liste"])
        self.assertNotIn("Versuch", e["liste"])
        self.assertEqual(e["anzahl"], 2)

    def test_titel_ohne_typ_geht_nicht_verloren(self):
        self.pr(1, "Auth: Pause wird eingehalten", "chore: Vorarbeit", "fix(auth): Pause")
        self.commit("Teil 2: Lager (#2)", "* feat: Lager\n* test: Lager")
        self.commit("Firmenname einheitlich")
        e = self.ruf()
        self.assertEqual([(x["typ"], x["text"]) for x in e["eintraege"]],
                         [("", "Firmenname einheitlich"), ("feat", "Teil 2: Lager"), ("fix", "Auth: Pause wird eingehalten")])
        self.assertIn("### Weitere Änderungen\n\n* Firmenname einheitlich", e["liste"])

    def test_bruch_im_pr_zaehlt_auch_ohne_zeichen_im_titel(self):
        self.anlegen(nummer="1.0.0")
        self.pr(3, "fix: Kleinigkeit", "feat!: Vertrag neu")
        self.assertEqual(self.ruf()["neu"], "2.0.0")

    def test_von_hand_zusammengefuehrt_nennt_jede_aenderung(self):
        self.git("switch", "-q", "-c", "seite")
        self.commit("feat: eins")
        self.commit("fix: zwei")
        self.git("switch", "-q", "main")
        self.git("merge", "-q", "--no-ff", "seite", "-m", "Merge branch 'seite'")
        self.assertEqual([x["text"] for x in self.ruf()["eintraege"]], ["zwei", "eins"])

    def test_internes_wird_gezaehlt_nicht_genannt(self):
        self.commit("test: Probe")
        self.commit("chore: Pflege")
        self.commit("fix: Absturz")
        e = self.ruf()
        self.assertEqual(e["intern"], 2)
        self.assertIn("3 Änderungen seit 0.2.0, davon 2 intern", e["liste"])
        self.assertNotIn("Probe", e["liste"])

    def test_verweis_auf_github_und_spitze_klammern(self):
        self.git("remote", "add", "origin", "git@github.com:firma/probe.git")
        self.commit("fix: Liste<Text> lesbar (#5)")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.assertIn("* Liste\\<Text> lesbar ([#5](https://github.com/firma/probe/pull/5))\n", self.ruf()["liste"])

    def test_titel_bleiben_reiner_text(self):
        for titel, zeile in (("fix(a[b]): Bild ![x](https://example.org/x)", r"**a\[b\]:** Bild !\[x\](https://example.org/x)"),
                             ("fix: Feld `Liste<T>[]` lesbar", "Feld `Liste<T>[]` lesbar"),
                             ("fix: offen `[x](y)", r"offen \`\[x\](y)"),
                             ("fix: ` a `` b ` [x](y) `", r"\` a \`\` b \` \[x\](y) \`"),
                             (r"fix: \` [x](y) `", r"\\\` \[x\](y) \`")):
            self.commit(titel)
            self.assertIn(f"* {zeile} (", self.ruf()["liste"], titel)

    def test_hinweis_auf_englische_titel(self):
        self.commit("fix: require fresh keys for grants")
        self.commit("fix: Mail öffnet wieder nach dem Neustart")
        self.assertEqual(self.ruf()["hinweise"],
                         ["klingt englisch, vor dem Zusammenführen übersetzen: require fresh keys for grants"])


class Schreiben(Fall):
    def test_trockenlauf_schreibt_nichts(self):
        self.commit("feat: Suche")
        self.assertFalse(self.ruf()["geschrieben"])
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_neuer_abschnitt_oben_altes_unveraendert(self):
        self.commit("feat: Suche")
        e = self.ruf("--schreiben")
        self.assertEqual(self.datei("CHANGELOG.md"), "# Changelog\n\n" + e["liste"] + ALTE_LISTE[len("# Changelog\n\n"):])
        self.assertEqual(self.datei(".release-please-manifest.json"), '{".": "0.3.0"}\n')

    def test_liste_wird_angelegt(self):
        self.anlegen(liste="")
        os.remove(os.path.join(self.repo, "CHANGELOG.md"))
        self.commit("feat: Suche")
        e = self.ruf("--schreiben")
        self.assertEqual(self.datei("CHANGELOG.md"), "# Changelog\n\n" + e["liste"])

    def test_programmnummern_ziehen_mit(self):
        kiste = '[package]\nname = "{}"\nversion.workspace = true\n'
        self.anlegen(config={**CONFIG, "packages": {".": {"extra-files": [
            "Cargo.toml", "app/project.yml", "version.txt", {"type": "json", "path": "package.json", "jsonpath": "$.version"}]}}}, **{
            "Cargo.toml": '[workspace.package]\nversion = "0.1.0" # x-release-please-version\nrust-version = "0.1.0"\n',
            "kisten/a/Cargo.toml": kiste.format("a"), "kisten/b/Cargo.toml": '[package]\nname = "b"\nversion = "0.1.0"\n',
            "Cargo.lock": "".join(f'[[package]]\nname = "{n}"\nversion = "0.1.0"\n\n' for n in ("a", "b", "fremd")),
            "version.txt": "0.1.0\n", "app/project.yml": 'A: "0.1.0"\nMARKETING_VERSION: "0.1.0" # x-release-please-version\n',
            "package.json": '{\n  "name": "probe",\n  "version": "0.1.0",\n  "x": {"version": "0.1.0"}\n}\n'})
        self.assertEqual(len(self.pruefe(code=1)["fehlt"]), 4)
        self.commit("feat: Suche")
        self.ruf("--schreiben")
        self.assertEqual(self.git("diff", "--unified=0", "--", "Cargo.toml", "Cargo.lock", "app", "package.json").count("\n+"), 8)
        self.assertEqual(self.datei("version.txt"), "0.3.0\n")
        self.assertIn('version = "0.3.0" # x-release-please-version\nrust-version = "0.1.0"', self.datei("Cargo.toml"))
        self.assertIn('name = "a"\nversion = "0.3.0"', self.datei("Cargo.lock"))
        for bleibt in ("b", "fremd"):
            self.assertIn(f'name = "{bleibt}"\nversion = "0.1.0"', self.datei("Cargo.lock"))
        self.assertIn('A: "0.1.0"\nMARKETING_VERSION: "0.3.0"', self.datei("app/project.yml"))
        self.assertEqual(json.loads(self.datei("package.json")), {"name": "probe", "version": "0.3.0", "x": {"version": "0.1.0"}})
        self.commit("chore(version): 0.3.0")
        self.assertEqual(self.pruefe()["fehlt"], [])

    def test_gesperrt_statt_geraten(self):
        self.commit("feat: Suche")
        self.datei("CHANGELOG.md", ALTE_LISTE + "von Hand\n")
        self.fehler("ungesicherte Änderungen", "--schreiben")
        self.datei("CHANGELOG.md", ALTE_LISTE.replace("## [0.2.0]", "## [Unveröffentlicht]\n\n## [0.2.0]"))
        self.fehler("von Hand gepflegt")
        self.datei("CHANGELOG.md", ALTE_LISTE)
        for extra, grund in (("../fremd.txt", "außerhalb"), ("fehlt.txt", "fehlt.txt fehlt"), ("CHANGELOG.md", "genau eine Zeile")):
            self.datei("release-please-config.json", json.dumps({"packages": {".": {"extra-files": [extra]}}}))
            self.fehler(grund)
        os.remove(os.path.join(self.repo, ".release-please-manifest.json"))
        self.fehler("nicht für das Werkzeug eingerichtet")

    def test_verweise_fuehren_nie_aus_dem_repo(self):
        fremd = self.repo + "-fremd"
        os.mkdir(fremd)
        with open(os.path.join(fremd, "version.txt"), "w") as f:
            f.write("0.1.0\n")
        self.commit("feat: Suche")
        for name, ziel, extra in (("CHANGELOG.md", os.path.join(fremd, "neu.md"), []), ("version.txt", "../probe-fremd/version.txt", ["version.txt"]),
                                  ("ordner", fremd, ["ordner/version.txt"]), (None, None, [".git/HEAD"]), (None, None, ["/etc/hosts"])):
            self.git("reset", "-q", "--hard")
            self.git("clean", "-qfd")
            if name:
                if os.path.lexists(os.path.join(self.repo, name)):
                    os.remove(os.path.join(self.repo, name))
                os.symlink(ziel, os.path.join(self.repo, name))
            self.datei("release-please-config.json", json.dumps({"packages": {".": {"extra-files": extra}}}))
            self.fehler("außerhalb des Repos", "--schreiben")
        self.assertEqual(os.listdir(fremd), ["version.txt"])
        with open(os.path.join(fremd, "version.txt")) as f:
            self.assertEqual(f.read(), "0.1.0\n")

    def test_unvollstaendiger_klon(self):
        self.commit("feat: Suche")
        flach = self.repo + "-flach"
        self.git("clone", "-q", "--depth", "1", f"file://{self.repo}", flach)
        self.repo = flach
        self.fehler("shallow")


class Stand(Fall):
    """Ein zweiter PR wird zusammengeführt, während der Versions-PR offen ist: Er gehört in die nächste Version."""

    def setUp(self):
        super().setUp()
        self.git("remote", "add", "origin", "https://example.org/probe.git")
        self.commit("feat: eins (#1)")
        self.haupt()
        self.git("switch", "-q", "-c", "version")
        self.commit("feat: nur auf dem Zweig")
        e = self.ruf("--schreiben")
        self.assertEqual((e["neu"], [x["text"] for x in e["eintraege"]]), ("0.3.0", ["eins"]))
        self.commit("chore(version): 0.3.0")
        self.git("switch", "-q", "main")
        self.commit("fix: zwischendurch (#3)")

    def haupt(self):
        self.git("update-ref", "refs/remotes/origin/main", "main")

    def danach(self):
        self.commit("fix: danach (#4)")
        self.haupt()
        e = self.ruf()
        self.assertEqual((e["alt"], e["neu"]), ("0.3.0", "0.3.1"))
        self.assertEqual([x["text"] for x in e["eintraege"] if x["stufe"]], ["danach", "zwischendurch"])
        self.assertEqual(self.pruefe()["offen"], 2)

    def test_squash(self):
        self.git("merge", "-q", "--squash", "version")
        self.commit("chore(version): 0.3.0 (#2)")
        self.danach()

    def test_merge(self):
        self.git("merge", "-q", "--no-ff", "version", "-m", "Merge pull request #2 from firma/version", "-m", "chore(version): 0.3.0")
        self.danach()

    def test_umgeschriebene_geschichte_sperrt(self):
        self.git("merge", "-q", "--squash", "version")
        self.datei("CHANGELOG.md", self.datei("CHANGELOG.md").replace("Stand: `", "Stand: `dead"))
        self.commit("chore(version): 0.3.0 (#2)")
        self.haupt()
        self.fehler("nicht auf dem Hauptzweig")


class Pruefen(Fall):
    def test_in_ordnung(self):
        self.commit("fix: Absturz")
        self.assertEqual({k: self.pruefe()[k] for k in ("nummer", "liste", "offen", "fehlt")},
                         {"nummer": "0.2.0", "liste": "CHANGELOG.md", "offen": 1, "fehlt": []})

    def test_meldet_was_fehlt(self):
        self.anlegen(nummer="0.4.0")
        self.assertEqual(self.pruefe(code=1)["fehlt"], ["CHANGELOG.md endet bei 0.2.0, die Nummer ist 0.4.0"])
        self.git("rm", "-q", "CHANGELOG.md", ".release-please-manifest.json")
        self.commit("chore: weg")
        self.assertEqual(self.pruefe(code=1)["fehlt"], ["keine Versionsnummer", "keine Änderungsliste"])

    def test_fremde_wege_werden_erkannt(self):
        self.git("rm", "-q", "CHANGELOG.md", ".release-please-manifest.json")
        for name, inhalt, nummer in (("project.yml", 'base:\n  MARKETING_VERSION: "0.5"\n', "0.5"),
                                     ("Cargo.toml", '[package]\nname = "a"\nversion = "0.6.0"\n', "0.6.0"),
                                     ("package.json", '{"version": "0.7.0"}', "0.7.0"), ("VERSION", "0.8.0\n", "0.8.0")):
            self.datei(name, inhalt)
            self.datei("src/changelog.ts", "export {}")
            self.commit("chore: Datei")
            e = self.pruefe()
            self.assertEqual((e["nummer"], e["quelle"], e["liste"]), (nummer, name, "src/changelog.ts"))

    def test_fremde_liste_zaehlt_nicht(self):
        self.git("rm", "-q", "CHANGELOG.md")
        self.datei("vendor/baustein/CHANGELOG.md", "## 0.2.0\n")
        self.datei("vendor/baustein/changelog.json", "{}")
        self.commit("chore: Baustein")
        self.assertEqual(self.pruefe(code=1)["fehlt"], ["keine Änderungsliste"])

    def test_kein_repo_ist_ein_befund(self):
        self.assertTrue(self.ruf("--pruefen", os.path.dirname(self.repo), self.repo, code=1)[0]["fehlt"])


if __name__ == "__main__":
    unittest.main()
