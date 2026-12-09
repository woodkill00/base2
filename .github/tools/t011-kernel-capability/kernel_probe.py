"""Review-only runner kernel capability. No browser, package or application runtime."""
import json
import os
from pathlib import Path
import re
import select
import signal
import socket
import subprocess
import sys
from time import monotonic

MODE='kernel-only-v1'
ROOTLESS='/usr/bin/unshare'
DROP='/usr/bin/setpriv'
PY='/usr/bin/python3'
SHORT_PATH='.github/tools/t011-kernel-capability/kernel_probe.py'
CODES=frozenset({
 'deny_namespace_identity','deny_kernel_interfaces','deny_setup_caps','deny_loopback_admin',
 'deny_nonroot','deny_cap_drop','deny_kernel_route','deny_local_echo','deny_kernel_scope',
})
STOCK_FILES=(
 '/proc/sys/kernel/apparmor_restrict_unprivileged_userns',
 '/proc/sys/kernel/unprivileged_userns_clone',
 '/proc/sys/user/max_user_namespaces','/proc/sys/user/max_net_namespaces',
)
NS_ID=re.compile(r'(?:net|user):\[\d+\]\Z')
BOOT=r'''
fail(){ printf 'T011_KERNEL_DENIAL:%s\n' "$1" >&2; exit 4; }
[ "$(/usr/bin/readlink /proc/self/ns/net)" != "$T011_OUTER_NET" ] &&
[ "$(/usr/bin/readlink /proc/self/ns/user)" != "$T011_OUTER_USER" ] || fail deny_namespace_identity
links=$(/usr/bin/awk -F: 'NR>2{gsub(/[[:space:]]/,"",$1);print $1}' /proc/self/net/dev)
[ "$links" = lo ] || fail deny_kernel_interfaces
caps=$(/usr/bin/awk '/^CapEff:/{print $2}' /proc/self/status)
[ "$caps" = 0000000000001100 ] || fail deny_setup_caps
/usr/sbin/ip link set dev lo up >/dev/null 2>&1 || fail deny_loopback_admin
exec /usr/bin/setpriv --nnp --bounding-set=-all --inh-caps=-all --ambient-caps=-all \
  /usr/bin/python3 -I -B "$1" --kernel-child
'''

def bounded_json(raw):
    if type(raw) is not bytes or not 1<=len(raw)<=4096: raise ValueError('receipt_length')
    def unique(pairs):
        real=dict(pairs)
        if len(real)!=len(pairs): raise ValueError('receipt_duplicate')
        return real
    return json.loads(raw.decode('ascii'),object_pairs_hook=unique)

def strict_child(value):
    keys={'mode','rootless','loopback','noExternalRoute','capsDropped','browser','app','compose'}
    return (
        type(value) is dict and set(value)==keys and value['mode']==MODE and
        all(value[k] is True for k in ('rootless','loopback','noExternalRoute','capsDropped')) and
        all(value[k] is False for k in ('browser','app','compose'))
    )

def classify(rc,stdout,stderr):
    if (type(rc) is not int or type(stdout) is not bytes or type(stderr) is not bytes
        or len(stdout)>4096 or len(stderr)>4096): return 'unknown_output'
    if rc==0:
        try:
            if not stderr.strip() and strict_child(bounded_json(stdout)): return 'kernel_only_verified'
        except (ValueError,UnicodeError,TypeError,RecursionError): pass
        return 'bad_success_receipt'
    if stdout.strip(): return 'unknown_output'
    exact=re.fullmatch(rb'T011_KERNEL_DENIAL:([a-z_]+)\n?',stderr)
    if exact and exact[1].decode('ascii') in CODES:return exact[1].decode('ascii')
    if re.fullmatch(rb'unshare: unshare failed: Operation not permitted\n?',stderr):
        return 'stock_unshare_denied'
    if rc==124 and not stderr:return 'owned_child_timeout'
    return 'unknown_output'

def guard(ok,code):
    if not ok: raise ValueError(code)

def namespaces():
    return tuple(os.readlink('/proc/self/ns/'+k) for k in ('net','user'))

def read_status():
    out={}
    for row in Path('/proc/self/status').read_text().splitlines():
        k,sep,v=row.partition(':')
        if sep and k in ('CapInh','CapPrm','CapEff','CapBnd','CapAmb','NoNewPrivs','Seccomp'):
            guard(k not in out and re.fullmatch('[0-9a-f]+',v.strip()),'unknown_proc_status')
            out[k]=v.strip()
    guard(len(out)==7,'unknown_proc_status')
    return out

def stock_snapshot():
    vals=[]
    for path in STOCK_FILES:
        try: value=Path(path).read_text().strip()
        except FileNotFoundError: value=None
        guard(value is None or re.fullmatch('[0-9]{1,10}',value),'unknown_stock_policy')
        vals.append(value)
    return tuple(vals),read_status(),namespaces(),Path('/proc/self/attr/current').read_bytes()

def fixed_kernel_args(path):
    guard(type(path) is str and path.startswith('/') and path.endswith('/'+SHORT_PATH),'invalid_source_path')
    return [ROOTLESS,'--user','--map-current-user','--keep-caps','--net','--fork','--kill-child=SIGKILL',
            '--',DROP,'--bounding-set=-all,+net_admin,+setpcap','--inh-caps=-all,+net_admin,+setpcap',
            '--ambient-caps=-all,+net_admin,+setpcap','/bin/sh','-eu','-c',BOOT,
            't011-rootless-kernel',path]

