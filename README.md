# Amazon Orders Home Assistant Sidecar

A local Docker sidecar that uses a persistent Chromium browser profile to read
your Amazon orders page and expose package status to Home Assistant as JSON.

This is not an official Amazon API client and it is not a HACS integration. It
is intentionally kept outside Home Assistant so Amazon browser cookies, login
challenges, page parsing, and browser state do not run inside HA itself.

## What It Does

- Runs Chromium in a persistent profile under `/data/browser-profile`.
- Exposes that browser through noVNC for manual Amazon login.
- Polls the Amazon orders page after you log in.
- Writes `/data/status.json` for Home Assistant to read.
- Captures order date, delivery status, item titles, item image URLs, and item
  counts.
- Classifies shipments as `active`, `delivered`, `delayed`, `purchased`,
  `cancelled`, `returned`, or `unknown`.
- Prunes browser cache/runtime files older than 30 days by default.
- Flags `needs_login: true` when Amazon requires you to log in again.

## What It Does Not Do

- It does not store your Amazon password.
- It does not call an official Amazon orders API.
- It does not scrape tracking-detail pages by default.
- It does not expose noVNC to your LAN by default.
- It does not install anything into `custom_components/`.

## Requirements

- Docker Compose on a Linux host.
- Home Assistant Container or another HA install that can read a local JSON
  file from its config directory.
- A way to access the Docker host locally, by RDP, SSH tunnel, or console, for
  the first Amazon browser login.

## Directory Layout

Recommended Home Assistant appdata layout:

```text
/config/amazon-orders-ha/
  data/
    status.json
    browser-profile/
```

If your Home Assistant config lives on the Docker host at:

```text
/mnt/2hd/share/docker/appdata/homeassistant
```

then the sidecar data directory would be:

```text
/mnt/2hd/share/docker/appdata/homeassistant/amazon-orders-ha/data
```

## Docker Compose

Standalone example:

```yaml
services:
  amazon-orders-ha:
    container_name: amazon-orders-ha
    build: .
    image: amazon-orders-ha-sidecar:latest
    restart: unless-stopped
    network_mode: host
    env_file:
      - .env
    environment:
      TZ: America/Los_Angeles
    volumes:
      - /path/to/homeassistant/config/amazon-orders-ha/data:/data
```

The included `amazon-orders-ha.yml` is wired for a compose repo that uses
`$DOCKERDIR` and stores the app under Home Assistant appdata.

Build and start:

```sh
docker compose up -d --build amazon-orders-ha
```

Check logs:

```sh
docker logs -f amazon-orders-ha
```

## Environment

Copy `.env.example` to `.env` and adjust as needed:

```env
BROWSER_VISIBLE=true
NOVNC_LISTEN=127.0.0.1
NOVNC_PORT=6080

POLL_INTERVAL_SECONDS=3600
LOGIN_CHECK_INTERVAL_SECONDS=60
AMAZON_TIME_FILTER=last30

AMAZON_INCLUDE_ITEMS=true
AMAZON_INCLUDE_IMAGES=true
AMAZON_INCLUDE_TRACKING_LINK=false

PRUNE_AFTER_DAYS=30
BROWSER_DISK_CACHE_MB=64

HA_WEBHOOK_URL=
HA_POST_ON_CHANGE_ONLY=true
```

Important:

- Do not put your Amazon password in `.env`.
- `NOVNC_LISTEN=127.0.0.1` keeps noVNC local to the Docker host.
- `LOGIN_CHECK_INTERVAL_SECONDS` is used while `needs_login` is true.
- `POLL_INTERVAL_SECONDS` is used after the browser session is authenticated.
- `PRUNE_AFTER_DAYS` removes old cache/runtime files, not login cookies.

## First Login

Start the service, then open the noVNC browser from the Docker host:

```text
http://localhost:6080/vnc.html?autoconnect=true&resize=scale
```

If you are on another machine, use an SSH tunnel:

```sh
ssh -N -o ExitOnForwardFailure=yes \
  -L 127.0.0.1:6080:127.0.0.1:6080 \
  user@docker-host
```

Then open this on your local machine:

```text
http://127.0.0.1:6080/vnc.html?autoconnect=true&resize=scale
```

Inside the noVNC Chromium session:

1. Log into Amazon normally.
2. Complete MFA or CAPTCHA if prompted.
3. Visit:

```text
https://www.amazon.com/your-orders/orders?timeFilter=last30
```

Leave the browser logged in. Closing the noVNC browser tab is fine. Do not log
out of Amazon inside that Chromium profile.

## Home Assistant Sensor

Add this to `configuration.yaml`:

```yaml
command_line: !include command_line.yaml
```

Create `command_line.yaml`:

```yaml
- sensor:
    name: Amazon Packages
    unique_id: amazon_packages
    icon: mdi:package-variant-closed
    command: 'cat /config/amazon-orders-ha/data/status.json'
    scan_interval: 300
    value_template: "{{ value_json.summary.active | default(0) }}"
    json_attributes:
      - ok
      - needs_login
      - browser_url
      - updated_at
      - time_filter
      - summary
      - shipments
      - error
```

Restart Home Assistant after adding the sensor.

The entity will be:

```text
sensor.amazon_packages
```

