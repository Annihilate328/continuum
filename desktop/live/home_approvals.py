"""Project pending host actions without requesting or granting permission."""
import time


def status(server):
    return [dict(ref=ref, status='sending' if v.get('decision') else
                 'presenting' if v['presenting'] else 'waiting',notice=v['notice'],
                 remaining=max(0,int(v['until']-time.monotonic()))) for ref,v in server.callbacks.items()]
