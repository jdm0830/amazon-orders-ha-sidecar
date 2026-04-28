import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright


LOGGER = logging.getLogger("amazon-packages")

DATA_DIR = Path(os.getenv("AMAZON_DATA_DIR", "/data"))
PROFILE_DIR = Path(os.getenv("AMAZON_BROWSER_PROFILE", str(DATA_DIR / "browser-profile")))
STATUS_PATH = Path(os.getenv("AMAZON_STATUS_OUTPUT", str(DATA_DIR / "status.json")))
FINGERPRINT_PATH = Path(os.getenv("AMAZON_FINGERPRINT_PATH", str(DATA_DIR / "last_fingerprint")))

CHROMIUM_PATH = os.getenv("CHROMIUM_PATH", "/usr/bin/chromium")
NOVNC_URL = os.getenv("NOVNC_PUBLIC_URL", "http://localhost:6080/vnc.html?autoconnect=true&resize=scale")


def env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if not value:
        return default
    return int(value)


def clean_text(value: Any) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    return text or None


def order_ref(order_number: str | None) -> str | None:
    if not order_number:
        return None
    salt = os.getenv("AMAZON_HASH_SALT", "amazon-orders-ha-sidecar")
    return hashlib.sha256(f"{salt}:{order_number}".encode("utf-8")).hexdigest()[:12]


def classify_status(status: str | None) -> dict[str, Any]:
    normalized = (status or "").lower()
    category = "unknown"

    if "delivered" in normalized:
        category = "delivered"
    elif any(token in normalized for token in [
        "delayed",
        "running late",
        "late",
        "problem",
        "unable",
        "attempted",
        "undeliverable",
        "lost",
        "action required",
    ]):
        category = "delayed"
    elif "cancel" in normalized:
        category = "cancelled"
    elif "return" in normalized or "refund" in normalized:
        category = "returned"
    elif "purchased at" in normalized:
        category = "purchased"
    elif any(token in normalized for token in [
        "arriving",
        "out for delivery",
        "shipped",
        "on the way",
        "ordered",
    ]):
        category = "active"

    return {
        "status_category": category,
        "delivered": category == "delivered",
        "delayed": category == "delayed",
        "active": category == "active",
    }


def order_history_url() -> str:
    time_filter = os.getenv("AMAZON_TIME_FILTER", "last30")
    return f"https://www.amazon.com/your-orders/orders?timeFilter={time_filter}"


def start_process(args: list[str], name: str) -> subprocess.Popen:
    LOGGER.info("Starting %s.", name)
    return subprocess.Popen(args)


def start_visible_browser_stack() -> list[subprocess.Popen]:
    display = os.getenv("DISPLAY", ":99")
    os.environ["DISPLAY"] = display

    width = os.getenv("BROWSER_WIDTH", "1365")
    height = os.getenv("BROWSER_HEIGHT", "900")
    depth = os.getenv("BROWSER_DEPTH", "24")
    vnc_port = os.getenv("VNC_PORT", "5900")
    novnc_port = os.getenv("NOVNC_PORT", "6080")
    novnc_listen = os.getenv("NOVNC_LISTEN", "127.0.0.1")
    novnc_web = os.getenv("NOVNC_WEB", "/usr/share/novnc")

    processes = [
        start_process(
            ["Xvfb", display, "-screen", "0", f"{width}x{height}x{depth}", "-nolisten", "tcp"],
            "Xvfb",
        )
    ]
    time.sleep(1)
    processes.append(start_process(["fluxbox"], "fluxbox"))
    processes.append(
        start_process(
            [
                "x11vnc",
                "-display",
                display,
                "-forever",
                "-shared",
                "-nopw",
                "-localhost",
                "-noxdamage",
                "-rfbport",
                vnc_port,
            ],
            "x11vnc",
        )
    )
    processes.append(
        start_process(
            ["websockify", "--web", novnc_web, f"{novnc_listen}:{novnc_port}", f"localhost:{vnc_port}"],
            "noVNC",
        )
    )
    LOGGER.info("Manual login browser will be available at %s", NOVNC_URL)
    return processes


def prune_path(path: Path, cutoff: float) -> int:
    removed = 0
    if not path.exists():
        return removed

    for child in sorted(path.rglob("*"), key=lambda item: len(item.parts), reverse=True):
        try:
            if child.is_file() and child.stat().st_mtime < cutoff:
                child.unlink()
                removed += 1
            elif child.is_dir():
                try:
                    child.rmdir()
                except OSError:
                    pass
        except FileNotFoundError:
            pass
    return removed


