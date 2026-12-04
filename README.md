# Bluetooth Lightcontroller

Bedien Telink SmartLight-lichtstrengen lokaal vanuit Home Assistant. Elke ingestelde streng verschijnt als dimbare lamp met acht effecten. De integratie ondersteunt ook de ingebouwde timer en kan de ruwe lampstatus opvragen.

Je hebt een Bluetooth-adapter nodig die actieve BLE-verbindingen ondersteunt. Een ESP32 met de standaard [ESPHome Bluetooth-proxy](https://esphome.io/components/bluetooth_proxy/) werkt als externe adapter en kan tegelijk door andere Home Assistant-integraties worden gebruikt.

<!-- ha-marketplace:exclude-start -->

## Installeren via de Marketplace

[![Open Bluetooth Lightcontroller in de Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=HomeSync-Automation&repository=ble-controller-integration&category=integration)

Open **Instellingen → Marketplace → Toevoegen via link** en plak de URL van deze repository. Kies zo nodig **Integratie** als type en installeer **Bluetooth Lightcontroller**. Gebruik Home Assistant 2026.12.0 of hoger.

<!-- ha-marketplace:exclude-end -->

## Instellen

1. Open **Instellingen → Apparaten & diensten → Integratie toevoegen** en kies **Bluetooth Lightcontroller**.
2. Vul de uitgezonden meshnaam en de adressen van je strengen in. Adressen mogen decimaal of met `0x` worden opgegeven. Laat het wachtwoord leeg als de strengen het standaardwachtwoord gebruiken.
3. Test aan/uit en dimmen op één streng. Je kunt later het wachtwoord en de adressen aanpassen via het menu van de integratie.

De lampentiteiten tonen de laatst gevraagde stand. Bij sommige strengen meldt de firmware 0% terwijl de lamp brandt. Via **Ontwikkelaarshulpmiddelen → Acties → Ruwe lampstatus opvragen** kun je de ontvangen waarden bekijken.

De acties **Timer instellen** en **Timer annuleren** nemen het decimale adres van een streng. Gebruik `65535` voor de timer van het hele mesh. De timer ondersteunt 1 tot 24 uur.

## Verificatie

De configuratie, lampbediening, timer en statusactie zijn getest op Home Assistant 2026.12.0 met gesimuleerde BLE-verbindingen.
