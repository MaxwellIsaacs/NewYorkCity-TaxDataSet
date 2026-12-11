#!/usr/bin/env python3
"""Dependency-free GTFS-RT + MTA 1005 extension probe.

Usage: decode.py <fetched_at_unix> <snapshot.pb> [<snapshot.pb> ...]
Each file may instead be named <prefix>-<unix>.pb, in which case its fetch time is
taken from the name and the first argument is ignored (pass 0).
Prints header age, entity counts, and per-terminal track fill + lead times.
"""
import os
import sys

TERMINALS = {"237": "NYK Penn", "349": "GCT Madison", "241": "ATL Atlantic", "102": "JAM Jamaica"}


def varint(b, i):
    r = s = 0
    while True:
        c = b[i]; i += 1
        r |= (c & 0x7F) << s; s += 7
        if c < 0x80:
            return r, i


def fields(b):
    i, out = 0, []
    while i < len(b):
        k, i = varint(b, i)
        f, w = k >> 3, k & 7
        if w == 0:
            v, i = varint(b, i)
        elif w == 2:
            n, i = varint(b, i); v = b[i:i + n]; i += n
        elif w == 1:
            v = b[i:i + 8]; i += 8
        elif w == 5:
            v = b[i:i + 4]; i += 4
        else:
            raise ValueError(f"wire type {w}")
        out.append((f, v))
    return out


def get(fs, n):
    return [v for f, v in fs if f == n]


def first(fs, n, d=None):
    g = get(fs, n)
    return g[0] if g else d


def stop_time(fs, n):
    ev = first(fs, n)
    return first(fields(ev), 2) if ev is not None else None


def probe(path, fetched):
    msg = fields(open(path, "rb").read())
    hdr = fields(first(msg, 1))
    hts = first(hdr, 3)
    ents = [fields(e) for e in get(msg, 2)]
    tu = [e for e in ents if first(e, 3) is not None]
    veh = [e for e in ents if first(e, 4) is not None]
    print(f"{os.path.basename(path)} header_ts={hts} age={fetched - hts}s "
          f"entities={len(ents)} trip_update={len(tu)} vehicle={len(veh)}")
    stus = ext = status_nonempty = 0
    per = {k: {"n": 0, "track": 0, "leads": [], "tracks": set()} for k in TERMINALS}
    for e in tu:
        t = fields(first(e, 3))
        for stu in get(t, 2):
            s = fields(stu); stus += 1
            x = first(s, 1005)
            track = status = ""
            if x is not None:
                ext += 1
                xf = fields(x)
                track = first(xf, 1, b"").decode()
                status = first(xf, 2, b"").decode()
                status_nonempty += bool(status)
            sid = first(s, 4, b"").decode()
            if sid in per:
                dep = stop_time(s, 3) or stop_time(s, 2)
                if dep is None or dep < fetched:
                    continue  # only upcoming events count toward lead time
                p = per[sid]; p["n"] += 1
                if track:
                    p["track"] += 1; p["tracks"].add(track)
                    p["leads"].append((dep - fetched) / 60)
    print(f"  stop_updates={stus} with_1005={ext} trainStatus_nonempty={status_nonempty}")
    for sid, p in per.items():
        L = sorted(p["leads"])
        mx = f"{L[-1]:.0f}" if L else "-"
        print(f"  {TERMINALS[sid]:13} upcoming={p['n']:3} with_track={p['track']:3} "
              f"max_lead_min={mx} tracks={sorted(p['tracks'], key=lambda v: (len(v), v))}")
    return per


if __name__ == "__main__":
    default = int(sys.argv[1])
    for path in sys.argv[2:]:
        stem = os.path.basename(path).rsplit(".", 1)[0]
        tail = stem.rsplit("-", 1)[-1]
        probe(path, int(tail) if tail.isdigit() else default)