The sensor state is the active shipment count. Detailed data is stored in
attributes.

## Login-Required Notification

Add these automations to `automations.yaml`:

```yaml
- id: amazon_packages_login_required
  alias: Amazon Packages Login Required
  mode: single
  trigger:
    - platform: state
      entity_id: sensor.amazon_packages
  condition:
    - condition: template
      value_template: "{{ state_attr('sensor.amazon_packages', 'needs_login') == true }}"
  action:
    - action: persistent_notification.create
      data:
        notification_id: amazon_packages_login_required
        title: Amazon Login Required
        message: >-
          Amazon package tracking needs a browser login. Open the sidecar noVNC
          browser and log into Amazon.

- id: amazon_packages_login_resolved
  alias: Amazon Packages Login Resolved
  mode: single
  trigger:
    - platform: state
      entity_id: sensor.amazon_packages
  condition:
    - condition: template
      value_template: >-
        {{ state_attr('sensor.amazon_packages', 'ok') == true
           and state_attr('sensor.amazon_packages', 'needs_login') == false }}
  action:
    - action: persistent_notification.dismiss
      data:
        notification_id: amazon_packages_login_required
```

## Example Output

`status.json` looks like this:

```json
{
  "ok": true,
  "needs_login": false,
  "updated_at": "2026-04-27T22:43:50.525214+00:00",
  "time_filter": "last30",
  "summary": {
    "orders": 10,
    "shipments": 10,
    "active": 1,
    "delivered": 8,
    "delayed": 0,
    "purchased": 1,
    "cancelled": 0,
    "returned": 0,
    "unknown": 0
  },
  "shipments": [
    {
      "order_ref": "a1b2c3d4e5f6",
      "order_date": "April 27, 2026",
      "delivery_status": "Arriving May 7 - May 18",
      "status_category": "active",
      "delivered": false,
      "delayed": false,
      "active": true,
      "items_count": 1,
      "items": [
        {
          "title": "Example item",
          "image_url": "https://m.media-amazon.com/images/I/example.jpg",
          "quantity": 1
        }
      ]
    }
  ]
}
```

`order_ref` is a short hash of the Amazon order number. The raw order number is
not written to `status.json`.

## Dashboard Example

### Custom Card

This repo includes a custom Lovelace card:

```text
www/amazon-packages-card.js
```

Copy it to Home Assistant:

```text
/config/www/amazon-packages-card.js
```

Add it as a Lovelace resource:

```text
/local/amazon-packages-card.js
```

Resource type:

```text
JavaScript Module
```

Then add a Manual card:

```yaml
type: custom:amazon-packages-card
entity: sensor.amazon_packages
title: Amazon Packages
collapsed_items: 3
expanded_items: 10
```

The card shows summary counts, the first three package items, and a button to
expand up to ten package items.

### Markdown Fallback

Simple Markdown card if you do not want a custom card:

```yaml
type: markdown
content: >-
  {% set summary = state_attr('sensor.amazon_packages', 'summary') or {} %}
  {% set shipments = state_attr('sensor.amazon_packages', 'shipments') or [] %}

  ## Amazon

  Active: {{ summary.active | default(0) }}
  Delivered: {{ summary.delivered | default(0) }}
  Delayed: {{ summary.delayed | default(0) }}

  {% for shipment in shipments %}
  **{{ shipment.delivery_status }}**
  {% for item in shipment.items or [] %}
  - {{ item.title }}
  {% endfor %}
  {% endfor %}
```

## Troubleshooting

Check the sidecar:

```sh
docker ps --filter name=amazon-orders-ha
docker logs --tail 100 amazon-orders-ha
```

Check noVNC from the Docker host:

```sh
curl -I http://127.0.0.1:6080/vnc.html
```

Expected:

```text
HTTP/1.1 200 OK
```

Check the HA JSON file:

```sh
cat /path/to/homeassistant/config/amazon-orders-ha/data/status.json
```

If `needs_login` is true, open noVNC and log into Amazon again.

If noVNC works on the Docker host but not from another machine, use an SSH
tunnel and make sure the local port is actually listening:

```sh
ss -ltnp | grep 6080
curl -I http://127.0.0.1:6080/vnc.html
```

If the sidecar is authenticated but returns zero shipments, Amazon probably
changed the orders-page markup or the selected `AMAZON_TIME_FILTER` has no
orders.

## Security Notes

- The persistent Chromium profile contains Amazon login cookies. Treat the
  `/data/browser-profile` directory as sensitive.
- noVNC is intentionally bound to `127.0.0.1` and has no password by default.
  Use RDP into the host or an SSH tunnel.
- Do not expose noVNC directly to the internet.
- Do not put this behind a public reverse proxy unless you add real
  authentication and TLS.
- Item titles and images are exposed to Home Assistant attributes by default.
  Set `AMAZON_INCLUDE_ITEMS=false` or `AMAZON_INCLUDE_IMAGES=false` if that is
  too much detail for your dashboard.

## Development Notes

The parser intentionally reads only the Amazon orders list page. It does not
click into package tracking details. The CSS selectors are best-effort and may
need updates if Amazon changes the page.

This project is useful as a Docker sidecar. A HACS integration is possible
later, but the browser/session owner should remain outside Home Assistant.
