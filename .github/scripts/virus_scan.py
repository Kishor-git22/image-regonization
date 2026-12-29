"""Scan the website's Android APK with VirusTotal and save the result for the Downloads page (#500).

    make android-scan

Run it after `make android-apk`, before publishing. It looks the file up by its SHA-256, uploads it
only if VirusTotal doesn't know it, waits for the result and writes it to website/data/android.json.
It fails if any scanner flags the file or too few scanners answered, and removes an earlier clean result
if the file is flagged now. `date` is the day the result was checked.

The API key is read from the macOS Keychain. Store it once (it asks for the key, which is not shown):

    security add-generic-password -U -a "$USER" -s artlens-virustotal -w

VirusTotal's free API may not be used in commercial products or services, and uploaded files become
visible to its community: use it only for the public APK.
"""

import getpass
import hashlib
import http.client
import json
import re
import subprocess  # nosec B404
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APK = ROOT / "website" / "downloads" / "ArtLens.apk"
DETAILS = ROOT / "website" / "data" / "android.json"
API = "https://www.virustotal.com/api/v3"
KEYCHAIN_SERVICE = "artlens-virustotal"
MAX_UPLOAD = 32_000_000  # larger files need another endpoint
MIN_SCANNERS = 40  # about 70 usually answer; far fewer means the result isn't worth showing
WAIT_SECONDS = 900
POLL_SECONDS = 20  # the free API allows 4 requests a minute
ANALYSIS_ID = re.compile(r"[A-Za-z0-9_=-]{1,200}")


class ScanError(Exception):
    """A plain message for the person running the scan. Never holds the key."""


class Busy(ScanError):
    """A passing problem: worth another try while waiting for a result."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would send the key to another address, so none is followed."""

    def redirect_request(self, *_args):
        return None


def read_key() -> str:
    command = ["/usr/bin/security", "find-generic-password", "-a", getpass.getuser(), "-s", KEYCHAIN_SERVICE, "-w"]
    found = subprocess.run(command, capture_output=True, text=True, check=False)  # noqa: S603  # nosec B603
    key = found.stdout.strip()
    if found.returncode or not key:
        raise ScanError(
            "No VirusTotal key in the Keychain. Store it once with:\n"
            f'  security add-generic-password -U -a "$USER" -s {KEYCHAIN_SERVICE} -w'
        )
    if not re.fullmatch(r"[0-9a-f]{64}", key):
        raise ScanError(
            "The VirusTotal key in the Keychain doesn't look right (64 letters and digits). Store it again."
        )
    return key


def call(key: str, path: str, body: bytes | None = None, content_type: str | None = None) -> dict | None:
    """The reply's `data`, or None when VirusTotal doesn't know the item."""
    headers = {"x-apikey": key, "Accept": "application/json"}
    if content_type:
        headers["Content-Type"] = content_type
    request = urllib.request.Request(f"{API}{path}", data=body, headers=headers)  # noqa: S310 - fixed https address
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(request, timeout=300 if body else 30) as response:
            reply = json.load(response)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        if error.code == 401:
            raise ScanError("VirusTotal refused the key. Check it on virustotal.com and store it again.") from None
        if error.code == 429:
            raise Busy("VirusTotal's free limit is used up (4 requests a minute, 500 a day). Try later.") from None
        kind = Busy if error.code >= 500 else ScanError
        raise kind(f"VirusTotal answered with error {error.code}. Try later.") from None
    except (OSError, ValueError, http.client.HTTPException) as error:
        raise Busy(f"No usable answer from VirusTotal ({type(error).__name__}). Try later.") from None
    data = reply.get("data") if isinstance(reply, dict) else None
    if not isinstance(data, dict):
        raise ScanError("VirusTotal sent an unexpected answer.")
    return data


