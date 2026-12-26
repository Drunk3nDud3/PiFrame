"""Run exclusively as the unprivileged piframe account while backend is stopped."""
import argparse
from contextlib import closing
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile

def sync_dir(path):
    fd=os.open(path,os.O_DIRECTORY)
    try:os.fsync(fd)
    finally:os.close(fd)

def copy_atomic(src,dst):
    fd,temp=tempfile.mkstemp(dir=dst.parent,prefix=".state-")
    try:
        with os.fdopen(fd,"wb") as target,src.open("rb") as source:
            shutil.copyfileobj(source,target);target.flush();os.fsync(target.fileno())
        os.replace(temp,dst);sync_dir(dst.parent)
    finally:Path(temp).unlink(missing_ok=True)

def snapshot(base,token):
    target=base/"update-snapshots"/token
    target.mkdir(mode=0o700,parents=True,exist_ok=False)
    copy_atomic(base/"config.json",target/"config.json")
    with closing(sqlite3.connect(base/"index.sqlite3")) as src, closing(sqlite3.connect(target/"index.sqlite3")) as dst:
        src.backup(dst)
    os.chmod(target/"index.sqlite3",0o600)
    with (target/"index.sqlite3").open("rb") as db:os.fsync(db.fileno())
    sync_dir(target);sync_dir(target.parent)

def restore(base,token):
    target=base/"update-snapshots"/token
    if not (target/"config.json").is_file() or not (target/"index.sqlite3").is_file():
        raise ValueError("Incomplete state snapshot")
    # Backend is stopped; no stale WAL may be applied to restored database.
    for suffix in ("-wal","-shm","-journal"):(base/("index.sqlite3"+suffix)).unlink(missing_ok=True)
    copy_atomic(target/"index.sqlite3",base/"index.sqlite3")
    copy_atomic(target/"config.json",base/"config.json")

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=("snapshot","restore"))
    parser.add_argument("token")
    parser.add_argument("--data",default="/var/lib/piframe")
    args=parser.parse_args()
    if not re.fullmatch("[0-9a-f]{24}",args.token):raise ValueError("Invalid snapshot token")
    (snapshot if args.action=="snapshot" else restore)(Path(args.data),args.token)
if __name__=="__main__":main()
