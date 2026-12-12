"""Disposable HTTPS responder and isolated bounded measurement worker."""
import json
import os
from pathlib import Path
import socket
import ssl
import sys
import threading
from unittest.mock import patch

from preview_health_measure import measure
from project_preview_contract import canonical, Refused
from scripts.python.pi_preview_release import protected_response


def run(packet):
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
                response = protected_response(packet['manifest'],
                    registered_revision=packet['binding']['revision'],
                    registered_digest=packet['binding']['artifact_digest'],ready=packet['ready'][role])
                stream.sendall(response)
        threading.Thread(target=reply,daemon=True).start()
        return client

    with patch.object(socket,'create_connection',new=dial):
        return measure(packet['binding'],packet['actor'],1,target,packet['pin'],lambda:packet['now'],
                       root=root,profile='test-ca',ca_pin=packet['ca'],uid=os.getuid())


if __name__ == '__main__':
    try:
        result = run(json.load(sys.stdin))
    except Refused as error:
        result = dict(refusal=error.code)
    sys.stdout.buffer.write(canonical(result))
