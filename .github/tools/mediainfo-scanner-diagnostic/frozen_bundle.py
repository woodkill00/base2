"""Private, bounded inventory binding. This code does not verify signatures."""
from hashlib import file_digest, sha256
import itertools
import os
import re
import stat
import struct

HEALTH = '.base2-updater-health'
FRESH = 'freshclam.dat'
UPDATER = (100,101)
OPEN = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
LIMIT_DB = 128*1024*1024
META = {HEALTH: (0o600, 32), FRESH: (0o644, 90)}


def entries(raw, *, sidecars=False):
    if len(raw)>512:
        raise ValueError
    pattern=(rb'([a-f0-9]{64})  ((main|daily|bytecode)-([0-9]{1,12})\.cvd\.sign)'
             if sidecars else rb'([a-f0-9]{64})  ((main|daily|bytecode)\.cvd)')
    rows={}
    for line in raw.splitlines():
        m=re.fullmatch(pattern,line)
        if m is None or m[3] in rows:
            raise ValueError
        rows[m[3]]=(m[2].decode(),m[1].decode())
    if set(rows)!={b'main',b'daily',b'bytecode'}:
        raise ValueError
    return rows


def updater_metadata(name,data,serial,now):
    if name==HEALTH:
        fields=re.fullmatch(rb'([0-9]{1,12}) ([0-9]{1,12})\n',data)
        return fields is not None and fields[1]==serial.encode() and 0<=now-int(fields[2])<=86400
    if len(data)!=90 or not data.startswith(b'FreshClamData'):
        return False
    version,uuid,retry=struct.unpack_from('<I37s7xq',data,13)
    tail=data[-21:]
    return (version==1 and 0<=retry<=253402300799 and
            re.fullmatch(rb'[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\x00',uuid) is not None
            and (tail==bytes(21) or re.fullmatch(rb'[0-9a-f]{16}-[A-Z]{3}\x00',tail) is not None))


def snapshot(root,manifest,verified_sidecars,serial,now):
    database,signatures=entries(manifest),entries(verified_sidecars,sidecars=True)
    expected={name for name,_ in list(database.values())+list(signatures.values())}|set(META)
    directory=os.open(root,OPEN|os.O_DIRECTORY)
    def inventory():
        with os.scandir(directory) as stream:
            if {item.name for item in itertools.islice(stream,len(expected)+1)}!=expected:
                raise ValueError
    def read(name,digest,maximum,metadata=False):
        with os.fdopen(os.open(name,OPEN,dir_fd=directory),'rb') as f:
            st=os.fstat(f.fileno())
            mode=stat.S_IMODE(st.st_mode)
            if (not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or not 0<st.st_size<=maximum
                    or (st.st_uid,st.st_gid) not in ({UPDATER} if metadata else {UPDATER,(0,0)})
                    or (mode!=META[name][0] if metadata else mode not in (0o644,0o444))):
                raise ValueError
            if metadata:
                data=f.read(maximum+1)
                if not updater_metadata(name,data,serial,now):
                    raise ValueError
                actual=sha256(data).hexdigest()
                header=b''
            else:
                header=f.read(512)
                f.seek(0)
                actual=file_digest(f,'sha256').hexdigest()
                if actual!=digest:
                    raise ValueError
            after=os.fstat(f.fileno())
            if (after.st_size,after.st_mtime_ns,after.st_ctime_ns)!=(st.st_size,st.st_mtime_ns,st.st_ctime_ns):
                raise ValueError
            return (actual,st.st_dev,st.st_ino,st.st_size),header
    try:
        inventory()
        identity={}
        for family,(name,digest) in database.items():
            identity[name], header=read(name,digest,LIMIT_DB)
            fields=header.split(b':',3)
            if len(fields)!=4 or fields[0]!=b'ClamAV-VDB' or not re.fullmatch(rb'[0-9]{1,12}',fields[2]):
                raise ValueError
            side,hash_=signatures[family]
            if side!=family.decode()+'-'+fields[2].decode()+'.cvd.sign':
                raise ValueError
            identity[side],_=read(side,hash_,65536)
        for name,(_,maximum) in META.items():
            identity[name],_=read(name,None,maximum,metadata=True)
        inventory()
        return identity  # private in this process, never serialized
    finally:
        os.close(directory)
