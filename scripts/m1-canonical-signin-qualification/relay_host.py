"""Disposable host-loopback raw TLS relay for one verified Compose auth container."""
from __future__ import annotations

import os
from pathlib import Path
import re
import select
import shutil
import socket
from socketserver import BaseRequestHandler, ThreadingTCPServer
import subprocess
from threading import BoundedSemaphore
from time import monotonic

PORT = 18467
MAX_BYTES = 131072
ENGINE = "unix:///var/run/docker.sock"


class Guard(RuntimeError):
    pass


def require(value):
    if not value:
        raise Guard("relay_guard")


def bounded(cmd, *, env):
    result = subprocess.run(cmd, env=env, check=False, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=4)
    require(result.returncode == 0 and 0 < len(result.stdout) <= 2048)
    return result.stdout.decode("ascii").strip()


def verify_owned(docker, *, container, image, project, env):
    require(re.fullmatch("[a-f0-9]{64}", container)
            and re.fullmatch("sha256:[a-f0-9]{64}", image)
            and re.fullmatch("m1canon[a-f0-9]{12}", project))
    prefix = [docker, "--host", ENGINE]
    fmt = ('{{.Id}} {{.Image}} {{.State.Running}} '
           '{{index .Config.Labels "com.docker.compose.project"}} '
           '{{index .Config.Labels "com.docker.compose.service"}} '
           '{{.HostConfig.Privileged}} {{.HostConfig.NetworkMode}} '
           '{{len .HostConfig.PortBindings}}')
    result = bounded(prefix + ["container", "inspect", "--format", fmt, container], env=env)
    require(result == f"{container} {image} true {project} auth false {project}_isolated 0")
    fmt = '{{.Internal}} {{index .Labels "com.docker.compose.project"}}'
    require(bounded(prefix+["network","inspect","--format",fmt,project+"_isolated"],env=env)
            == "true "+project)
    return prefix+["container","exec","-i",container,"python","-B","/m1/relay_container.py"]


class Relay(ThreadingTCPServer):
    allow_reuse_address = False
    daemon_threads = False
    request_queue_size = 4

    def __init__(self, *, container, image, project, home):
        require(os.environ.get("BASE2_M1_DISPOSABLE_CANONICAL_AUTH") == "1")
        require(Path("/var/run/docker.sock").is_socket())
        require(Path(home).is_dir() and Path(home).stat().st_mode & 0o077 == 0)
        docker = shutil.which("docker")
        require(docker)
        self.environment = {"PATH": os.environ["PATH"], "HOME": str(home)}
        self.identity = (docker,container,image,project)
        self.capacity=BoundedSemaphore(4)
        self.command()
        super().__init__(("127.0.0.1",PORT),Handler)

    def command(self):
        docker,container,image,project = self.identity
        return verify_owned(docker,container=container,image=image,project=project,env=self.environment)

    def process_request(self, request, addr):
        if not self.capacity.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request,addr)
        except Exception:
            self.capacity.release()
            raise

    def process_request_thread(self, req, addr):
        try:
            super().process_request_thread(req,addr)
        finally:
            self.capacity.release()

    def handle_error(self, request, addr):
        pass


def write_fd(fd, data, deadline):
    todo=memoryview(data)
    while todo:
        wait=deadline-monotonic()
        if wait<=0 or not select.select([], [fd], [], wait)[1]:
            raise Guard("relay_timeout")
        wrote=os.write(fd,todo[:4096])
        require(wrote>0)
        todo=todo[wrote:]


class Handler(BaseRequestHandler):
    def handle(self):
        require(self.client_address[0]=="127.0.0.1")
        self.request.settimeout(2)
        deadline=monotonic()+12
        cap_in=cap_out=MAX_BYTES
        child=subprocess.Popen(self.server.command(), env=self.server.environment, bufsize=0,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            watched=[self.request,child.stdout]
            while watched:
                remain=deadline-monotonic()
                require(remain>0)
                ready,_,_=select.select(watched,[],[],remain)
                require(ready)
                if self.request in ready:
                    piece=self.request.recv(min(cap_in+1,16384))
                    cap_in-=len(piece)
                    require(cap_in>=0)
                    if piece:
                        write_fd(child.stdin.fileno(),piece,deadline)
                    else:
                        watched.remove(self.request)
                        child.stdin.close()
                if child.stdout in ready:
                    piece=os.read(child.stdout.fileno(),min(cap_out+1,16384))
                    cap_out-=len(piece)
                    require(cap_out>=0)
                    if not piece:
                        return
                    self.request.sendall(piece)
        finally:
            for fp in (child.stdin,child.stdout):
                if fp and not fp.closed:
                    fp.close()
            try:
                child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=2)
