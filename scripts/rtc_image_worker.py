"""Load the verified Alpine archive in a dedicated empty lab daemon. Never run it."""
import hashlib
import http.client
import json
from pathlib import Path
import socket
import sys

BASE = Path('/tmp/rtc864-1217')
IMAGE = 'sha256:4982316723c1242097cdb63f1362899011d8f95168da8a619a774453b7d9e1c1'
ARCHIVE = 'f0b4463d9fc4b3f4a64ea3bdafa6e1014f27e0059430c270684ed8c9d3e9d8b7'


class ScratchDocker(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(60)
        self.sock.connect(str(BASE / 'd.sock'))


def api(method, path, data=None):
    conn = ScratchDocker('localhost')
    try:
        conn.request(method, '/v1.52/images/' + path, data,
                     {'Content-Type': 'application/x-tar'} if data else {})
        resp = conn.getresponse()
        body = resp.read()
        if resp.status != 200:
            raise RuntimeError('Docker status %s' % resp.status)
        if data:
            if any('error' in json.loads(line) for line in body.splitlines() if line):
                raise RuntimeError('load failed')
            return
        return json.loads(body)
    finally:
        conn.close()


def run(op, archive):
    if op not in ('image','none') or api('GET','json?all=1'):
        raise ValueError('invalid input or nonempty daemon')
    observed = ''
    if op == 'image':
        api('POST','load?quiet=1',archive)
        items = api('GET','json?all=1')
        if len(items)!=1 or items[0]['Id']!=IMAGE or items[0]['RepoTags']!=['alpine:latest']:
            raise RuntimeError('unexpected image identity')
        observed = items[0]['RepoTags'][0] + ' ' + items[0]['Id'][7:19]
        api('DELETE','alpine:latest')
    if api('GET','json?all=1'):
        raise RuntimeError('image reset failed')
    return observed


if __name__ == '__main__':
    archive = (BASE/'alpine.tar').read_bytes()
    if hashlib.sha256(archive).hexdigest()!=ARCHIVE:
        raise ValueError('wrong archive')
    for line in sys.stdin:
        op = line.strip()
        print(op+'|'+run(op,archive),flush=True)
