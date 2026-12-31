"""Check the review console in headless Chrome with the keyboard, then save the README screenshots.

Starts the same disposable demo as `scripts.demo_local`. With `--ollama-port` it opens the invoice whose contract wording only
the local model can read. Without a model it opens the price variance.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import secrets
import subprocess
import tempfile
import time
import urllib.request
from contextlib import suppress
from pathlib import Path
from types import SimpleNamespace

from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

from scripts import demo_local as demo


ENTER, TAB = 13, 9


def _wait(check, description: str, seconds: float = 25):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            result = check()
            if result:
                return result
        except OSError:
            pass
        time.sleep(0.25)
    raise RuntimeError(f"Timed out waiting for {description}")


def _require(condition, description: str) -> None:
    if not condition:
        raise RuntimeError(f"Browser check failed: {description}")


class Browser:
    """A small Chrome DevTools client for one page."""

    def __init__(self, connection) -> None:
        self.connection = connection
        self.counter = 0

    def run(self, method: str, **parameters) -> dict:
        self.counter += 1
        self.connection.send(json.dumps({"id": self.counter, "method": method, "params": parameters}))
        while True:
            reply = json.loads(self.connection.recv(timeout=15))
            if reply.get("id") == self.counter:
                _require("error" not in reply, method)
                return reply["result"]

    def js(self, expression: str):
        result = self.run("Runtime.evaluate", expression=expression, returnByValue=True)
        _require("exceptionDetails" not in result, "page script")
        return result["result"].get("value")

    def press(self, key: str, code: int) -> None:
        details = {"key": key, "code": key, "windowsVirtualKeyCode": code, "nativeVirtualKeyCode": code}
        text = {"text": "\r", "unmodifiedText": "\r"} if code == ENTER else {}
        self.run("Input.dispatchKeyEvent", type="keyDown" if text else "rawKeyDown", **text, **details)
        self.run("Input.dispatchKeyEvent", type="keyUp", **details)

    def size(self, width: int, height: int, *, mobile: bool = False) -> None:
        self.run("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=mobile)

    def open(self, url: str, heading: str) -> None:
        self.run("Page.navigate", url=url)
        _wait(lambda: self.js(f"document.readyState === 'complete' && document.querySelector('h1')?.textContent === {json.dumps(heading)}"),
              heading)

    def image(self) -> bytes:
        """Capture the whole page, so that no evidence is cut off below the window."""
        height = self.js("document.documentElement.scrollHeight")
        self.size(1366, max(700, height))
        data = self.run("Page.captureScreenshot", format="png", fromSurface=True)["data"]
        self.size(1366, 900)
        return base64.b64decode(data)


def _sign_in(browser: Browser, origin: str, password: str) -> None:
    browser.run("Page.navigate", url=origin)
    _wait(lambda: browser.js("document.activeElement?.name === 'user'"), "the sign-in form")
    browser.run("Input.insertText", text="manager")
    browser.press("Tab", TAB)
    _require(browser.js("document.activeElement.name === 'password'"), "Tab moves to the password")
    browser.run("Input.insertText", text=password)
    browser.press("Tab", TAB)
    _require(browser.js("document.activeElement.textContent.trim() === 'Sign in'"), "Tab moves to the button")
    browser.press("Enter", ENTER)
    _wait(lambda: browser.js("document.querySelector('h1')?.textContent === 'Invoice cases'"), "the case queue")


def _review(browser: Browser, origin: str, use_model: bool) -> dict[str, bytes]:
    invoice = "INV-WORDING" if use_model else "INV-VARIANCE"

    def assessed():
        browser.open(origin, "Invoice cases")
        rows = browser.js("""Array.from(document.querySelectorAll('tbody tr')).map(row => ({
            invoice: row.querySelector('a')?.textContent, url: row.querySelector('a')?.href,
            state: row.querySelector('.status')?.dataset.state}))""")
        found = next((row for row in rows if row["invoice"] == invoice), None)
        _require(found is None or found["state"] != "NEEDS_HUMAN", f"{invoice} must reach a proposal")
        settled = all(row["state"] in {"AWAITING_APPROVAL", "NEEDS_HUMAN", "CLOSED"} for row in rows)
        return found if found and settled else None

    case = _wait(assessed, f"the {invoice} proposal", 45)
    images = {"review-queue": browser.image()}
    browser.open(case["url"], invoice)
    if use_model:
        page = browser.js("document.querySelector('main').innerText")
        for text in (f"CT-{demo.WORDING_VENDOR[2:]}-BASE §5.1", "Page 1", "Local model, checked by code", "more than 3 days"):
            _require(text in page, f"the case page shows {text!r}")
    images["review-approval"] = browser.image()

    browser.size(390, 844, mobile=True)
    _wait(lambda: browser.js("document.documentElement.clientWidth === 390"), "the narrow layout", 5)
    _require(browser.js("document.documentElement.scrollWidth <= 390"), "the narrow layout does not scroll sideways")
    browser.size(1366, 900)

    browser.js("document.querySelector('button[formaction$=\"/approve\"]').focus()")
    browser.press("Enter", ENTER)
    time.sleep(1)

    def closed():
        browser.open(case["url"], invoice)
        return browser.js("document.querySelector('.status')?.dataset.state === 'CLOSED' && !!document.querySelector('aside code')")

    _wait(closed, "the verified ERP action")
    images["verified-action"] = browser.image()
    return images


def _preview(origin: str, args, directory: Path, password: str) -> dict[str, bytes]:
    port = demo._available_port()
    command = [str(args.chrome), "--headless=new", "--disable-gpu", f"--user-data-dir={directory / 'chrome'}",
               f"--remote-debugging-port={port}", "--disable-background-networking", "--disable-extensions", "--disable-sync",
               "--no-first-run", "--no-default-browser-check", "--no-proxy-server", "about:blank"]
    environment = dict(os.environ, TEMP=str(directory), TMP=str(directory))
    with (directory / "chrome.log").open("wb") as log:
        chrome = subprocess.Popen(command, env=environment, stdout=log, stderr=log)
        try:
            def endpoint():
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=2) as response:
                    return next((tab["webSocketDebuggerUrl"] for tab in json.load(response) if tab["type"] == "page"), None)

            with connect(_wait(endpoint, "Chrome", 15), open_timeout=5, max_size=16_000_000) as connection:
                browser = Browser(connection)
                browser.size(1366, 900)
                _sign_in(browser, origin, password)
                images = _review(browser, origin, args.ollama_port is not None)
                # Chrome closes its helper processes itself, and the socket can drop before it replies.
                with suppress(ConnectionClosed):
                    browser.run("Browser.close")
            return images
        finally:
            try:
                chrome.wait(timeout=8)
            except subprocess.TimeoutExpired:
                chrome.kill()
                chrome.wait(timeout=5)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--postgres-bin", required=True, type=Path)
    parser.add_argument("--chrome", required=True, type=Path, help="Path to a Chrome or Chromium executable")
    parser.add_argument("--dotnet", default=os.getenv("AUTOOPS_DOTNET", "dotnet"))
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--ollama-port", type=int)
    parser.add_argument("--models-dir", type=Path, default=demo.ROOT / ".local" / "embedding-models")
    parser.add_argument("--output", type=Path, default=demo.ROOT / "docs" / "screenshots")
    args = parser.parse_args()
    passwords = {user: secrets.token_urlsafe(24) for user in ("manager", "controller", "viewer")}
    options = SimpleNamespace(postgres_bin=args.postgres_bin, dotnet=args.dotnet, port=None, ollama_port=args.ollama_port,
                              ollama_model=None, models_dir=args.models_dir, smoke=False)
    images: dict[str, bytes] = {}

    with tempfile.TemporaryDirectory(prefix="autoops-capture-", dir=args.work_dir) as temporary:
        directory = Path(temporary)

        demo._demo(options, directory, passwords,
                   on_ready=lambda origin: images.update(_preview(origin, args, directory, passwords["manager"])))
    _require(len(images) == 3, "three screenshots")
    args.output.mkdir(parents=True, exist_ok=True)
    prefix = "" if args.ollama_port is not None else "rules-"
    for name, image in images.items():
        (args.output / f"{prefix}{name}.png").write_bytes(image)
    print("Browser check passed: keyboard sign-in and approval, narrow layout, and ERP read-back.")


if __name__ == "__main__":
    main()