def upload(key: str, apk: bytes) -> str:
    """Send the APK; returns the id of its analysis."""
    boundary = uuid.uuid4().hex
    head = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="ArtLens.apk"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n"
    ).encode()
    body = head + apk + f"\r\n--{boundary}--\r\n".encode()
    data = call(key, "/files", body, f"multipart/form-data; boundary={boundary}")
    analysis = (data or {}).get("id")
    if not isinstance(analysis, str) or not ANALYSIS_ID.fullmatch(analysis):
        raise ScanError("VirusTotal sent an unexpected answer to the upload.")
    return analysis


def summary(stats: object) -> dict | None:
    """How many scanners answered and how many flagged the file; None while there is no result."""
    if not isinstance(stats, dict):
        return None
    counts = {name: stats.get(name, 0) for name in ("malicious", "suspicious", "undetected", "harmless")}
    if any(type(count) is not int or count < 0 for count in counts.values()):
        raise ScanError("VirusTotal sent an unexpected result.")
    scanners = sum(counts.values())
    return {"scanners": scanners, "flagged": counts["malicious"] + counts["suspicious"]} if scanners else None


def attributes_of(item: dict | None) -> dict:
    attributes = (item or {}).get("attributes")
    return attributes if isinstance(attributes, dict) else {}


def scan(key: str, apk: bytes, sha256: str, sleep=time.sleep, clock=time.monotonic) -> dict:
    """The result for this exact file, uploading it first if VirusTotal has none."""
    known = call(key, f"/files/{sha256}")
    result = summary(attributes_of(known).get("last_analysis_stats"))
    # Too few answers may be an old, partial record: a fresh upload gets a full one.
    if result and (result["flagged"] or result["scanners"] >= MIN_SCANNERS):
        return result
    print("Uploading the APK to VirusTotal…", flush=True)
    analysis = upload(key, apk)
    deadline = clock() + WAIT_SECONDS
    while clock() < deadline:
        sleep(POLL_SECONDS)
        try:
            attributes = attributes_of(call(key, f"/analyses/{analysis}"))
        except Busy as problem:
            print(f"{problem} Still waiting.", flush=True)
            continue
        if attributes.get("status") == "completed":
            result = summary(attributes.get("stats"))
            if result:
                return result
            raise ScanError("VirusTotal finished without a result. Try again.")
        print("Waiting for the scanners…", flush=True)
    raise ScanError("VirusTotal is still scanning. Run this again in a few minutes.")


def save(details_path: Path, sha256: str, result: dict | None) -> None:
    """Set or remove the scan result, unless the file was rebuilt while we waited."""
    details = json.loads(details_path.read_text(encoding="utf-8"))
    if details.get("sha256") != sha256:
        raise ScanError("The APK was rebuilt during the scan. Run this again.")
    if details.pop("scan", None) is None and not result:
        return
    if result:
        details["scan"] = {**result, "date": datetime.now(UTC).date().isoformat()}
    details_path.write_text(json.dumps(details, separators=(",", ":")) + "\n", encoding="utf-8")


def main(apk_path: Path = APK, details_path: Path = DETAILS, sleep=time.sleep) -> int:
    try:
        apk = apk_path.read_bytes()
        details = json.loads(details_path.read_text(encoding="utf-8"))
        sha256 = hashlib.sha256(apk).hexdigest()
        if details.get("sha256") != sha256:
            raise ScanError("android.json doesn't describe this APK. Run `make android-apk` first.")
        if len(apk) > MAX_UPLOAD:
            raise ScanError(f"The APK is {len(apk)} bytes, over VirusTotal's limit of {MAX_UPLOAD}.")
        result = scan(read_key(), apk, sha256, sleep=sleep)
        report = f"https://www.virustotal.com/gui/file/{sha256}"
        if result["flagged"]:
            save(details_path, sha256, None)
            raise ScanError(
                f"{result['flagged']} of {result['scanners']} scanners flagged the APK. "
                f"Don't publish it before checking: {report}"
            )
        if result["scanners"] < MIN_SCANNERS:
            raise ScanError(f"Only {result['scanners']} scanners answered. Look at {report} and run this again.")
        save(details_path, sha256, result)
    except ScanError as error:
        print(error, file=sys.stderr)
        return 1
    print(f"{result['scanners']} of {result['scanners']} scanners found the APK clean: {report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
