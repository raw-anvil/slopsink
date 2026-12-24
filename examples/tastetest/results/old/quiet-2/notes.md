# pocketclock 1.4.2

## Fixes

- **Alarm in silent mode:** The alarm now rings when your phone is in silent mode, if you have allowed this in settings.

## Internal changes

These changes are about how the app is built and tested.

- **Event bus:** Replaced the event bus, the part of the app that passes messages between components.
- **Daylight saving tests:** Added test coverage for daylight saving time changes.
- **Build image:** Updated the image used to build the app.
