import argparse
import re
import subprocess
import sys
import time

ADB = "adb"
PATCH_LEVEL_FLOOR = "2026-11-01"
RESEARCHER_AFFECTED = ("12", "13", "14", "15", "16")
POISON_HEX = "01068880808000BE"


def adb(*args, timeout=20):
    try:
        out = subprocess.run([ADB] + list(args), capture_output=True, text=True,
                             timeout=timeout)
    except FileNotFoundError:
        print("adb not found in PATH", file=sys.stderr)
        sys.exit(2)
    if out.returncode != 0:
        return out.stdout + out.stderr
    return out.stdout


def devices():
    out = adb("devices")
    found = []
    for line in out.splitlines()[1:]:
        line = line.strip()
        if line and "\t" in line and line.endswith("device"):
            found.append(line.split("\t")[0])
    return found


def prop(serial, key):
    return adb("-s", serial, "shell", "getprop", key).strip()


def cmd_check(serial):
    release = prop(serial, "ro.build.version.release")
    sdk = prop(serial, "ro.build.version.sdk")
    patch = prop(serial, "ro.build.version.security_patch")
    vendor_patch = prop(serial, "ro.vendor.build.security_patch")
    model = prop(serial, "ro.product.model")

    print("device             %s" % model)
    print("android            %s / api %s" % (release, sdk))
    print("security_patch     %s" % patch)
    if vendor_patch:
        print("vendor_patch       %s" % vendor_patch)

    if patch and patch >= PATCH_LEVEL_FLOOR:
        print("verdict            patched")
        print("basis              %s is at or past %s" % (patch, PATCH_LEVEL_FLOOR))
    elif patch:
        print("verdict            exposed")
        print("basis              %s predates %s" % (patch, PATCH_LEVEL_FLOOR))
    else:
        print("verdict            unknown")
        print("basis              patch level unreadable")

    if release in RESEARCHER_AFFECTED:
        print("reproduced         yes, on android %s per the disclosure" % release)
    print("note               patch level proves nothing on OEM firmware;")
    print("                    check commit 735d9672 in the telephony module")
    return 0


SIGNATURE = re.compile(
    r"NegativeArraySizeException(: -2147483648)?|WapPushOverSms\.decodeWapPdu|"
    r"Process: com\.android\.phone"
)


def cmd_watch(serial, seconds):
    print("watching %s for %ds" % (serial, seconds))
    proc = subprocess.Popen(
        [ADB, "-s", serial, "logcat", "-b", "crash", "-v", "time"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    start = time.time()
    hits = 0
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            if SIGNATURE.search(line):
                hits += 1
                print("  hit %d: %s" % (hits, line.rstrip()))
            if time.time() - start > seconds:
                break
    except KeyboardInterrupt:
        return 0
    finally:
        proc.terminate()
    print("hits            %d" % hits)
    return 0


def cmd_recover(serial, apply, wildcard):
    rows = adb("-s", serial, "shell",
               "sqlite3 /data/data/com.android.providers.telephony/databases/mmssms.db "
               "'select _id,pdu,destination_port,date from raw'")

    print("raw rows        %s" % (rows.strip() or "<empty>"))
    print("---")

    if not apply:
        print("dry run, no rows deleted")
        return 0

    who = adb("-s", serial, "shell", "id").strip()
    if "uid=0" not in who:
        print("shell uid      %s (not root)" % who)
        print("sms provider rejects deletes from the shell uid; need adb root or a debuggable build")
        return 1

    if wildcard:
        out = adb("-s", serial, "shell", "content delete --uri content://sms/raw")
        print("deleted         %s" % (out.strip() or "all pending rows"))
        return 0

    hits = adb("-s", serial, "shell",
               "content query --uri content://sms/raw "
               "--where \"pdu LIKE '%%%s%%'\"" % POISON_HEX)
    ids = []
    for line in hits.splitlines():
        if not line.strip() or "|" not in line:
            continue
        first = line.split("|")[0].strip()
        if first.isdigit():
            ids.append(first)
    if not ids:
        print("no row carries the PoC bytes")
        return 0

    for rid in ids:
        adb("-s", serial, "shell",
            "content delete --uri content://sms/raw --where \"_id=%s\"" % rid)
        print("deleted _id %s" % rid)
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["check", "watch", "recover"])
    ap.add_argument("--serial")
    ap.add_argument("--seconds", type=int, default=120)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--all", action="store_true")
    args = ap.parse_args()

    found = devices()
    if not found:
        print("no device in 'device' state; run: adb devices", file=sys.stderr)
        return 2
    serial = args.serial or found[0]
    if serial not in found:
        print("%s is not attached" % serial, file=sys.stderr)
        return 2

    if args.action == "check":
        return cmd_check(serial)
    if args.action == "watch":
        return cmd_watch(serial, args.seconds)
    return cmd_recover(serial, args.apply, args.all)


if __name__ == "__main__":
    sys.exit(main())
