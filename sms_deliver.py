import argparse
import sys
import time

WAP_PUSH_PORT = 2948
ORIGIN_PORT = 9250


def encode_uintvar(value):
    if value < 0:
        raise ValueError("uintvar is unsigned")
    if value == 0:
        return b"\x00"
    groups = []
    v = value
    while v:
        groups.append(v & 0x7F)
        v >>= 7
    groups.reverse()
    return bytes(g if i == len(groups) - 1 else g | 0x80 for i, g in enumerate(groups))


def build_wsp(header_length=0x80000000):
    return b"\x01\x06" + encode_uintvar(header_length) + b"\xbe"


def encode_bcd_number(number):
    digits = number.strip().lstrip("+")
    ton_npi = 0x91 if number.strip().startswith("+") else 0x81
    if len(digits) % 2:
        digits += "F"
    out = bytearray()
    for i in range(0, len(digits), 2):
        lo = digits[i]
        hi = digits[i + 1]
        out.append(int(hi, 16) << 4 | int(lo, 16))
    return bytes(out), ton_npi


def build_udh(dest_port, origin_port=ORIGIN_PORT):
    return bytes([
        0x05, 0x04,
        (dest_port >> 8) & 0xFF, dest_port & 0xFF,
        (origin_port >> 8) & 0xFF, origin_port & 0xFF,
    ])


def build_tpdu_submit(number, wsp, dest_port=WAP_PUSH_PORT):
    ie = build_udh(dest_port)
    udh = bytes([len(ie)]) + ie
    ud = udh + wsp
    if len(ud) > 140:
        raise ValueError("user data too long: %d octets" % len(ud))

    bcd, ton_npi = encode_bcd_number(number)
    tpdu = bytearray()
    tpdu.append(0x41)
    tpdu.append(0x00)
    tpdu.append(len(number.strip().lstrip("+")))
    tpdu.append(ton_npi)
    tpdu += bcd
    tpdu.append(0x00)
    tpdu.append(0x04)
    tpdu.append(len(ud))
    tpdu += ud
    return bytes(tpdu)


def to_pdu_string(tpdu):
    return "00" + tpdu.hex().upper()


def pdu_length(tpdu):
    return len(tpdu)


