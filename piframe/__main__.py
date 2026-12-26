import argparse
import os
from pathlib import Path
from waitress import serve
from .app import create_app
from .store import Store

def main():
    parser=argparse.ArgumentParser(description="PiFrame digital photo frame")
    parser.add_argument("--data",default=os.getenv("PIFRAME_DATA","data"))
    parser.add_argument("--host",default="0.0.0.0")
    parser.add_argument("--port",type=int,default=8080)
    parser.add_argument("--init",action="store_true",help="Initialise local persistent state")
    parser.add_argument("--setup-code",action="store_true",help="Print the local initial enrollment code")
    parser.add_argument("--kiosk-code",action="store_true",help="Print the local kiosk enrollment key")
    args=parser.parse_args()
    if args.init:
        Store(Path(args.data))
        return
    if args.kiosk_code:
        print(Store(Path(args.data)).config()["kiosk_token"])
        return
    if args.setup_code:
        cfg=Store(Path(args.data)).config()
        print(cfg["setup_token"] or "No enrollment code required.")
        return
    serve(create_app(args.data,start_worker=True),host=args.host,port=args.port,threads=8)

if __name__=="__main__":
    main()
