# DailyNews

Öffentlicher Feed für die KI-News von kiflowstate.de: jeden Tag eine kurze Ausgabe mit zwei bis vier Meldungen für kleine und mittlere Betriebe, auf Deutsch und mit Quellen.

## Was hier liegt

- `data/api/days/JJJJ-MM-TT.json`: eine Ausgabe pro Tag
- `data/api/index.json`: Liste aller Ausgaben, die neueste zuerst
- `data/api/latest.json`: die neueste Ausgabe vollständig
- `data/api/schema.json`: JSON Schema für Index, Tag und das Format, das die Redaktion schreibt
- `covers/`: Titelbild pro Tag (`DATUM.svg`, 1200 x 630) und ein Bild pro Meldung (`DATUM-1.svg` und so weiter, 800 x 450)
- `scripts/build_feed.py`: prüft einen Tag und baut daraus den Feed
- `scripts/cover_art.py`: zeichnet die Bilder
- `scripts/check_live.py`: prüft, ob GitHub Pages wirklich ausliefert, was im Repository steht
- `.github/workflows/`: die automatischen Prüfungen
- `index.html`, `app.js`, `styles.css`, `day.css`, `pages/`, `news/`, `data/news.json`: die einfache Übersichtsseite dieses Repositorys mit Tagesseiten und Markdown-Archiv

## Adressen

- Index: `https://juliankarge.github.io/DailyNews/data/api/index.json`
- Neueste Ausgabe: `https://juliankarge.github.io/DailyNews/data/api/latest.json`
- Einzelner Tag: `https://juliankarge.github.io/DailyNews/data/api/days/JJJJ-MM-TT.json`
- Bilder: `https://juliankarge.github.io/DailyNews/covers/JJJJ-MM-TT.svg`

Die Website liest nur diese JSON-Dateien. GitHub Pages veröffentlicht das Repository direkt: Source `Deploy from a branch`, Branch `main`, Ordner `/root`.

## Wie eine Ausgabe entsteht

Ein geplanter Claude-Code-Cloud-Task läuft einmal täglich. Er recherchiert, schreibt `data/api/days/DATUM.json`, baut den Feed und pusht auf `main`. Der vollständige Auftrag steht in `CLAUDE.md`.

Die Redaktion schreibt nur diese Felder:

```json
{
  "dek": "Ein Satz, der alle Meldungen des Tages nennt.",
  "summary": "Zwei Sätze zum roten Faden des Tages.",
  "mood": "curious",
  "ball_take": "Ein Satz, den der Ball zum Tag sagt.",
  "fact": { "value": "38 %", "label": "Was die Zahl bedeutet, mit Quelle im Satz." },
  "items": [
    {
      "title": "Was passiert ist",
      "summary": "Was passiert ist und wer es gemeldet hat.",
      "why_it_matters": "Was das für einen Betrieb bedeutet.",
      "category": "tools",
      "published": "2026-12-13",
      "sources": [{ "name": "Name der Quelle", "url": "https://example.com/artikel" }],
      "tags": ["Anbieter", "Thema"],
      "confidence": "high"
    }
  ]
}
```

- `mood`: `happy`, `curious`, `amazed`, `skeptical`, `alert` oder `calm`. Bestimmt den Gesichtsausdruck des Balls und die Szene des Titelbilds.
- `ball_take`: der Satz unter "Kurz gesagt", 40 bis 160 Zeichen.
- `fact`: freiwillig. Eine Zahl aus einer der zitierten Quellen, `value` höchstens 12 Zeichen.
- `backfilled`: nur bei nachträglich geschriebenen Tagen, dann `true`.
- `category`: `tools`, `rules`, `study`, `models`, `security` oder `practice`.
- `published`: Erscheinungsdatum der Hauptquelle. Es darf nicht nach dem Tag liegen und höchstens 5 Tage davor.

Alles andere ergänzt das Skript: Datum und Wochentag, Ausgabennummer (`issue`, 1 ist der älteste Tag), Bildadressen (`hero.image`, `items[].image`), den deutschen Namen der Kategorie (`category_label`), Quellen- und Tag-Listen, Adressen und Zähler.

Tage vor dem 14.12.2026 stammen aus einem älteren Format. Ihr Text bleibt unverändert. Sie bekommen Bilder, eine Ausgabennummer und eine aus Titel und Tags abgeleitete Stimmung und Kategorie, aber kein `ball_take` und kein `fact`. Wer den Feed liest, muss diese neuen Felder deshalb als freiwillig behandeln.

## Befehle

```
python3 scripts/build_feed.py --date 2026-12-14
```

Prüft den Tag, zeichnet seine Bilder und aktualisiert Tagesdatei, Index, `latest.json`, Tagesseite und Markdown-Archiv. Bei einem Fehler nennt das Skript genau, was zu ändern ist, und schreibt nichts.

```
python3 scripts/build_feed.py --date 2026-12-14 --check
```

Prüft nur und schreibt nichts.

```
python3 scripts/build_feed.py --rebuild
```

Rechnet für alle Tage die abgeleiteten Felder, die Bilder und den Index neu, ohne redaktionellen Text zu ändern. Nötig, wenn Tage nachträglich eingefügt wurden (die Ausgabennummern verschieben sich) oder wenn sich die Bilder geändert haben. Ein zweiter Lauf ändert nichts mehr. Mit `--check` werden alle Tage nur geprüft.

Veröffentlichen:

```
git add data covers pages news
git commit -m "news: update daily digest 2026-12-14"
git push origin HEAD:main
```

`latest.json` zeigt immer den Tag mit dem neuesten Datum, auch wenn zuletzt ein älterer Tag gebaut wurde.

## Prüfungen

GitHub Pages kann einen Deploy als erfolgreich melden und trotzdem leere Dateien ausliefern. Deshalb wird nach jedem Deploy nachgemessen.

```
python3 scripts/check_live.py
```

Lädt `index.html`, `index.json`, `latest.json`, die fünf neuesten Tage und deren Bilder von der Live-Seite und vergleicht Größe und Prüfsumme mit dem Repository, jeweils ohne und mit gzip. Weil das CDN zehn Minuten zwischenspeichert, wird eine Abweichung mehrfach neu geprüft, bevor sie zählt (`--retries 1` für einen einzelnen Versuch). Zusätzlich gilt der Feed als veraltet, wenn der neueste Tag älter als 3 Tage ist. Bei Fehlern endet das Skript mit Status 1 und einer Liste.

Zwei Workflows laufen automatisch:

- `feed-check`: nach jedem Pages-Deploy, einmal täglich und auf Knopfdruck. Sind Dateien kaputt, fordert der Workflow einen neuen Pages-Build an und prüft noch einmal. Bleibt der Fehler oder ist der Feed veraltet, schlägt der Lauf fehl und GitHub schickt eine E-Mail.
- `validate-days`: bei jedem Push auf `main`, der Tagesdateien ändert. Prüft die geänderten Tage mit `--check`.

Wenn eine solche E-Mail kommt: den Lauf unter "Actions" öffnen. Dort steht die Liste der Probleme. Bei kaputten Dateien `feed-check` über "Run workflow" noch einmal starten. Hilft das nicht, löst ein neuer Commit auf `main` einen frischen Build aus. Bei einem veralteten Feed den Cloud-Task prüfen.

Falls der Workflow keinen Pages-Build anfordern darf, ein Token mit dem Recht "Pages: Read and write" für dieses Repository anlegen und als Secret `PAGES_REBUILD_TOKEN` speichern.
