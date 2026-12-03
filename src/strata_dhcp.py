#!/usr/bin/env python3
from __future__ import annotations

import _thread
import argparse
import csv
import ipaddress
import os
import re
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse


COUNT = re.compile(r"^Reserved Lists\s*\(\s*(\d+)\s*\)$")
CELL = 'td, [role="cell"], [role="gridcell"]'
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent  # the tool folder: launchers, README, logs


def app_data_dir() -> Path:
    """Per-user folder for the Chrome profile, kept out of iCloud Drive / OneDrive."""
    if sys.platform == "win32":
        # Not %LOCALAPPDATA%: Microsoft Store Python silently redirects writes there
        # into its own package folder, so other programs cannot find them.
        return Path(os.environ.get("USERPROFILE") or Path.home()) / "StrataDHCP"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "StrataDHCP"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "StrataDHCP"


def interactive() -> bool:
    """True in a terminal, and when the GUI drives the script through pipes (Windows)."""
    return sys.stdin.isatty() or os.environ.get("STRATA_DHCP_GUI") == "1"


def watch_stop_file():
    """Let the GUI stop the script on Windows, where it cannot send SIGINT.

    Raises KeyboardInterrupt in the main thread only, like Ctrl+C in Terminal,
    so Playwright's browser stays open for inspecting partial edits.
    """
    path = os.environ.get("STRATA_DHCP_STOP_FILE")
    if not path:
        return

    def poll():
        while not os.path.exists(path):
            time.sleep(0.2)
        try:
            os.remove(path)
        except OSError:
            pass
        _thread.interrupt_main()

    threading.Thread(target=poll, daemon=True).start()


class Tee:
    """Write to the console and to the run log at the same time."""

    def __init__(self, stream, log):
        self.stream, self.log = stream, log

    def write(self, text):
        self.stream.write(text)
        self.stream.flush()
        self.log.write(text)
        return len(text)

    def flush(self):
        self.stream.flush()
        self.log.flush()

    def __getattr__(self, name):
        return getattr(self.stream, name)


def ask(prompt: str) -> str:
    """input() that also records the answer in the run log."""
    answer = input(prompt)
    if isinstance(sys.stdout, Tee):
        # In a terminal, input() prints the prompt itself, bypassing the Tee.
        # Through a pipe it writes the prompt via sys.stdout, so it is already logged.
        shown = prompt if sys.stdin.isatty() else ""
        sys.stdout.log.write(f"{shown}<answered: {answer!r}>\n")
    return answer


def format_duration(seconds: float) -> str:
    """1:05 for a minute and five seconds; 1:02:03 once past an hour."""
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def run_name(url: str) -> str:
    school = re.sub(r"[^A-Za-z0-9_-]+", "-", target_identity(url)[2]).strip("-") or "unknown"
    return f"{datetime.now():%Y-%m-%d_%H%M%S}_{school}"


def start_run_log(log_dir: Path, name: str) -> Path:
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / f"{name}.log"
    log = path.open("w", encoding="utf-8", buffering=1)
    sys.stdout, sys.stderr = Tee(sys.stdout, log), Tee(sys.stderr, log)
    return path


@dataclass(frozen=True)
class Reservation:
    ip: str
    mac: str
    description: str


