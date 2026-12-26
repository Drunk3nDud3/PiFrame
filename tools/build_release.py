"""Build a signed PiFrame code-only update ZIP. Keep the signing key offline."""
import argparse
import getpass
import hashlib
import json
from pathlib import Path
import re
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from piframe.update import allowed_payload,version_key
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

def build(root,key,output):
    if not isinstance(key,Ed25519PrivateKey):raise ValueError("Ed25519 private key required")
    version=re.search(r'__version__\s*=\s*"([^"]+)"',(root/"piframe/__init__.py").read_text()).group(1)
    version_key(version)
    paths=[root/name for name in ("README.md","CHANGELOG.md","requirements.txt")]
    paths.extend(p for p in (root/"piframe").rglob("*") if p.is_file() and not p.is_symlink() and allowed_payload(p.relative_to(root).as_posix()))
    files={p.relative_to(root).as_posix():p.read_bytes() for p in paths if p.is_file() and not p.is_symlink()}
    manifest={"project":"PiFrame","schema":1,"version":version,"files":{name:hashlib.sha256(data).hexdigest() for name,data in files.items()}}
    body=json.dumps(manifest,sort_keys=True,separators=(",",":")).encode()
    with zipfile.ZipFile(output,"x",compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json",body)
        archive.writestr("manifest.sig",key.sign(body))
        for name,data in sorted(files.items()):archive.writestr(name,data)
    return version

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--private-key",required=True,type=Path)
    parser.add_argument("--output",required=True,type=Path)
    args=parser.parse_args()
    pem=args.private_key.read_bytes()
    try:key=serialization.load_pem_private_key(pem,password=None)
    except TypeError:key=serialization.load_pem_private_key(pem,password=getpass.getpass("Signing key passphrase: ").encode())
    print("Signed package:",build(ROOT,key,args.output))
if __name__=="__main__":main()
