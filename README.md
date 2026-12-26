# Gemeinsame Vorgaben der Organisation

Dieses Repository liefert die Vorgaben, die für alle Repositories der Organisation gelten:

- `PULL_REQUEST_TEMPLATE.md` — Vorlage für jeden Pull Request
- `.github/workflows/pr-pruefung.yml` — wiederverwendbare PR-Prüfung
- `.github/workflows/release.yml` — wiederverwendbarer Release-Lauf mit Changelog (braucht GitHub Actions)
- `werkzeuge/version.py` — dasselbe ohne GitHub Actions: Versionsnummer und Änderungsliste, dazu eine Prüfung, was fehlt
- `workflow-templates/` — Startvorlage für neue Repositories

## Versionen ohne GitHub Actions

`werkzeuge/version.py` (nur Python 3 und Git) liest die zusammengeführten Pull Requests seit der letzten Version und macht
daraus Nummer und Liste. Es liest dieselben Dateien wie der Release-Lauf, committet nicht und braucht kein Netz.

```sh
python3 werkzeuge/version.py <repo>               # Trockenlauf: zeigt Nummer und Liste
python3 werkzeuge/version.py <repo> --schreiben   # trägt beides ein
python3 werkzeuge/version.py --pruefen <repo> …   # meldet, was fehlt (Exit 1)
python3 werkzeuge/version.test.py                 # Prüfungen
```

Mit `--json` ist jede Ausgabe maschinenlesbar; `faellig` sagt, ob eine Version ansteht.

**Eine Version herausgeben**, als letzter Schritt vor dem Ausrollen:

1. `git fetch`, neuen Zweig vom Hauptzweig anlegen, `version.py . --schreiben`.
2. Liste lesen. Zeilen dürfen verständlicher werden; die Zeile „Stand“ bleibt, dort zählt die nächste Version weiter.
3. Als Pull Request `chore(version): X.Y.Z` zusammenführen. Was inzwischen dazukam, steht in der nächsten Version.

**Ein Repo anschließen:** `.release-please-manifest.json` mit der heutigen Nummer (`{".":"0.1.0"}`) und
`release-please-config.json` aus der Vorlage anlegen, im Workflow den Job `release` entfernen, sonst schreiben zwei.
Repos mit eigenem Release-Weg bleiben dabei; ohne Manifest schreibt das Werkzeug nie.

Führt das Programm eine eigene Nummer, kommt die Datei in der Config unter `packages` → `.` → `extra-files`:

- als Pfad, wenn die Zeile den Kommentar `x-release-please-version` trägt oder die Datei nur aus der Nummer besteht
- für `package.json` als `{"type": "json", "path": "package.json", "jsonpath": "$.version"}`
