# TraveltonPulse

Crowd-aware travel decision intelligence. Know when to go, where to go instead, and help destinations thriv

## Context
- Runs on the axo Raspberry Pi fleet, managed by The Fool (port 8094).
- Register runtime changes in /home/axo/thefool/fleet.yaml.
- Prefer systemd units (see /etc/systemd/system/personas.service as a pattern)
  or docker compose. Don't grab ports already in use.
