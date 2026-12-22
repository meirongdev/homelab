#!/usr/bin/env python3
"""Fetch one Hugging Face repo into a directory, file by file (stdlib only, Python 3.9).

Why this exists: `mlx-serve pull` only fetches repos whose weights sit at the root; the mflux-layout
packs (FLUX.2 klein: transformer/0.safetensors, text_encoder/0.safetensors, ...) answer
"has no weights this pull can fetch". The server itself serves such a directory fine.

Idempotent: a file that already has the listed size is left alone. A download goes to `<file>.partial`
(resumed with a Range request if one is left over), is checked against the repo's size and, for LFS
files, its sha256, and only then renamed into place. Prints `FETCHED <n>` or `UP_TO_DATE`.
Public repos only: no token is read or sent.
"""
import argparse
import hashlib
import json
import os
import sys
import urllib.request

API = "https://huggingface.co/api/models/"
SKIP = {".DS_Store", ".gitattributes"}


def get_json(url):
    with urllib.request.urlopen(url, timeout=30) as r:
        return json.load(r)


def download(url, part, size):
    done = os.path.getsize(part) if os.path.exists(part) else 0
    if done > size:  # stale / longer than the file: start over
        os.remove(part)
        done = 0
    req = urllib.request.Request(url, headers={"Range": f"bytes={done}-"} if done else {})
    with urllib.request.urlopen(req, timeout=60) as r:
        if done and r.status != 206:  # server ignored Range: start over
            done = 0
        with open(part, "ab" if done else "wb") as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True, help="org/name")
    ap.add_argument("--dest", required=True)
    args = ap.parse_args()

    # Pin to one commit so the listing and every download agree even if the repo moves meanwhile.
    rev = get_json(API + args.repo)["sha"]
    files = [e for e in get_json(f"{API}{args.repo}/tree/{rev}?recursive=true")
             if e["type"] == "file" and os.path.basename(e["path"]) not in SKIP]
    if not files or len(files) >= 1000:  # 1000 = the API's page size: a longer list would be cut off
        sys.exit(f"ERROR: unexpected file list for {args.repo} ({len(files)} entries)")

    fetched = 0
    for e in files:
        path, size = e["path"], e["size"]
        dest = os.path.join(args.dest, path)
        if os.path.isfile(dest) and os.path.getsize(dest) == size:
            continue
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        part = dest + ".partial"
        download(f"https://huggingface.co/{args.repo}/resolve/{rev}/{path}", part, size)
        if os.path.getsize(part) != size:
            sys.exit(f"ERROR: {path}: got {os.path.getsize(part)} bytes, expected {size}")
        want = (e.get("lfs") or {}).get("oid")
        if want and sha256(part) != want:
            os.remove(part)  # corrupt: do not resume from it next time
            sys.exit(f"ERROR: {path}: sha256 mismatch")
        os.replace(part, dest)
        fetched += 1
        print(f"  {path} ({size} bytes)")
    print(f"FETCHED {fetched}" if fetched else "UP_TO_DATE")


if __name__ == "__main__":
    main()