def parse_tpdu_submit(pdu_hex):
    data = bytes.fromhex(pdu_hex.replace(" ", "").replace(":", ""))
    i = 0
    smsc_len = data[i]
    i += 1 + smsc_len
    first = data[i]
    i += 1
    if (first & 0x03) != 0x01:
        raise ValueError("not an SMS-SUBMIT TPDU")
    udhi = bool(first & 0x40)
    mr = data[i]
    i += 1
    da_len = data[i]
    i += 1
    ton = data[i]
    i += 1
    addr_bytes = data[i:i + (da_len + 1) // 2]
    i += len(addr_bytes)
    digits = ""
    for b in addr_bytes:
        digits += "%X" % (b & 0x0F)
        if (b >> 4) != 0x0F:
            digits += "%X" % (b >> 4)
    pid = data[i]
    i += 1
    dcs = data[i]
    i += 1
    udl = data[i]
    i += 1
    ud = data[i:i + udl]

    udh_info = None
    body = ud
    if udhi and ud:
        udhl = ud[0]
        ies = ud[1:1 + udhl]
        body = ud[1 + udhl:]
        j = 0
        while j + 1 < len(ies):
            iei = ies[j]
            ie_len = ies[j + 1]
            val = ies[j + 2:j + 2 + ie_len]
            if iei == 0x05 and ie_len == 4 and len(val) == 4:
                udh_info = {
                    "dest_port": (val[0] << 8) | val[1],
                    "origin_port": (val[2] << 8) | val[3],
                }
            j += 2 + ie_len

    return {
        "smsc_len": smsc_len,
        "udhi": udhi,
        "tp_mr": mr,
        "destination": digits,
        "ton_npi": "0x%02X" % ton,
        "tp_pid": "0x%02X" % pid,
        "tp_dcs": "0x%02X" % dcs,
        "tp_udl": udl,
        "udh": udh_info,
        "wsp": body.hex(" ").upper(),
        "total_octets": len(data),
    }


def send_via_modem(port, baud, number, wsp, dest_port, count, delay):
    try:
        import serial
    except ImportError:
        print("pyserial required", file=sys.stderr)
        return 2

    tpdu = build_tpdu_submit(number, wsp, dest_port)
    pdu = to_pdu_string(tpdu)

    with serial.Serial(port, baud, timeout=2) as ser:
        def read_reply(timeout=3.0):
            end = time.time() + timeout
            data = b""
            while time.time() < end:
                chunk = ser.read(ser.in_waiting or 1)
                if chunk:
                    data += chunk
                    if b"OK" in data or b"ERROR" in data or b">" in data:
                        break
                else:
                    time.sleep(0.05)
            return data.decode(errors="replace").strip()

        def cmd(line, wait=0.8):
            ser.reset_input_buffer()
            ser.write((line + "\r").encode())
            time.sleep(wait)
            return read_reply()

        at = cmd("AT")
        if "OK" not in at:
            print("no AT response from %s: %r" % (port, at), file=sys.stderr)
            print("check the port, baud rate, and that the modem is in AT mode", file=sys.stderr)
            return 3
        print("modem           %s" % at.replace("\r\n", " "))
        print("echo            %s" % cmd("ATE0"))
        r = cmd("AT+CMGF=0")
        if "OK" not in r:
            print("modem refused PDU mode: %r" % r, file=sys.stderr)
            return 3
        print("pdu_mode        ok")
        print("storage         %s" % cmd("AT+CPMS?").replace("\r\n", " "))
        print("signal          %s" % cmd("AT+CSQ").replace("\r\n", " "))

        for n in range(1, count + 1):
            ser.reset_input_buffer()
            ser.write(("AT+CMGS=%d\r" % pdu_length(tpdu)).encode())
            prompt = ""
            deadline = time.time() + 3.0
            while time.time() < deadline:
                chunk = ser.read(ser.in_waiting or 1)
                if chunk:
                    prompt += chunk.decode(errors="replace")
                    if ">" in prompt:
                        break
                else:
                    time.sleep(0.05)
            if ">" not in prompt:
                print("no prompt for message %d: %r" % (n, prompt), file=sys.stderr)
                return 4
            ser.write(pdu.encode() + b"\x1a")
            resp = ""
            deadline = time.time() + 15.0
            while time.time() < deadline:
                chunk = ser.read(ser.in_waiting or 1)
                if chunk:
                    resp += chunk.decode(errors="replace")
                    if "OK" in resp or "ERROR" in resp:
                        break
                else:
                    time.sleep(0.05)
            ref = ""
            for line in resp.splitlines():
                if line.strip().startswith("+CMGS:"):
                    ref = line.strip()
            if "OK" not in resp:
                print("[%d] rejected: %s" % (n, resp.replace("\r\n", " ").strip()), file=sys.stderr)
                return 5
            print("[%d] accepted    %s" % (n, ref or "ok"))
            if n < count:
                time.sleep(delay)
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--to", default="+989120000000")
    ap.add_argument("--header-length", default="0x80000000")
    ap.add_argument("--port-id", type=int, default=WAP_PUSH_PORT)
    ap.add_argument("--port")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--count", type=int, default=1)
    ap.add_argument("--delay", type=float, default=5.0)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--parse", metavar="HEX")
    args = ap.parse_args()

    if args.parse:
        info = parse_tpdu_submit(args.parse)
        width = max(len(k) for k in info)
        for k, v in info.items():
            print("%-*s %s" % (width, k, v))
        return 0

    wsp = build_wsp(int(args.header_length, 0))
    tpdu = build_tpdu_submit(args.to, wsp, args.port_id)
    udl = bytearray(b"\x06" + build_udh(args.port_id)) + wsp

    print("destination     %s" % args.to)
    print("wsp             %s (%d bytes)" % (wsp.hex(" ").upper(), len(wsp)))
    print("udh_port        %d 0x%04X" % (args.port_id, args.port_id))
    print("tp_udl          %d octets" % len(udl))
    print("tpdu            %s" % to_pdu_string(tpdu))
    print("cmgs_length     %d" % pdu_length(tpdu))

    info = parse_tpdu_submit(to_pdu_string(tpdu))
    assert info["wsp"].replace(" ", "") == wsp.hex().upper()
    assert info["udh"]["dest_port"] == args.port_id
    print("roundtrip       ok")

    if args.dry_run or not args.port:
        return 0

    return send_via_modem(args.port, args.baud, args.to, wsp,
                          args.port_id, args.count, args.delay)


if __name__ == "__main__":
    sys.exit(main())
