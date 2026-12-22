# PILLE

![PILLE: Penetranter Informant Lebenswichtiger Langzeit-Einnahmen](https://raw.githubusercontent.com/Damada42/ha-pille/main/docs/banner.png)

**P**enetranter **I**nformant **L**ebenswichtiger **L**angzeit-**E**innahmen: eine
Custom Integration für Home Assistant, die an Medikamente erinnert und den Bestand
mitzählt. Der Tonfall ist der eines gewissen Schiffsarztes, grantig, aber fürsorglich.
Medikament, Dosis und Uhrzeit stehen trotzdem immer klar im Titel.

> „Verdammt, Anna, die Tablette schluckt sich nicht von selbst!“

> PILLE ist kein Medizinprodukt. Es prüft keine Dosierung und gibt keine
> Empfehlungen. Was einzunehmen ist, sagen Arzt, Apotheke und Packungsbeilage, auch
> nach einer verpassten Einnahme. Verlass dich bei lebenswichtigen Medikamenten nicht
> allein auf eine Push-Nachricht.

## Was es kann

- Mehrere Personen, jede mit eigenen Handys und Einnahmeplänen: täglich, an
  Wochentagen oder alle x Tage, zu festen Uhrzeiten oder x Minuten nach dem Handywecker.
- Push über die Companion App mit „Genommen“, „Später“ und „Ausgelassen“.
- Eskalation pro Plan: wiederholt die Meldung hartnäckig, höchstens 4 Stunden lang.
- Bestand und Reichweite je Medikament. **Alarmstufe Gelb** heißt: unter dem
  Mindestbestand.
- **Alarmstufe Rot** (`binary_sensor.pharmageddon`): Ein Medikament reicht nicht mehr
  für die nächste Dosis.
- **Computerlogbuch**: Kalender je Person mit geplanten und erledigten Einnahmen.
- Verschreibungspflichtige Medikamente gehören genau einer Person, rezeptfreie dürfen
  geteilt werden.

- **Replikator**: meldet rechtzeitig, was nachzubestellen ist, und schreibt die Mail an den
  Arzt. Hinaus geht sie erst nach deiner Freigabe. Rezeptfreies kommt als
  Einkaufserinnerung.

## Installation

Voraussetzung: Home Assistant ab 2026.10 und die Companion App auf den Handys.

### Über den Marketplace (früher HACS)

[![Repository in Home Assistant öffnen](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Damada42&repository=ha-pille&category=integration)

1. Den Knopf oben drücken. Oder im Marketplace **Über einen GitHub-Link hinzufügen**
   wählen, `https://github.com/Damada42/ha-pille` eintragen und als Typ
   **Integration** nehmen. In HACS vor Home Assistant 2026.11 heißt der Punkt
   **Benutzerdefinierte Repositories** (drei Punkte oben rechts).
   Der Marketplace verlangt dafür einmalig eine Verbindung zu GitHub.
2. PILLE installieren und Home Assistant neu starten.

Updates erscheinen danach ebenfalls dort.

### Von Hand

Den Ordner `custom_components/pille` nach `/config/custom_components/pille` kopieren und
Home Assistant neu starten.

### Einrichten

1. Unter **Einstellungen > Geräte & Dienste > Integration hinzufügen** PILLE wählen.
2. In dieser Reihenfolge anlegen: Person, Arzt (nur für Rezepte), Medikament,
   Einnahmeplan.

Für die Wecker-Kopplung in der Android-App den Sensor „Next alarm“ einschalten und dort
nur die Wecker-App erlauben. Er kennt nur den nächsten Wecker, daher hat jeder
Wecker-Plan eine feste Spätestens-Zeit. iPhones liefern diesen Sensor nicht, feste
Uhrzeiten funktionieren auch dort.

## Nachbestellen

Eine Bestellung wird fällig, wenn der Vorrat nur noch für Vorlaufzeit plus Puffer reicht
oder der Mindestbestand unterschritten ist. Urlaub des Arztes zählt zur Vorlaufzeit.
Fällige Medikamente desselben Arztes landen in einer gemeinsamen Bestellung.

Unter **PILLE > Konfigurieren > Replikator** siehst du den fertigen Text und gibst ihn
frei. Danach meldest du „Rezept da“ und „Abgeholt“, am Handy oder in Home Assistant. Erst
beim Abholen steigt der Bestand.

| Bestellweg | Was nach der Freigabe passiert |
| --- | --- |
| Mail mit Google-Konto | PILLE sendet die Mail oder legt auf Wunsch nur einen Entwurf an |
| Mail ohne Google-Konto | Du kopierst den Text in dein Mailprogramm |
| Telefon, Formular | Du rufst an oder füllst das Formular aus, PILLE zeigt Nummer, Link und Text |

Für den Versand die Integration
[Google Mail](https://www.home-assistant.io/integrations/google_mail/) einrichten und das
Konto unter **PILLE > Konfigurieren > Einstellungen** wählen.

**Automatik:** Pro Medikament einschaltbar und standardmäßig aus. PILLE sendet dann
ohne Freigabe, zwischen 08:00 und 20:00 Uhr und frühestens 10 Minuten nachdem die
Bestellung fällig wurde. Die Meldung darüber musst du bestätigen, sonst wiederholt sie sich
bis zu 4 Stunden lang. Gesendet wird jede Bestellung nur einmal, auch wenn der Versand
scheitert. Einen neuen Versuch startet immer ein Mensch.

## Aktionen

| Aktion | Wirkung |
| --- | --- |
| `pille.confirm_dose` | Offene oder verpasste Dosis als genommen buchen |
| `pille.skip_dose` | Dosis als ausgelassen vermerken |
| `pille.undo_dose` | Bestätigung zurücknehmen, Bestand korrigieren |
| `pille.set_stock` | Bestand setzen, zum Beispiel nach einer neuen Packung |
| `pille.get_log` | Computerlogbuch mit echten Namen, nur für Administratoren und den verknüpften Benutzer |
| `pille.get_orders` | Offene Bestellungen mit Text, nur für Administratoren und verknüpfte Benutzer |
| `pille.update_order` | Bestellung freigeben oder weiterführen, mit denselben Rechten |

## Datenschutz

- Alle Daten liegen in Home Assistant, unverschlüsselt in `.storage` und damit auch in
  Backups. PILLE schreibt keine Namen, Medikamente oder Zeiten ins Log.
- Sensoren und Kalender zeigen nur den Anzeigenamen des Medikaments. Ohne eigene Angabe
  heißt es „Medikament 1“.
- Der Push enthält den echten Namen. Er läuft über Google oder Apple, außer die App
  nutzt Local Push. Am Sperrbildschirm ist der Inhalt auf Android standardmäßig
  verborgen.
- Bestellmails enthalten Namen und Medikamente und gehen über Google an den Arzt.
- Das Debug-Log von Home Assistant selbst kann Push-Texte enthalten.
- Home Assistant trennt Rechte kaum nach Benutzern: Wer angemeldet ist, sieht die
  Sensoren. Das gilt auch für KI-Zugänge wie einen MCP-Server. Vor echten Daten
  einschränken.

## Entwicklung

```bash
python3.14 -m venv .venv && . .venv/bin/activate
pip install -r requirements_test.txt
pytest
ruff check . && ruff format --check .
```

Neue Version: `version` in `custom_components/pille/manifest.json` erhöhen. Nach dem Merge
auf `main` veröffentlicht GitHub das passende Release von selbst.

Tests und Beispiele enthalten nur erfundene Personen und Medikamente. Bitte auch in
Issues keine echten Namen, Medikamente oder Protokolle posten.

## Hinweis

PILLE ist ein inoffizielles Fanprojekt ohne Verbindung zu Star Trek oder dessen
Rechteinhabern.
