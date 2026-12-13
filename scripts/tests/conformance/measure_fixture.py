"""Disposable HTTPS responder and isolated bounded measurement worker."""
import hashlib
import json
import os
from pathlib import Path
import socket
import ssl
import sys
import threading
from unittest.mock import patch

from api.startup import evaluate_readiness
from preview_health_measure import measure
from project_preview_contract import canonical, Refused
from scripts.python.pi_preview_release import readiness_response


def responder(packet):
    root = Path(packet['root'])
    target = packet['target']
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.load_cert_chain(root/'test-ca.pem',root/'server.key')

    def dial(address,timeout):
        if address != (target['address'],443):
            raise OSError('unexpected target')
        client, server = socket.socketpair()
        client.settimeout(timeout)
        server.settimeout(timeout)
        def reply():
            with server_context.wrap_socket(server,server_side=True) as stream:
                request = stream.recv(4096)
                role = {b'/health':'frontend',b'/api/health':'api'}[request.split()[1]]
                ready = packet['ready'][role]
                index = b'<html>fixture</html>'
                if role == 'frontend':
                    probe = lambda: index if ready else b''
                    pin = hashlib.sha256(index).hexdigest()
                else:
                    probe = lambda: evaluate_readiness(
                        probes=dict(database=lambda:ready,schema=lambda:True,
                                    redis=lambda:True,celery=lambda:True),
                        celery_required=True,startup_components={})
                    pin = None
                response = readiness_response(role,packet['manifest'],
                    registered_revision=packet['binding']['revision'],
                    registered_digest=packet['binding']['artifact_digest'],probe=probe,index_digest=pin)
                stream.sendall(response)
        threading.Thread(target=reply,daemon=True).start()
        return client

    return dial


def run(packet):
    root = Path(packet['root'])
    target = packet['target']
    with patch.object(socket,'create_connection',new=responder(packet)):
        return measure(packet['binding'],packet['actor'],1,target,packet['pin'],lambda:packet['now'],
                       root=root,profile='test-ca',ca_pin=packet['ca'],uid=os.getuid())


if __name__ == '__main__':
    if len(sys.argv) == 3:
        import runpy
        import resource
        dial = responder(json.loads(sys.argv[2]))
        def isolated(address, timeout):
            assert resource.getrlimit(resource.RLIMIT_AS) == (128*1024**2,)*2
            return dial(address,timeout)
        socket.create_connection = isolated
        runpy.run_path(sys.argv[1],run_name='__main__')
        sys.exit(0)
    try:
        result = run(json.load(sys.stdin))
    except Refused as error:
        result = dict(refusal=error.code)
    sys.stdout.buffer.write(canonical(result))
