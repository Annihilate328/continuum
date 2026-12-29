"""Local native metadata only. Separate from task records, backups and project imports."""
import hashlib
import hmac
import json
import os
from uuid import uuid4

import workspaces as ws


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()


class History:
    """One atomic snapshot per owner. Bind it to this installation and ledger location."""
    def __init__(self, db):
        self.folder = ws.directory(db.parent)
        binding = (ws.DATA/'.binding').read_bytes() if ws.MANAGED else b'local-development'
        self.key = hashlib.sha256(binding + os.fsencode(os.path.normcase(str(db)))).digest()

    def path(self, pid, owner):
        tag = hashlib.sha256(encode([pid, owner])).hexdigest()
        return self.folder / ('native-session-'+tag+'.json')

    def signature(self, raw):
        return hmac.digest(self.key, raw, 'sha256').hex().encode()

    def read(self, path):
        ws.safe(path, limit=2*1024**2)
        sig, raw = path.read_bytes().split(b'\n', 1)
        if not hmac.compare_digest(sig, self.signature(raw)):
            raise ValueError()
        data = json.loads(raw)
        if data['schema'] != 1 or self.path(data['project'], data['owner']) != path:
            raise ValueError()
        return data

    def save(self, data):
        path = self.path(data['project'], data['owner'])
        raw = encode(data)
        if len(raw) > 2*1024**2-65:
            raise ValueError()
        ws.directory(self.folder)
        if os.path.lexists(path):
            ws.safe(path, limit=2*1024**2)
        tmp = self.folder / ('native-write-'+uuid4().hex+'.tmp')
        stream = tmp.open('xb')
        try:
            with stream:
                stream.write(self.signature(raw)+b'\n'+raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)

    def sessions(self):
        for path in self.folder.glob('native-session-'+'?'*64+'.json'):
            try:
                yield self.read(path)
            except (OSError, ValueError, KeyError, TypeError, RecursionError):
                continue  # Never re-enable a damaged or moved grant.
