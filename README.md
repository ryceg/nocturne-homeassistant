# Nocturne for Home Assistant

A custom integration that connects [Home Assistant](https://www.home-assistant.io/) to [Nocturne](https://github.com/nightscout/nocturne), a diabetes management API.

## Features

- Real-time glucose, IOB, COB, and loop status sensors
- Device status sensors (pump reservoir, battery, CGM signal)
- Report sensors (time in range)
- Inbound services for logging carbs, insulin, glucose, and activity from HA automations
- OAuth 2.0 authentication with PKCE

## Installation

The version of Home Assistant decides where you add Nocturne. To see the version, open **Settings**, and then **About**, in Home Assistant.

The address of the repository is `https://github.com/ryceg/nocturne-homeassistant`.

### Version 2026.11 or later: the Marketplace

This needs a GitHub account. If it is not connected, the Marketplace tells you to connect it. A free account is sufficient.

1. Open **Settings**, and then **Marketplace**. Only an administrator sees it. The first time, it shows a warning. Read it and accept it.
2. In the upper-right corner, select **Add from link**. Paste the address in **GitHub link**, and select **Add**. If it asks for the type, select **Integration**.
3. Open the page of Nocturne. Select **Install**, and then **Install** again in the box that opens.
4. The setup of Nocturne then opens by itself. If it does not, look in **Settings**, then **System**, then **Repairs**. If a restart is necessary, a repair there says so and can do it.

### Version 2026.10 or older: HACS

1. If you do not have [HACS](https://hacs.xyz/), install it first.
2. In HACS, select the three dots in the top right corner, and then **Custom repositories**. Paste the address, select the type **Integration**, and select **ADD**.
3. Find Nocturne and download it. Then restart Home Assistant.

When Home Assistant gets version 2026.11, HACS moves into the Marketplace, with the repositories that you added.

### Connect to Nocturne

1. If the setup of Nocturne is open, use it. If not, go to **Settings**, then **Devices & services**, and add an integration. Search for Nocturne and select it.
2. In **Instance URL**, enter the address of your Nocturne site.
3. In **Glucose units**, select **Same as Nocturne**, or one of the two units.
4. A page of Nocturne opens. Sign in, and select **Approve**.

If a message is about an external URL, Nocturne must know the way back to Home Assistant. Set an external URL in Home Assistant, for example `https://homeassistant.example.com`, or turn on My Home Assistant. Then try again.

## Glucose units

**Glucose units** is in the setup, and later in Settings > Devices & Services > Nocturne > Configure:

- **Same as Nocturne**: the unit of your Nocturne site. A new setup starts with this.
- **mg/dL**
- **mmol/L**

The setting applies to the Current Glucose and Predicted BG sensors and to the text of alerts. mmol/L has one decimal, mg/dL has none.

**Check your automations first.** A limit such as 70 means something else in mmol/L.

- An entry from before this setting stays in mg/dL until you change it. An update never changes the unit.
- If the unit changes in Nocturne later, nothing changes here. A message in the repairs of Home Assistant tells you, and you decide.
- If the unit of Nocturne cannot be read, the unit stays as it is. A new setup then starts in mg/dL.
- Nocturne servers from before 16 October 2026 can report mg/dL although the site uses mmol/L. Choose mmol/L then.
- After a change, the history graph of Home Assistant keeps earlier points as they were recorded and draws them on the new scale, until the recorder deletes them (10 days by default). Long-term statistics are converted.
- A unit that you set on one entity in Home Assistant stays.
- The `glucose_value` of the `nocturne_alert` event is always mg/dL.

`nocturne.log_glucose` does not follow the setting. Without `unit`, the value is mg/dL. The limits are 20 to 600 in mg/dL and 1.1 to 33.3 in mmol/L; a value outside them is refused.

## Sensors

Sensors are registered dynamically based on available data. CGM-only users will see glucose sensors; loop users will see the full set.

| Sensor | Unit | Updates |
|--------|------|---------|
| Current Glucose | mg/dL or mmol/L | 60s |
| Glucose Trend | -- | 60s |
| IOB | U | 60s |
| COB | g | 60s |
| Predicted BG | mg/dL or mmol/L | 60s |
| Loop Status | -- | 60s |
| Active Basal Rate | U/hr | 60s |
| Pump Reservoir | U | 5m |
| Pump Battery | % | 5m |
| CGM Battery | % | 5m |
| CGM Signal | dB | 5m |
| Sensor Age | days | 5m |
| Active Profile | -- | 5m |
| Time in Range | % | 5m |

## Dashboard card

To show the reading on a dashboard, [SugarTV Card](https://github.com/wiltodelta/homeassistant-sugartv-card) (HACS) works with this integration out of the box. Pick the `Current Glucose` sensor in the card editor, and it finds the matching `Glucose Trend` entity by itself. Point `insulin_value` at the `Insulin on Board` sensor to show IOB above the reading.

![SugarTV Card in a wide and a tall dashboard slot](https://raw.githubusercontent.com/wiltodelta/homeassistant-sugartv-card/v0.20.0/sugartv-card-layouts.png)

## Services

| Service | Fields |
|---------|--------|
| `nocturne.log_carbs` | `carbs` (g) |
| `nocturne.log_insulin` | `insulin` (U) |
| `nocturne.log_glucose` | `value`, `unit` (mg/dL or mmol/L, optional), `type` (sgv/mbg) |
| `nocturne.log_activity` | `duration` (min), `activity_type`, `notes` (optional) |

## License

AGPL-3.0