def cap_drop_ok(st):
    return all(k in st and int(st[k],16)==0 for k in ('CapInh','CapPrm','CapEff','CapBnd','CapAmb')) and st.get('NoNewPrivs')=='1'

def route_only_lo(interfaces,ipv4,ipv6):
    if interfaces!=['lo']: return False
    if not ipv4 or ipv4[0].split()[:3]!=['Iface','Destination','Gateway']: return False
    for row in ipv4[1:]:
        cols=row.split()
        if len(cols)<3 or cols[0]!='lo' or cols[1]=='00000000' or cols[2]!='00000000': return False
    for row in ipv6:
        cols=row.split()
        if len(cols)!=10 or cols[-1]!='lo': return False
        try: reject=bool(int(cols[-2],16)&0x200)
        except ValueError:return False
        if cols[0]=='0'*32 and cols[1]=='00' and not reject:return False
        if cols[4]!='0'*32:return False
    return True

def kernel_child():
    guard(os.geteuid()!=0,'deny_nonroot')
    current=namespaces()
    outer=tuple(os.environ.get('T011_OUTER_'+key,'') for key in ('NET','USER'))
    guard(all(NS_ID.fullmatch(x) for x in current+outer) and
          all(a!=b for a,b in zip(current,outer)),'deny_namespace_identity')
    guard(cap_drop_ok(read_status()),'deny_cap_drop')
    dev=Path('/proc/self/net/dev').read_text().splitlines()[2:]
    interfaces=[row.split(':',1)[0].strip() for row in dev]
    ip4=Path('/proc/self/net/route').read_text().splitlines()
    ip6=Path('/proc/self/net/ipv6_route').read_text().splitlines()
    guard(route_only_lo(interfaces,ip4,ip6),'deny_kernel_route')
    try:
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as listener:
            listener.settimeout(2)
            listener.bind(('127.0.0.1',0))
            listener.listen(1)
            host,port=listener.getsockname()
            with socket.create_connection((host,port),timeout=2) as client:
                peer,address=listener.accept()
                with peer:
                    peer.settimeout(2)
                    guard(address[0]=='127.0.0.1','deny_local_echo')
                    peer.sendall(b'own')
                    peer.shutdown(socket.SHUT_WR)
                    file=client.makefile('rb')
                    with file: guard(file.read(4)==b'own','deny_local_echo')
    except OSError: raise ValueError('deny_local_echo') from None
    print(json.dumps({'mode':MODE,'rootless':True,'loopback':True,'noExternalRoute':True,
                      'capsDropped':True,'browser':False,'app':False,'compose':False}))
    return 0

def bounded_child(argv,env):
    with subprocess.Popen(argv,env=env,stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True) as p:
        buf={p.stdout:bytearray(),p.stderr:bytearray()}
        pending=set(buf)
        stop=monotonic()+15
        try:
            while pending:
                remaining=max(0,stop-monotonic())
                ready,_,_=select.select(pending,[],[],remaining)
                if not ready or remaining<=0: raise TimeoutError
                for fd in ready:
                    chunk=os.read(fd.fileno(),1024)
                    if not chunk:pending.remove(fd);continue
                    if len(buf[fd])+len(chunk)>4096: raise ValueError('oversized_child_output')
                    buf[fd].extend(chunk)
            return p.wait(timeout=max(1,stop-monotonic())),bytes(buf[p.stdout]),bytes(buf[p.stderr])
        except (TimeoutError,subprocess.TimeoutExpired,ValueError) as err:
            try:os.killpg(p.pid,signal.SIGKILL)
            except ProcessLookupError: pass
            p.wait(timeout=5)
            return (126 if isinstance(err,ValueError) else 124),b'',b''

def launcher():
    guard(os.geteuid()!=0,'deny_nonroot')
    before=stock_snapshot()
    mount=str(Path(__file__).resolve())
    outer_net,outer_user=namespaces()
    home=os.environ.get('RUNNER_TEMP','')
    guard(home.startswith('/') and Path(home).is_dir(),'missing_owned_temp')
    env={'PATH':'/usr/bin:/usr/sbin:/bin','LANG':'C','HOME':home,
         'T011_OUTER_NET':outer_net,'T011_OUTER_USER':outer_user}
    rc,stdout,stderr=bounded_child(fixed_kernel_args(mount),env)
    same=before==stock_snapshot()
    code=classify(rc,stdout,stderr) if same else 'stock_policy_changed'
    print(json.dumps({'scope':MODE,'resultCode':code,'policyUnchanged':same,
        'kernelCapable':code=='kernel_only_verified','browser':False,'app':False,
        'compose':False,'t011Passed':False},sort_keys=True))
    return 0 if code=='kernel_only_verified' else 4

def entry(argv,*,parent=launcher,child=kernel_child):
    if argv==[]: callback=parent
    elif argv==['--kernel-child']: callback=child
    else: return 5
    try:return callback()
    except (ValueError,OSError,TimeoutError,subprocess.SubprocessError):
        if argv:
            kind=sys.exc_info()[1]
            code=str(kind) if str(kind) in CODES else 'deny_kernel_scope'
            print('T011_KERNEL_DENIAL:'+code,file=sys.stderr)
        else:
            print(json.dumps({'scope':MODE,'resultCode':'bounded_setup_failure',
                'policyUnchanged':False,'kernelCapable':False,'browser':False,'app':False,
                'compose':False,'t011Passed':False},sort_keys=True))
        return 4

if __name__=='__main__': raise SystemExit(entry(sys.argv[1:]))
