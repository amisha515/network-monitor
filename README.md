# PulseNet: Real-Time Network Bandwidth Monitor

PulseNet is a polished computer networks project dashboard that monitors **real Windows network interfaces** and visualizes **live bandwidth throughput** in the browser.

## What the project demonstrates

- Real-time interface monitoring using actual system counters
- Live inbound, outbound, and total throughput visualization
- Interface-level details such as link speed, packets/sec, gateway, and IP address
- A demo-friendly front end suitable for a CN viva or presentation

## Tech stack

- Python standard library backend
- Windows `typeperf`, `netsh`, and `ipconfig` commands for live network data
- HTML, CSS, and vanilla JavaScript dashboard
- Server-Sent Events for real-time updates

## Run the project

```powershell
python app.py
```

Then open [http://127.0.0.1:8000](http://127.0.0.1:8000).

## Project structure

```text
app.py
static/
  index.html
  styles.css
  app.js
```

## Why this version is better

- The repository is cleaned up for submission instead of looking like a raw upstream clone.
- The UI is presentation-ready, with summary cards, live charts, and interface activity panels.
- The monitor uses real network interfaces on the current system, which makes it easy to demo live.

## Note

This rebuilt version targets Windows because it uses Windows performance counters. That fits the current machine and avoids Linux-only `nethogs` build issues during demo preparation.
