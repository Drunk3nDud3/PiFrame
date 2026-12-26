"""Small LAN setup-address helper; no external network lookup."""
import ipaddress
import socket
import subprocess
import time
from functools import lru_cache


@lru_cache(maxsize=1)
def _address(bucket):
    try:
        # hostname -I reads local interfaces; no DNS probe or external request.
        values=subprocess.run(["hostname","-I"],capture_output=True,text=True,
                              check=True,timeout=1).stdout.split()
        candidates=[]
        for value in values:
            try:addr=ipaddress.ip_address(value)
            except ValueError:continue
            if addr.version==4 and not addr.is_loopback and not addr.is_link_local:
                candidates.append(str(addr))
        if candidates:return "http://"+candidates[0]+":8080/"
    except (OSError,subprocess.SubprocessError):pass
    return "http://"+socket.gethostname()+":8080/"


def setup_url():
    return _address(int(time.monotonic()//30))