def prune_runtime_data() -> None:
    days = env_int("PRUNE_AFTER_DAYS", 30)
    if days <= 0:
        return

    cutoff = time.time() - (days * 86400)
    candidates = [
        DATA_DIR / "snapshots",
        DATA_DIR / "tmp",
        PROFILE_DIR / "Default" / "Cache",
        PROFILE_DIR / "Default" / "Code Cache",
        PROFILE_DIR / "Default" / "GPUCache",
        PROFILE_DIR / "Default" / "DawnCache",
        PROFILE_DIR / "Default" / "Service Worker" / "CacheStorage",
        PROFILE_DIR / "Default" / "Service Worker" / "ScriptCache",
        PROFILE_DIR / "GrShaderCache",
        PROFILE_DIR / "ShaderCache",
    ]
    removed = sum(prune_path(path, cutoff) for path in candidates)
    if removed:
        LOGGER.info("Pruned %s runtime/cache files older than %s days.", removed, days)


def login_needed(page: Any) -> bool:
    url = page.url.lower()
    if "signin" in url or "/ap/" in url:
        return True

    selectors = [
        "form[name='signIn']",
        "input#ap_email",
        "input#ap_password",
        "form[action*='validateCaptcha']",
        "input[id^='captchacharacters']",
    ]
    return any(page.locator(selector).count() > 0 for selector in selectors)


def parse_orders(page: Any) -> list[dict[str, Any]]:
    return page.evaluate(
        """
        () => {
          const text = (node) => (node && node.innerText || "").replace(/\\s+/g, " ").trim();
          const attr = (node, name) => node ? (node.getAttribute(name) || "") : "";
          const firstText = (root, selectors) => {
            for (const selector of selectors) {
              for (const node of root.querySelectorAll(selector)) {
                const value = text(node);
                if (value) return value;
              }
            }
            return null;
          };
          const firstAttr = (root, selectors, name) => {
            for (const selector of selectors) {
              for (const node of root.querySelectorAll(selector)) {
                const value = attr(node, name);
                if (value) return value;
              }
            }
            return null;
          };
          const absoluteUrl = (value) => {
            if (!value) return null;
            try { return new URL(value, window.location.origin).toString(); }
            catch (_) { return value; }
          };
          const cleanTitle = (value) => {
            if (!value) return null;
            return value
              .replace(/^\\s*Image(?: Unavailable)?\\s*/i, "")
              .replace(/^\\s*Product image\\s*/i, "")
              .replace(/\\s+/g, " ")
              .trim() || null;
          };
          const orderNumberFrom = (root) => {
            const all = text(root);
            const match = all.match(/\\b\\d{3}-\\d{7}-\\d{7}\\b/);
            if (match) return match[0];
            const raw = firstText(root, [
              "[data-component='orderId']",
              "[data-component='briefOrderInfo'] div.a-column",
              ".order-date-invoice-item bdi",
              ".order-date-invoice-item span[dir='ltr']",
              ".yohtmlc-order-id bdi",
              ".yohtmlc-order-id span[dir='ltr']"
            ]);
            if (!raw) return null;
            const fallback = raw.match(/\\b\\d{3}-\\d{7}-\\d{7}\\b/);
            return fallback ? fallback[0] : raw.replace(/^.*#\\s*/, "").trim();
          };
          const orderDateFrom = (root) => {
            const value = firstText(root, [
              "[data-component='orderDate']",
              "span.order-date-invoice-item",
              "[data-component='briefOrderInfo'] div.a-column",
              "div.order-header div.a-column:first-child"
            ]);
            return value ? value.replace(/^ORDER PLACED\\s*/i, "").replace(/Order #.*$/i, "").trim() : null;
          };
          const itemFromNode = (node) => {
            const img = node.querySelector("img");
            const title = cleanTitle(
              firstText(node, [
                "[data-component='itemTitle']",
                ".yohtmlc-item a",
                ".yohtmlc-product-title",
                "a.a-link-normal[href*='/dp/']"
              ]) || attr(img, "alt")
            );
            const imageUrl = absoluteUrl(
              attr(img, "data-a-hires") ||
              attr(img, "data-old-hires") ||
              attr(img, "src")
            );
            const quantityText = firstText(node, [".od-item-view-qty", "span.item-view-qty", "span.product-image__qty"]);
            const quantityMatch = quantityText && quantityText.match(/\\d+/);
            if (!title && !imageUrl) return null;
            return {
              title,
              image_url: imageUrl,
              quantity: quantityMatch ? Number(quantityMatch[0]) : null
            };
          };
          const cards = Array.from(document.querySelectorAll("div.order-card, div.order"));
          const results = [];

          for (const card of cards) {
            const orderNumber = orderNumberFrom(card);
            const orderDate = orderDateFrom(card);
            const detailLink = absoluteUrl(firstAttr(card, ["a.yohtmlc-order-details-link"], "href"));
            const shipmentNodes = Array.from(card.querySelectorAll(
              "[data-component='orderCard'] [data-component='shipments'] .a-box, div.shipment, div.delivery-box"
            ));
            const scopedShipments = shipmentNodes.length ? shipmentNodes : [card];

            for (const shipment of scopedShipments) {
              const status = firstText(shipment, [
                "div.js-shipment-info-container div.a-row",
                "span.delivery-box__primary-text",
                ".yohtmlc-shipment-status-primaryText",
                ".od-status-message"
              ]);
              let itemNodes = Array.from(shipment.querySelectorAll(
                "[data-component='purchasedItems'] .a-fixed-left-grid, div:has(> div.yohtmlc-item), div.yohtmlc-item, .item-box"
              ));
              if (!itemNodes.length) {
                itemNodes = Array.from(card.querySelectorAll(
                  "[data-component='purchasedItems'] .a-fixed-left-grid, div.yohtmlc-item, .item-box"
                ));
              }
              const items = itemNodes.map(itemFromNode).filter(Boolean);
              if (!status && !items.length) continue;

              results.push({
                order_number: orderNumber,
                order_date: orderDate,
                order_details_link: detailLink,
                delivery_status: status,
                tracking_link: absoluteUrl(firstAttr(shipment, ["span.track-package-button a", "a[href*='ship-track?itemId=']"], "href")),
                items
              });
            }
          }
          return results;
        }
        """
    )


