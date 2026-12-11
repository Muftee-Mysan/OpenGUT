#!/usr/bin/env python3
"""
Publish a signed firmware image so the OpenGUT app offers it as an update.

    python release_firmware.py build/zephyr/zephyr.signed.bin \
        --board adafruit_feather_nrf52840 \
        --notes "Fixes the dropped-block warning." \
        --key serviceAccount.json --bucket your-project.appspot.com

What it does:
  1. reads the version from the image's MCUboot header (the version it was
     signed with), so the release can never claim a different version
  2. computes the SHA-256 and size the app checks after downloading
  3. uploads the file to Firebase Storage:  firmware/<board>/opengut-<version>.bin
  4. writes Firestore  firmware/latest   (what the app reads)
     and              firmware_releases/<version>  (history)

Use --dry-run to see what would be published without uploading anything.

To undo a bad release, rebuild the previous code with a HIGHER version
number and publish that: the app only offers firmware newer than what the
device already runs. (--allow-older skips this script's own version check,
but devices already on the newer version still won't be offered it.)

Needs:  pip install firebase-admin
The service-account key comes from Firebase console > Project settings >
Service accounts > Generate new private key. Keep it out of git.
"""

import argparse
import hashlib
import struct
import sys
from pathlib import Path

MCUBOOT_MAGIC = 0x96F3B83D


def read_header(data: bytes):
    """Returns (version_string, version_tuple) from an MCUboot image header."""
    if len(data) < 32:
        raise ValueError("file is too small to be an MCUboot image")
    magic, = struct.unpack_from("<I", data, 0)
    if magic != MCUBOOT_MAGIC:
        raise ValueError(
            "not a signed MCUboot image (bad magic %#010x). Use the "
            "*.signed.bin file from the build, e.g. build/zephyr/zephyr.signed.bin "
            "or build/<app>/zephyr/zephyr.signed.bin with sysbuild." % magic)
    major, minor, revision, build = struct.unpack_from("<BBHI", data, 20)
    version = (major, minor, revision, build)
    text = "%d.%d.%d" % version[:3] + ("+%d" % build if build else "")
    return text, version


def parse_version(text: str):
    main, _, build = text.partition("+")
    parts = [int(p) for p in main.split(".")] + [0, 0, 0]
    return (parts[0], parts[1], parts[2], int(build or 0))


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("image", type=Path, help="signed image (zephyr.signed.bin)")
    ap.add_argument("--board", required=True,
                    help="Zephyr board name the image is for (CONFIG_BOARD), "
                         "must match what the device reports")
    ap.add_argument("--notes", default="", help="release notes shown in the app")
    ap.add_argument("--mandatory", action="store_true",
                    help="mark as required for the study (the app says so)")
    ap.add_argument("--key", type=Path, help="Firebase service-account JSON")
    ap.add_argument("--bucket", help="Storage bucket, e.g. your-project.appspot.com")
    ap.add_argument("--allow-older", action="store_true",
                    help="publish even if firmware/latest has a newer version")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    data = args.image.read_bytes()
    try:
        version, version_tuple = read_header(data)
    except ValueError as e:
        sys.exit("error: %s" % e)

    sha = hashlib.sha256(data).hexdigest()
    storage_path = "firmware/%s/opengut-%s.bin" % (args.board, version.replace("+", "_"))

    release = {
        "version": version,
        "storagePath": storage_path,
        "sha256": sha,
        "size": len(data),
        "board": args.board,
        "notes": args.notes,
        "mandatory": args.mandatory,
    }

    print("Image      %s" % args.image)
    for k, v in release.items():
        print("%-10s %s" % (k, v))

    if args.dry_run:
        print("\nDry run: nothing uploaded.")
        return

    if not args.key or not args.bucket:
        sys.exit("error: --key and --bucket are required (or use --dry-run)")

    import firebase_admin
    from firebase_admin import credentials, firestore, storage

    firebase_admin.initialize_app(credentials.Certificate(str(args.key)),
                                  {"storageBucket": args.bucket})
    db = firestore.client()

    latest_ref = db.document("firmware/latest")
    current = latest_ref.get()
    if current.exists and not args.allow_older:
        cur = current.to_dict()
        cur_version = cur.get("version", "0")
        if cur.get("board") == args.board and parse_version(cur_version) >= version_tuple:
            sys.exit("error: firmware/latest is already %s; bump the version "
                     "(or pass --allow-older)" % cur_version)

    blob = storage.bucket().blob(storage_path)
    blob.upload_from_string(data, content_type="application/octet-stream")
    print("\nUploaded gs://%s/%s" % (args.bucket, storage_path))

    release["releasedAt"] = firestore.SERVER_TIMESTAMP
    db.document("firmware_releases/%s" % version.replace("+", "_")).set(release)
    latest_ref.set(release)
    print("Published firmware/latest = %s" % version)


if __name__ == "__main__":
    main()
