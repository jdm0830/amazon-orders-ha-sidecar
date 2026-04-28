class AmazonPackagesCard extends HTMLElement {
  setConfig(config) {
    this.config = {
      entity: "sensor.amazon_packages",
      title: "Amazon Packages",
      collapsed_items: 3,
      expanded_items: 10,
      title_max_chars: 30,
      image_size: 46,
      show_delivered: true,
      ...config,
    };
    this.expanded = false;
  }

  set hass(hass) {
    this._hass = hass;
    this.render();
  }

  getCardSize() {
    return this.expanded ? 10 : 6;
  }

  getGridOptions() {
    return {
      columns: "full",
      min_columns: 6,
    };
  }

  render() {
    if (!this.config || !this._hass) return;

    const entity = this._hass.states[this.config.entity];
    if (!entity) {
      this.innerHTML = `<ha-card><div class="apc-empty">Entity not found: ${this.escape(this.config.entity)}</div></ha-card>`;
      return;
    }

    const attrs = entity.attributes || {};
    const summary = attrs.summary || {};
    const shipments = Array.isArray(attrs.shipments) ? attrs.shipments : [];
    const needsLogin = attrs.needs_login === true;
    const ordered = shipments.filter((shipment) => shipment.status_category === "active" || shipment.delayed === true);
    const delivered = shipments.filter((shipment) => shipment.status_category === "delivered");
    const other = shipments.filter((shipment) => !ordered.includes(shipment) && !delivered.includes(shipment));
    const flattened = [
      ...this.flattenShipments(ordered, "Ordered"),
      ...(this.config.show_delivered ? this.flattenShipments(delivered, "Delivered") : []),
      ...this.flattenShipments(other, "Other"),
    ];

    const limit = this.expanded ? this.config.expanded_items : this.config.collapsed_items;
    const visibleItems = flattened.slice(0, limit);
    const remaining = Math.max(flattened.length - limit, 0);
    const updated = attrs.updated_at ? new Date(attrs.updated_at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) : "";

    this.innerHTML = `
      <ha-card>
        <style>
          .apc-card {
            padding: 14px 16px 12px;
          }

          ha-card {
            width: 100%;
          }

          .apc-header {
            align-items: center;
            display: flex;
            gap: 12px;
            justify-content: space-between;
            margin-bottom: 12px;
          }

          .apc-title {
            font-size: 18px;
            font-weight: 600;
            line-height: 1.2;
          }

          .apc-updated {
            color: var(--secondary-text-color);
            font-size: 12px;
            white-space: nowrap;
          }

          .apc-summary {
            display: grid;
            gap: 8px;
            grid-template-columns: repeat(3, minmax(0, 1fr));
            margin-bottom: 12px;
          }

          .apc-stat {
            background: var(--secondary-background-color);
            border-radius: 8px;
            padding: 8px 10px;
          }

          .apc-stat-value {
            font-size: 20px;
            font-weight: 650;
            line-height: 1;
          }

          .apc-stat-label {
            color: var(--secondary-text-color);
            font-size: 11px;
            margin-top: 4px;
            text-transform: uppercase;
          }

          .apc-warning {
            background: rgba(255, 193, 7, 0.16);
            border-radius: 8px;
            color: var(--primary-text-color);
            margin-bottom: 12px;
            padding: 10px;
          }

          .apc-list {
            display: flex;
            flex-direction: column;
            gap: 8px;
          }

          .apc-item {
            align-items: center;
            border-top: 1px solid var(--divider-color);
            display: grid;
            gap: 10px;
            grid-template-columns: var(--apc-image-size, 46px) minmax(0, 1fr) auto;
            padding-top: 8px;
          }

          .apc-item:first-child {
            border-top: 0;
            padding-top: 0;
          }

          .apc-image {
            align-items: center;
            background: var(--secondary-background-color);
            border-radius: 8px;
            display: flex;
            height: var(--apc-image-size, 46px);
            justify-content: center;
            overflow: hidden;
            width: var(--apc-image-size, 46px);
          }

          .apc-image img {
            height: calc(var(--apc-image-size, 46px) - 4px);
            max-width: calc(var(--apc-image-size, 46px) - 4px);
            object-fit: contain;
            width: auto;
          }

          .apc-name {
            font-size: 13px;
            font-weight: 500;
            line-height: 1.25;
            overflow: hidden;
            overflow-wrap: anywhere;
          }

          .apc-meta {
            color: var(--secondary-text-color);
            font-size: 12px;
            line-height: 1.25;
            margin-top: 3px;
          }

          .apc-badge {
            border-radius: 999px;
            font-size: 11px;
            line-height: 1;
            padding: 6px 8px;
            white-space: nowrap;
          }

          .apc-badge.active {
            background: rgba(33, 150, 243, 0.16);
            color: var(--primary-text-color);
          }

          .apc-badge.delivered {
            background: rgba(76, 175, 80, 0.16);
            color: var(--primary-text-color);
          }

          .apc-badge.delayed {
            background: rgba(244, 67, 54, 0.16);
            color: var(--primary-text-color);
          }

          .apc-badge.other,
          .apc-badge.purchased,
          .apc-badge.unknown {
            background: var(--secondary-background-color);
            color: var(--secondary-text-color);
          }

          .apc-toggle {
            align-items: center;
            background: transparent;
            border: 0;
            color: var(--primary-color);
            cursor: pointer;
            display: flex;
            font: inherit;
            font-size: 13px;
            justify-content: center;
            margin-top: 10px;
            padding: 8px;
            width: 100%;
          }

          .apc-empty {
            color: var(--secondary-text-color);
            padding: 16px;
          }

          @media (max-width: 420px) {
            .apc-summary {
              grid-template-columns: repeat(3, minmax(0, 1fr));
            }

            .apc-item {
              grid-template-columns: 42px minmax(0, 1fr);
            }

            .apc-badge {
              grid-column: 2;
              justify-self: start;
            }
          }
        </style>
        <div class="apc-card" style="--apc-image-size: ${this.number(this.config.image_size, 46)}px;">
          <div class="apc-header">
            <div class="apc-title">${this.escape(this.config.title)}</div>
            ${updated ? `<div class="apc-updated">Updated ${this.escape(updated)}</div>` : ""}
          </div>

          <div class="apc-summary">
            ${this.stat(summary.active, "Active")}
            ${this.stat(summary.delivered, "Delivered")}
            ${this.stat(summary.delayed, "Delayed")}
          </div>

          ${needsLogin ? this.loginWarning(attrs.browser_url) : ""}
          ${visibleItems.length ? `<div class="apc-list">${visibleItems.map((item) => this.itemRow(item)).join("")}</div>` : `<div class="apc-empty">No packages found.</div>`}
          ${flattened.length > this.config.collapsed_items ? this.toggleButton(remaining) : ""}
        </div>
      </ha-card>
    `;

    const toggle = this.querySelector(".apc-toggle");
    if (toggle) {
      toggle.addEventListener("click", () => {
        this.expanded = !this.expanded;
        this.render();
      });
    }
  }

  flattenShipments(shipments, group) {
    return shipments.flatMap((shipment) => {
      const items = Array.isArray(shipment.items) ? shipment.items : [];
      if (!items.length) {
        return [{ shipment, item: null, group }];
      }
      return items.map((item) => ({ shipment, item, group }));
    });
  }

  stat(value, label) {
    return `
      <div class="apc-stat">
        <div class="apc-stat-value">${Number(value || 0)}</div>
        <div class="apc-stat-label">${this.escape(label)}</div>
      </div>
    `;
  }

  loginWarning(browserUrl) {
    const url = browserUrl || "http://localhost:6080/vnc.html?autoconnect=true&resize=scale";
    return `
      <div class="apc-warning">
        Amazon login required. Open the sidecar browser and log into Amazon.
        <div class="apc-meta">${this.escape(url)}</div>
      </div>
    `;
  }

  itemRow(entry) {
    const shipment = entry.shipment || {};
    const item = entry.item || {};
    const category = shipment.delayed ? "delayed" : shipment.status_category || "unknown";
    const rawTitle = item.title || entry.group || "Package";
    const title = this.truncate(rawTitle, this.config.title_max_chars);
    const imageUrl = item.image_url;
    const status = shipment.delivery_status || category;
    const date = shipment.order_date ? `Order ${shipment.order_date}` : entry.group;

    return `
      <div class="apc-item">
        <div class="apc-image">
          ${imageUrl ? `<img src="${this.escapeAttr(imageUrl)}" alt="">` : ""}
        </div>
        <div>
          <div class="apc-name" title="${this.escapeAttr(rawTitle)}">${this.escape(title)}</div>
          <div class="apc-meta">${this.escape(status)}${date ? ` · ${this.escape(date)}` : ""}</div>
        </div>
        <div class="apc-badge ${this.escapeAttr(category)}">${this.escape(this.labelFor(category))}</div>
      </div>
    `;
  }

  toggleButton(remaining) {
    const label = this.expanded ? "Show fewer" : `Show ${remaining} more`;
    return `<button class="apc-toggle" type="button">${this.escape(label)}</button>`;
  }

  labelFor(category) {
    const labels = {
      active: "Ordered",
      delivered: "Delivered",
      delayed: "Delayed",
      purchased: "Purchased",
      cancelled: "Cancelled",
      returned: "Returned",
      unknown: "Unknown",
    };
    return labels[category] || "Other";
  }

  truncate(value, maxChars) {
    const text = String(value || "");
    const limit = this.number(maxChars, 30);
    if (limit <= 0 || text.length <= limit) return text;
    return `${text.slice(0, Math.max(limit - 1, 1)).trimEnd()}…`;
  }

  number(value, fallback) {
    const number = Number(value);
    return Number.isFinite(number) ? number : fallback;
  }

  escape(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#039;");
  }

  escapeAttr(value) {
    return this.escape(value).replace(/`/g, "&#096;");
  }
}

customElements.define("amazon-packages-card", AmazonPackagesCard);

window.customCards = window.customCards || [];
window.customCards.push({
  type: "amazon-packages-card",
  name: "Amazon Packages Card",
  description: "Displays Amazon package status from sensor.amazon_packages.",
});