def normalize_mac(value: str) -> str:
    value = value.strip().lower().replace("-", ":")
    if not re.fullmatch(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", value):
        raise ValueError(f"Invalid MAC address: {value!r}")
    return value


def read_csv(path: Path) -> list[Reservation]:
    result, ips, macs = [], set(), set()
    with path.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        required = {"IPAddress", "MacAddress", "Description"}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError("CSV must have IPAddress, MacAddress, Description columns")
        for line, row in enumerate(reader, 2):
            try:
                if None in row or any(row.get(key) is None for key in ("IPAddress", "MacAddress")):
                    raise ValueError("Missing or extra CSV fields")
                ip = str(ipaddress.IPv4Address(row["IPAddress"].strip()))
                mac = normalize_mac(row["MacAddress"])
                # Strata trims cell text, so compare trimmed descriptions.
                description = (row["Description"] or "").strip()
                if any(ord(c) < 32 for c in description):
                    raise ValueError("Description contains control characters")
                if ip in ips or mac in macs:
                    raise ValueError(f"Duplicate IP or MAC: {ip}, {mac}")
                result.append(Reservation(ip, mac, description))
                ips.add(ip)
                macs.add(mac)
            except ValueError as exc:
                raise ValueError(f"CSV line {line}: {exc}") from exc
    if not result:
        raise ValueError("CSV has no reservations")
    return result


def target_identity(url: str) -> tuple:
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    return (parsed.hostname, unquote(parsed.path).rstrip("/"),
            query.get("container", [""])[0], query.get("containerType", [""])[0])


def validate_editor_url(value: str) -> str:
    """Accept an existing server editor or Add DHCP Server link for any school."""
    url = value.strip()
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    path = unquote(parsed.path).rstrip("/")
    if (parsed.scheme != "https" or
            parsed.netloc != "stratacloudmanager.paloaltonetworks.com" or
            not re.fullmatch(r"/manage/device-settings/dhcp/dhcpServer/[^/]+", path) or
            not query.get("container", [""])[0] or
            not query.get("containerType", [""])[0]):
        raise ValueError("Paste the complete Strata DHCP server editor or Add DHCP Server URL, including its container scope")
    return url


def is_new_server_url(url: str) -> bool:
    return target_identity(url)[1].endswith("/dhcpServer/@add")


def choose_editor_url(value: str | None, interactive: bool) -> str:
    if value:
        return validate_editor_url(value)
    if not interactive:
        raise ValueError("--url is required when Terminal input is unavailable")
    while True:
        try:
            return validate_editor_url(input(
                "Paste this school's DHCP server editor or Add DHCP Server URL: "))
        except ValueError as exc:
            print(f"Invalid link: {exc}", file=sys.stderr)


class StrataUI:
    def __init__(self, page, url: str, timeout: int, settle_ms: int,
                 add_selector: str | None = None, edit_pause_ms: int = 1000):
        from playwright.sync_api import expect
        self.expect, self.page, self.url = expect, page, url
        self.timeout, self.settle_ms = timeout, settle_ms
        # Extra margin after Add and after each cell. Every step already waits for
        # its own condition (count, blank row, editor closed, cell text) and the
        # finished row is rechecked, so this only gives Strata's grid time to settle.
        self.edit_pause_ms = edit_pause_ms
        page.set_default_timeout(timeout)
        self.heading = page.get_by_text(COUNT)
        self.section = self.heading.locator("xpath=ancestor::*[.//*[self::table or "
                                            "@role='table' or @role='grid']][1]")
        self.add_selector = add_selector

    def guard(self):
        if target_identity(self.page.url) != target_identity(self.url):
            raise RuntimeError("Browser left the requested DHCP editor; stopping")
        if self.page.get_by_text("Something went wrong", exact=True).is_visible():
            raise RuntimeError("Strata reported an error. No reload was attempted")

    def interface_shown(self, interface: str) -> bool:
        if self.page.get_by_text(interface, exact=True).count():
            return True
        # Some renders show the selected interface as an input's value, not as text.
        values = self.page.locator("input").evaluate_all("els => els.map(e => e.value)")
        return interface in [v.strip() for v in values if isinstance(v, str)]

    def ready(self):
        self.guard()
        # Wait for the editor to finish loading first (e.g. right after signing in),
        # so the server-name check below does not run against a half-drawn page.
        self.expect(self.heading).to_have_count(1)
        self.expect(self.heading).to_be_visible()
        if is_new_server_url(self.url):
            self.expect(self.page.get_by_text("Add DHCP Server", exact=True)).to_be_visible()
        else:
            if self.page.get_by_text("Add DHCP Server", exact=True).count():
                raise RuntimeError("Expected an existing DHCP server editor, but Add DHCP Server is open")
            interface = target_identity(self.url)[1].split("/")[-1]
            deadline = time.monotonic() + self.timeout / 1000
            while not self.interface_shown(interface):
                self.guard()
                if time.monotonic() > deadline:
                    raise RuntimeError(f"Expected existing DHCP server {interface!r} is not visible "
                                       f"after {self.timeout // 1000}s; stopping")
                self.page.wait_for_timeout(250)
        self.expect(self.section).to_have_count(1)
        if self.section.get_by_text(re.compile(r"^IP Pools\s*\(")).count():
            raise RuntimeError("Could not tell the Reserved Lists table apart from IP Pools; stopping")
        for label in ("Reserved Address", "MAC Address", "Description"):
            self.expect(self.section.get_by_role("columnheader", name=label, exact=True)).to_have_count(1)

    def count(self):
        self.guard()
        match = COUNT.fullmatch(self.heading.inner_text().strip())
        if not match:
            raise RuntimeError("Cannot read Reserved Lists count")
        return int(match[1])

    def rows(self):
        rows = self.section.get_by_role("row")
        result = []
        for index in range(rows.count()):
            row = rows.nth(index)
            if row.is_visible() and row.locator(CELL).count() == 3:
                result.append(row)
        return result

    def visible_records(self):
        records = []
        for row in self.rows():
            cells = row.locator(CELL)
            values = [cells.nth(i).inner_text().strip() for i in range(3)]
            if values[0]:
                records.append(Reservation(values[0], normalize_mac(values[1]), values[2]))
        return records

    def search(self, value: str):
        self.guard()
        box = self.section.get_by_role("textbox", name="Search", exact=True)
        if box.count() != 1:
            box = self.section.locator('input[placeholder="Search"]')
        self.expect(box).to_have_count(1)
        box.fill("")
        box.press("Enter")
        deadline = time.monotonic() + self.timeout / 1000
        while True:
            self.guard()
            baseline = self.visible_records()
            if baseline or self.count() == 0:
                break
            if time.monotonic() > deadline:
                raise RuntimeError("Unfiltered reservations did not appear; search is unsafe")
            self.page.wait_for_timeout(150)
        if not value or self.count() == 0:
            return baseline
        box.fill(value)
        box.press("Enter")
        self.expect(box).to_have_value(value)
        deadline, previous, stable = time.monotonic() + self.timeout / 1000, None, 0
        self.page.wait_for_timeout(self.settle_ms)
        while time.monotonic() < deadline:
            self.guard()
            current = self.visible_records()
            matches_query = all(value.lower() in part.lower()
                                for record in current
                                for part in (record.ip + " " + record.mac + " " + record.description,))
            changed = current != baseline or (current and matches_query)
            stable = stable + 1 if changed and matches_query and current == previous else 0
            if stable >= 2:
                return current
            previous = current
            self.page.wait_for_timeout(150)
        raise RuntimeError(f"Search results did not demonstrably filter: {value}")

    def find(self, value: str, attribute: str, everything=None):
        rows = self.search(value) if everything is None else everything
        return [row for row in rows if getattr(row, attribute) == value]

    def snapshot(self):
        """Every existing reservation, if the whole list is on screen; otherwise None.

        Reading the list once replaces two debounced searches per CSV row. It is
        only trusted when the rows shown match the Reserved Lists count, have
        unique IPs, and read the same twice in a row (so a list still rendering,
        paginated or virtualized falls back to searching each value).
        """
        first = self.search("")
        self.page.wait_for_timeout(500)
        second = self.search("")
        total = self.count()
        if first == second and len(second) == total and len({r.ip for r in second}) == total:
            print(f"All {total} existing reservations are on screen; comparing without searching.", flush=True)
            return second
        print(f"Showing {len(second)} of {total} reservations on screen.", flush=True)
        return None

    def plan(self, records, skip_check=False):
        pending, skipped, conflicts = [], [], []
        everything = self.snapshot()
        if everything is None and skip_check:
            print(f"Skipping the existing-entry check (--skip-check): all {len(records)} CSV rows will be added. "
                  "Duplicates of existing entries are not caught.", flush=True)
            return list(records), []
        if everything is None:
            print("Searching for each value instead.", flush=True)
        for index, record in enumerate(records, 1):
            by_ip = self.find(record.ip, "ip", everything)
            by_mac = self.find(record.mac, "mac", everything)
            if not by_ip and not by_mac:
                pending.append(record)
            elif by_ip == [record] and by_mac == [record]:
                skipped.append(record)
            else:
                conflicts.append((record, by_ip, by_mac))
            print(f"Check {index}/{len(records)}: {record.ip}", flush=True)
        self.search("")
        if conflicts:
            for desired, by_ip, by_mac in conflicts:
                print(f"CONFLICT: desired={desired}; IP match={by_ip}; MAC match={by_mac}", file=sys.stderr)
            raise RuntimeError("Existing reservations conflict with CSV; nothing was added")
        return pending, skipped

    def add_button(self):
        if self.add_selector:
            button = self.section.locator(self.add_selector)
        else:
            buttons = self.section.get_by_role("button")
            if buttons.count() not in (1, 2):
                raise RuntimeError("Unrecognized Add button layout; use --add-selector")
            button = buttons.first
        self.expect(button).to_have_count(1)
        self.expect(button).to_be_enabled()
        return button

    def add(self, record):
        self.guard()
        before = self.count()
        self.add_button().click()
        self.expect(self.heading).to_have_text(re.compile(rf"^Reserved Lists\s*\(\s*{before+1}\s*\)$"))
        self.page.wait_for_timeout(self.edit_pause_ms)
        deadline = time.monotonic() + self.timeout / 1000
        while True:
            blanks = [r for r in self.rows() if not r.locator(CELL).nth(0).inner_text().strip()]
            if len(blanks) == 1:
                break
            if len(blanks) > 1 or time.monotonic() > deadline:
                raise RuntimeError("Could not uniquely locate new blank row; stopping")
            self.page.wait_for_timeout(150)
        for column, value in enumerate((record.ip, record.mac, record.description)):
            self.guard()
            for attempt in range(3):
                rows = [r for r in self.rows() if
                        r.locator(CELL).nth(0).inner_text().strip() == ("" if column == 0 else record.ip)]
                if len(rows) != 1:
                    raise RuntimeError("Could not uniquely locate reservation row while editing")
                row = rows[0]
                cell = row.locator(CELL).nth(column)
                cell.dblclick()
                editor = cell.locator('input:not([type="checkbox"]), textarea, [contenteditable="true"]')
                try:
                    self.expect(editor).to_be_visible(timeout=1500)
                    break
                except AssertionError:
                    if attempt == 2:
                        raise RuntimeError("Cell editor did not open after three attempts")
                    self.page.wait_for_timeout(350)
            editor.fill(value)
            if editor.get_attribute("contenteditable") != "true":
                self.expect(editor).to_have_value(value)
            editor.press("Tab")
            self.expect(editor).to_have_count(0)
            self.expect(cell).to_have_text(value)
            self.page.wait_for_timeout(self.edit_pause_ms)
        rows = [r for r in self.rows() if r.locator(CELL).nth(0).inner_text().strip() == record.ip]
        if len(rows) != 1:
            raise RuntimeError("Completed reservation row is not unique")
        self.expect(rows[0]).to_contain_text(record.mac)
        self.expect(rows[0]).to_contain_text(record.description)

    def verify(self, records, skip_check=False):
        everything = self.snapshot()
        if everything is None and skip_check:
            print("Skipping the row-by-row recheck (--skip-check); checking the saved total instead.", flush=True)
            return
        if everything is None:
            print("Searching for each value instead.", flush=True)
        for index, record in enumerate(records, 1):
            matches = self.find(record.ip, "ip", everything)
            if matches != [record]:
                raise RuntimeError(f"Verification failed for {record}: {matches}")
            print(f"Verified {index}/{len(records)}: {record.ip}", flush=True)
        self.search("")

    def save(self):
        self.guard()
        save = self.page.get_by_role("button", name="Save", exact=True)
        self.expect(save).to_be_enabled()
        save.click()
        self.page.wait_for_url(lambda url: unquote(urlparse(str(url)).path).rstrip("/").endswith("/dhcp"),
                               timeout=self.timeout * 3)
        name = target_identity(self.url)[1].split("/")[-1]
        link = self.page.get_by_role("link", name=name, exact=True)
        if link.count() == 0:
            search = self.page.get_by_role("textbox", name="Search", exact=True)
            if search.count() != 1:
                search = self.page.locator('input[placeholder="Search"]')
            self.expect(search).to_have_count(1)
            search.fill(name)
            search.press("Enter")
        self.expect(link).to_have_count(1)
        link.click()
        self.expect(self.heading).to_be_visible()
        self.ready()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("--url", help="DHCP server editor or Add DHCP Server URL; prompted for when omitted")
    # Kept outside iCloud Drive / OneDrive: syncing a live Chrome profile corrupts it and uploads login cookies.
    parser.add_argument("--profile", type=Path, default=app_data_dir() / "chrome-profile")
    parser.add_argument("--cdp", help="Attach to your explicitly debug-enabled Chrome, e.g. http://127.0.0.1:9222")
    parser.add_argument("--validate-csv", action="store_true", help="Validate CSV only; no browser")
    parser.add_argument("--skip-check", action="store_true",
                        help="Faster: unless the whole list is on screen, do not search Strata for each CSV row "
                             "before adding or after saving. Duplicates of existing entries are not caught")
    parser.add_argument("--save", action="store_true", help="For an existing server, save without the final SAVE prompt; verify after saving")
    parser.add_argument("--timeout", type=float, default=20, help="Seconds to wait for Strata before giving up")
    parser.add_argument("--settle", type=float, default=2.5,
                        help="Seconds to wait after a Strata search for results to filter")
    parser.add_argument("--edit-pause", type=float, default=1.0,
                        help="Seconds to pause after Add and after each cell (lower it to go faster, "
                             "raise it if rows fail to enter)")
    parser.add_argument("--add-selector", help="Override CSS selector for Add within Reserved Lists")
    parser.add_argument("--log-dir", type=Path, default=ROOT / "logs", help="Folder for run logs")
    args = parser.parse_args()
    records = read_csv(args.csv)
    print(f"Validated {len(records)} unique reservations; MACs normalized to colons.")
    if args.validate_csv:
        return 0
    if args.timeout <= 0 or args.settle < 0 or args.edit_pause < 0:
        parser.error("Timeout must be more than 0 seconds; settle and edit pause cannot be negative")
    timeout_ms, settle_ms, edit_pause_ms = (round(args.timeout * 1000), round(args.settle * 1000),
                                            round(args.edit_pause * 1000))
    try:
        args.url = choose_editor_url(args.url, interactive())
    except ValueError as exc:
        parser.error(str(exc))
    if args.save and is_new_server_url(args.url):
        parser.error("--save is unavailable for a new DHCP server; finish its required settings and save in Strata")
    name = run_name(args.url)
    log_path = start_run_log(args.log_dir, name)
    mode = "import, auto-save" if args.save else "import"
    if args.skip_check:
        mode += ", skip existing-entry check"
    print(f"Run log: {log_path}")
    started = time.monotonic()
    print(f"Started {datetime.now():%Y-%m-%d %H:%M:%S}; CSV: {args.csv.resolve()}; mode: {mode}")
    sys.stdout.log.write(f"Validated {len(records)} unique reservations from the CSV.\n")
    from playwright.sync_api import sync_playwright
    watch_stop_file()
    with sync_playwright() as pw:
        owned = not args.cdp
        if args.cdp:
            browser = pw.chromium.connect_over_cdp(args.cdp)
            pages = [p for c in browser.contexts for p in c.pages if target_identity(p.url) == target_identity(args.url)]
            if len(pages) != 1:
                raise RuntimeError("Open exactly one matching DHCP editor tab in the CDP browser")
            page, context = pages[0], pages[0].context
        else:
            context = pw.chromium.launch_persistent_context(
                str(args.profile.resolve()), channel="chrome",  # the installed Google Chrome
                # Let the page follow the real window size (a fixed viewport does not fit
                # smaller screens or Windows display scaling) and open maximized.
                headless=False, no_viewport=True, args=["--start-maximized"])
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(args.url, wait_until="domcontentloaded")
        dirty = False
        try:
            print("\nLog in manually if needed, then open the intended DHCP editor.")
            print(f"Target: {args.url}")
            ask("Press Enter when Reserved Lists is visible and no cell is being edited: ")
            ui = StrataUI(page, args.url, timeout_ms, settle_ms, args.add_selector, edit_pause_ms)
            ui.ready()
            original_count = ui.count()
            pending, skipped = ui.plan(records, args.skip_check)
            print(f"Plan: {len(pending)} to add, {len(skipped)} exact matches to skip.")
            if not pending:
                print("No changes made. No firewall push performed.")
                return 0
            for index, record in enumerate(pending, 1):
                dirty = True
                ui.add(record)
                print(f"Added {index}/{len(pending)}: {record.ip} {record.mac} {record.description}", flush=True)
            expected_count = original_count + len(pending)
            if ui.count() != expected_count:
                raise RuntimeError("Unexpected total reservation count; not saving")
            if is_new_server_url(args.url):
                print("Reservations are entered, but this new DHCP server is UNSAVED.")
                ask("Complete Interface Name and other server settings, save in Strata, then reopen the new server editor. Press Enter only after reopening it: ")
                stored_url = validate_editor_url(page.url)
                if is_new_server_url(stored_url):
                    raise RuntimeError("The new server has not been saved and reopened")
                stored_ui = StrataUI(page, stored_url, timeout_ms, settle_ms, args.add_selector, edit_pause_ms)
                stored_ui.ready()
                stored_ui.verify(records, args.skip_check)
                if stored_ui.count() != expected_count:
                    raise RuntimeError("Stored reservation count differs from expected")
                dirty = False
                print(f"SUCCESS: {len(pending)} reservations saved in the new server and rechecked.")
                print("Push Config was NOT performed.")
                return 0
            if not args.save and ask("Entered rows checked. Type SAVE to save in Strata (no push): ").strip() != "SAVE":
                print("Entries are still UNSAVED. Finish or discard them manually in the browser.")
                ask("Keep this terminal open until finished. Press Enter only when safe to close: ")
                return 0
            ui.save()
            dirty = False
            ui.verify(records, args.skip_check)
            if ui.count() != expected_count:
                raise RuntimeError("Stored reservation count differs from expected")
            print(f"SUCCESS: {len(pending)} added, {len(skipped)} skipped; {expected_count} total stored.")
            print("Saved entries rechecked. Push Config was NOT performed.")
        except BaseException:
            print("Stopped without reloading or retrying Add. Check the page in Chrome.", file=sys.stderr)
            if dirty:
                print("There may be UNSAVED or partially entered reservations.", file=sys.stderr)
            if dirty and interactive():
                ask("Browser is open. Save or discard partial edits manually; press Enter only when safe to close: ")
            raise
        finally:
            print(f"Run time: {format_duration(time.monotonic() - started)}", flush=True)
            if owned and not dirty:
                context.close()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(1)
