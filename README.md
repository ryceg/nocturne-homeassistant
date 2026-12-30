# Nocturne for Home Assistant

A [HACS](https://hacs.xyz/) custom integration that connects [Home Assistant](https://www.home-assistant.io/) to [Nocturne](https://github.com/nightscout/nocturne), a diabetes management API.

## Features

- Real-time glucose, IOB, COB, and loop status sensors
- Device status sensors (pump reservoir, battery, CGM signal)
- Report sensors (time in range)
- Inbound services for logging carbs, insulin, glucose, and activity from HA automations
- OAuth 2.0 authentication with PKCE

## Installation

1. Install [HACS](https://hacs.xyz/) if you haven't already
2. Add this repository as a custom repository in HACS (Integration category)
3. Install "Nocturne" from HACS
4. Restart Home Assistant
5. Go to Settings > Devices & Services > Add Integration > Nocturne
6. Enter your Nocturne instance URL and complete the OAuth flow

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

## Services

| Service | Fields |
|---------|--------|
| `nocturne.log_carbs` | `carbs` (g) |
| `nocturne.log_insulin` | `insulin` (U) |
| `nocturne.log_glucose` | `value`, `unit` (mg/dL or mmol/L, optional), `type` (sgv/mbg) |
| `nocturne.log_activity` | `duration` (min), `activity_type`, `notes` (optional) |

## License

AGPL-3.0
