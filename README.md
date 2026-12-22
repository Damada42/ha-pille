# PILLE

**P**enetranter **I**nformant **L**ebenswichtiger **L**angzeit-**E**innahmen: eine
Custom Integration für Home Assistant, die an Medikamente erinnert und den Bestand
mitzählt. Der Tonfall stammt vom grantigen Bordarzt, Medikament, Dosis und Uhrzeit
stehen trotzdem immer klar im Titel.

> PILLE ist kein Medizinprodukt. Es prüft keine Dosierung und gibt keine
> Empfehlungen. Was einzunehmen ist, sagen Arzt, Apotheke und Packungsbeilage, auch
> nach einer verpassten Einnahme. Verlass dich bei lebenswichtigen Medikamenten nicht
> allein auf eine Push-Nachricht.

## Was es kann

- Mehrere Personen, jede mit eigenen Handys und Einnahmeplänen: täglich, an
  Wochentagen oder alle x Tage, zu festen Uhrzeiten oder x Minuten nach dem Handywecker.
- Push über die Companion App mit „Genommen“, „Später“ und „Ausgelassen“.
- Eskalation pro Plan: wiederholt die Meldung hartnäckig, höchstens 4 Stunden lang.
- Bestand und Reichweite je Medikament. Unter dem Mindestbestand wird es markiert.
- Kalender je Person und `binary_sensor.pharmageddon`, falls der Vorrat leer ist.
- Verschreibungspflichtige Medikamente gehören genau einer Person, rezeptfreie dürfen
  geteilt werden.

Nachbestellen (Arzt, Vorlagen, Mail) ist noch nicht enthalten.

## Installation

Voraussetzung: Home Assistant ab 2026.10 und die Companion App auf den Handys.

1. Den Ordner `custom_components/pille` nach `/config/custom_components/pille` kopieren.
   Aus einem privaten Repository kann HACS nicht installieren.
2. Home Assistant neu starten.
3. Unter **Einstellungen > Geräte & Dienste > Integration hinzufügen** PILLE wählen.
4. In dieser Reihenfolge anlegen: Person, Medikament, Einnahmeplan.

Für die Wecker-Kopplung in der Android-App den Sensor „Next alarm“ einschalten und dort
nur die Wecker-App erlauben. Er kennt nur den nächsten Wecker, daher hat jeder
Wecker-Plan eine feste Spätestens-Zeit. iPhones liefern diesen Sensor nicht, feste
Uhrzeiten funktionieren auch dort.

## Aktionen

| Aktion | Wirkung |
| --- | --- |
| `pille.confirm_dose` | Offene oder verpasste Dosis als genommen buchen |
| `pille.skip_dose` | Dosis als ausgelassen vermerken |
| `pille.undo_dose` | Bestätigung zurücknehmen, Bestand korrigieren |
| `pille.set_stock` | Bestand setzen, zum Beispiel nach einer neuen Packung |
| `pille.get_log` | Protokoll mit echten Namen, nur für Administratoren und den verknüpften Benutzer |

## Datenschutz

- Alle Daten liegen in Home Assistant, unverschlüsselt in `.storage` und damit auch in
  Backups. PILLE schreibt keine Namen, Medikamente oder Zeiten ins Log.
- Sensoren und Kalender zeigen nur den Anzeigenamen des Medikaments. Ohne eigene Angabe
  heißt es „Medikament 1“.
- Der Push enthält den echten Namen. Er läuft über Google oder Apple, außer die App
  nutzt Local Push. Am Sperrbildschirm ist der Inhalt auf Android standardmäßig
  verborgen.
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

Tests und Beispiele enthalten nur erfundene Personen und Medikamente.