def collect_payload(page: Any) -> dict[str, Any]:
    time_filter = os.getenv("AMAZON_TIME_FILTER", "last30")
    include_items = env_bool("AMAZON_INCLUDE_ITEMS", True)
    include_images = env_bool("AMAZON_INCLUDE_IMAGES", True)
    include_tracking_link = env_bool("AMAZON_INCLUDE_TRACKING_LINK", False)

    page.goto(order_history_url(), wait_until="domcontentloaded", timeout=90000)
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except PlaywrightTimeoutError:
        pass

    if login_needed(page):
        return {
            "ok": False,
            "needs_login": True,
            "browser_url": NOVNC_URL,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "time_filter": time_filter,
            "error": {
                "type": "NeedsBrowserLogin",
                "message": "Open the noVNC browser and log into Amazon. The sidecar will reuse that browser profile.",
            },
            "summary": {
                "orders": 0,
                "shipments": 0,
                "active": 0,
                "delivered": 0,
                "delayed": 0,
                "purchased": 0,
                "cancelled": 0,
                "returned": 0,
                "unknown": 0,
            },
            "shipments": [],
        }

    shipments: list[dict[str, Any]] = []
    raw_shipments = parse_orders(page)
    for raw in raw_shipments:
        order_number = clean_text(raw.get("order_number"))
        status = clean_text(raw.get("delivery_status"))
        items = []
        for item in raw.get("items") or []:
            title = clean_text(item.get("title"))
            image_url = clean_text(item.get("image_url"))
            if title or image_url:
                entry = {
                    "title": title,
                    "quantity": item.get("quantity"),
                }
                if include_images:
                    entry["image_url"] = image_url
                items.append(entry)

        entry: dict[str, Any] = {
            "order_ref": order_ref(order_number),
            "order_date": clean_text(raw.get("order_date")),
            "order_details_link": clean_text(raw.get("order_details_link")),
            "delivery_status": status,
            "items_count": len(items),
        }
        entry.update(classify_status(status))
        if include_items:
            entry["items"] = items
        if include_tracking_link:
            entry["tracking_link"] = clean_text(raw.get("tracking_link"))
        shipments.append(entry)

    category_counts: dict[str, int] = {
        "active": 0,
        "delivered": 0,
        "delayed": 0,
        "purchased": 0,
        "cancelled": 0,
        "returned": 0,
        "unknown": 0,
    }
    for shipment in shipments:
        category = shipment.get("status_category") or "unknown"
        category_counts[category] = category_counts.get(category, 0) + 1

    order_refs = {item.get("order_ref") for item in shipments if item.get("order_ref")}

    return {
        "ok": True,
        "needs_login": False,
        "browser_url": NOVNC_URL,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "time_filter": time_filter,
        "summary": {
            "orders": len(order_refs),
            "shipments": len(shipments),
            **category_counts,
        },
        "shipments": shipments,
    }


