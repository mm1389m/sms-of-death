import argparse
import socket
import struct
import sys

BIND_TRANSMITTER = 0x00000002
BIND_TRANSMITTER_RESP = 0x80000002
SUBMIT_SM = 0x00000004
SUBMIT_SM_RESP = 0x80000004
UNBIND = 0x00000006
UNBIND_RESP = 0x80000006
ENQUIRE_LINK = 0x00000015
ENQUIRE_LINK_RESP = 0x80000015

NAMES = {
    BIND_TRANSMITTER: "bind_transmitter",
    SUBMIT_SM: "submit_sm",
    UNBIND: "unbind",
    ENQUIRE_LINK: "enquire_link",
}


def read_cstr(buf, off):
    end = buf.index(b"\x00", off)
    return buf[off:end].decode(errors="replace"), end + 1


def handle(data):
    length, cmd, status, seq = struct.unpack(">IIII", data[:16])
    body = data[16:length]
    print("<- %s seq=%d len=%d" % (NAMES.get(cmd, hex(cmd)), seq, length))

    if cmd == BIND_TRANSMITTER:
        off = 0
        sys_id, off = read_cstr(body, off)
        pwd, off = read_cstr(body, off)
        stype, off = read_cstr(body, off)
        iface, ton, npi = body[off], body[off + 1], body[off + 2]
        off += 3
        rng, off = read_cstr(body, off)
        print("   system_id=%s pwd_len=%d iface=0x%02X ton=%d npi=%d" % (
            sys_id, len(pwd), iface, ton, npi))
        return struct.pack(">IIII", 17, BIND_TRANSMITTER_RESP, 0, seq) + b"\x00"

    if cmd == SUBMIT_SM:
        off = 0
        src, off = read_cstr(body, off)
        src_ton, src_npi = body[off], body[off + 1]
        off += 2
        dst, off = read_cstr(body, off)
        dst_ton, dst_npi = body[off], body[off + 1]
        off += 2
        esm, pid, prio = body[off], body[off + 1], body[off + 2]
        off += 3
        sched, off = read_cstr(body, off)
        valid, off = read_cstr(body, off)
        reg, repl, dcs, defid = body[off:off + 4]
        off += 4
        sm_len = body[off]
        off += 1
        sm = body[off:off + sm_len]

        print("   src=%s ton=%d dst=%s ton=%d" % (src, src_ton, dst, dst_ton))
        print("   esm_class=0x%02X udhi=%s dcs=0x%02X" % (
            esm, bool(esm & 0x40), dcs))
        print("   short_message=%s (%d octets)" % (sm.hex(" ").upper(), sm_len))

        if esm & 0x40 and sm:
            udhl = sm[0]
            ies = sm[1:1 + udhl]
            payload = sm[1 + udhl:]
            j = 0
            while j + 1 < len(ies):
                iei, iel = ies[j], ies[j + 1]
                val = ies[j + 2:j + 2 + iel]
                if iei == 0x05 and iel == 4:
                    print("   port dest=%d origin=%d" % (
                        (val[0] << 8) | val[1], (val[2] << 8) | val[3]))
                j += 2 + iel
            print("   wsp=%s" % payload.hex(" ").upper())
            if len(payload) >= 3:
                raw = 0
                i = 2
                while i < len(payload):
                    b = payload[i]
                    i += 1
                    raw = (raw << 7) | (b & 0x7F)
                    if not b & 0x80:
                        break
                signed = raw - 0x100000000 if raw & 0x80000000 else raw
                print("   header_length unsigned=%d signed=%d" % (raw, signed))
                if signed < 0:
                    print("   throws NegativeArraySizeException %d" % signed)

        mid = b"SOD" + str(seq).encode() + b"\x00"
        return struct.pack(">IIII", 16 + len(mid), SUBMIT_SM_RESP, 0, seq) + mid

    if cmd == UNBIND:
        return struct.pack(">IIII", 16, UNBIND_RESP, 0, seq)

    if cmd == ENQUIRE_LINK:
        return struct.pack(">IIII", 16, ENQUIRE_LINK_RESP, 0, seq)

    return struct.pack(">IIII", 16, cmd | 0x80000000, 0x00000003, seq)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=2775)
    args = ap.parse_args()

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((args.host, args.port))
    srv.listen(1)
    print("listening %s:%d" % (args.host, args.port))

    conn, addr = srv.accept()
    print("connection %s" % (addr,))
    with conn:
        buf = b""
        while True:
            chunk = conn.recv(4096)
            if not chunk:
                break
            buf += chunk
            while len(buf) >= 4:
                (ln,) = struct.unpack(">I", buf[:4])
                if len(buf) < ln:
                    break
                pdu_data = buf[:ln]
                buf = buf[ln:]
                conn.sendall(handle(pdu_data))
                _, cmd, _, seq = struct.unpack(">IIII", pdu_data[:16])
                if cmd == UNBIND:
                    return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