def error_payload(exc: Exception) -> dict[str, Any]:
    return {
        "ok": False,
        "needs_login": False,
        "browser_url": NOVNC_URL,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "error": {
            "type": exc.__class__.__name__,
            "message": str(exc),
        },
        "summary": {
            "orders": 0,
            "shipments": 0,
            "active": 0,
            "delivered": 0,
            "delayed": 0,
            "purchased": 0,
            "cancelled": 0,
            "returned": 0,
            "unknown": 0,
        },
        "shipments": [],
    }


def stable_fingerprint(payload: dict[str, Any]) -> str:
    stable_payload = dict(payload)
    stable_payload.pop("updated_at", None)
    encoded = json.dumps(stable_payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def write_payload(payload: dict[str, Any]) -> None:
    STATUS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = STATUS_PATH.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp_path.replace(STATUS_PATH)


def post_webhook(payload: dict[str, Any], fingerprint: str) -> None:
    webhook_url = os.getenv("HA_WEBHOOK_URL")
    if not webhook_url:
        return

    post_on_change_only = env_bool("HA_POST_ON_CHANGE_ONLY", True)
    previous = FINGERPRINT_PATH.read_text(encoding="utf-8").strip() if FINGERPRINT_PATH.exists() else None
    if post_on_change_only and previous == fingerprint:
        LOGGER.info("Payload unchanged; skipping webhook post.")
        return

    response = requests.post(webhook_url, json=payload, timeout=15)
    response.raise_for_status()

    FINGERPRINT_PATH.parent.mkdir(parents=True, exist_ok=True)
    FINGERPRINT_PATH.write_text(fingerprint + "\n", encoding="utf-8")
    LOGGER.info("Posted update to Home Assistant webhook.")


def publish_payload(payload: dict[str, Any]) -> bool:
    fingerprint = stable_fingerprint(payload)
    write_payload(payload)
    post_webhook(payload, fingerprint)
    return bool(payload.get("ok"))


def browser_args() -> list[str]:
    cache_size_mb = env_int("BROWSER_DISK_CACHE_MB", 64)
    return [
        "--no-sandbox",
        "--disable-dev-shm-usage",
        f"--disk-cache-size={cache_size_mb * 1024 * 1024}",
        "--disable-blink-features=AutomationControlled",
    ]


def launch_context(playwright: Any, visible: bool) -> Any:
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    return playwright.chromium.launch_persistent_context(
        str(PROFILE_DIR),
        executable_path=CHROMIUM_PATH,
        headless=not visible,
        viewport={
            "width": env_int("BROWSER_WIDTH", 1365),
            "height": env_int("BROWSER_HEIGHT", 900),
        },
        args=browser_args(),
        locale=os.getenv("BROWSER_LOCALE", "en-US"),
        timezone_id=os.getenv("TZ", "America/Los_Angeles"),
    )


def run_service() -> int:
    visible = env_bool("BROWSER_VISIBLE", True)
    poll_interval = env_int("POLL_INTERVAL_SECONDS", 3600)
    login_check_interval = env_int("LOGIN_CHECK_INTERVAL_SECONDS", 60)
    run_once_only = env_bool("RUN_ONCE", False)

    if visible:
        start_visible_browser_stack()

    prune_runtime_data()
    with sync_playwright() as playwright:
        context = launch_context(playwright, visible)
        page = context.pages[0] if context.pages else context.new_page()

        while True:
            try:
                payload = collect_payload(page)
            except (PlaywrightError, requests.RequestException, RuntimeError) as exc:
                LOGGER.exception("Amazon browser polling failed.")
                payload = error_payload(exc)
            except Exception as exc:
                LOGGER.exception("Unexpected Amazon browser polling failure.")
                payload = error_payload(exc)

            ok = publish_payload(payload)
            prune_runtime_data()

            if run_once_only:
                context.close()
                return 0 if ok else 1

            sleep_for = login_check_interval if payload.get("needs_login") else poll_interval
            LOGGER.info("Next Amazon package check in %s seconds.", sleep_for)
            time.sleep(sleep_for)


def main() -> int:
    logging.basicConfig(
        level=os.getenv("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    return run_service()


if __name__ == "__main__":
    sys.exit(main())
