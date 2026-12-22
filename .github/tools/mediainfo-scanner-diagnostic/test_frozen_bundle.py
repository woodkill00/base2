import hashlib
import os
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import frozen_bundle as b


class BundleTests(TestCase):
    def test_snapshot_keeps_private_identity_and_fails_on_any_unknown(self):
        with TemporaryDirectory() as t:
            root=Path(t)
            db,sign=[],[]
            for n,stem in enumerate(('main','daily','bytecode'),1):
                for name,data,rows in (
                        (stem+'.cvd',f'ClamAV-VDB:test:{n}:'.encode()+bytes(600),db),
                        (f'{stem}-{n}.cvd.sign',b'benign mock detached input',sign)):
                    f=root/name; f.write_bytes(data); f.chmod(0o644)
                    rows.append(f'{hashlib.sha256(data).hexdigest()}  {name}\n')
            h=root/b.HEALTH; h.write_bytes(b'123 1000\n'); h.chmod(0o600)
            f=root/b.FRESH
            f.write_bytes(b'FreshClamData'+struct.pack('<I37s7xq',1,b'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee\0',0)+bytes(21))
            f.chmod(0o644)
            args=(root,''.join(db).encode(),''.join(sign).encode(),'123',1001)
            with patch.object(b,'UPDATER',(os.getuid(),os.getgid())):
                before=b.snapshot(*args)
                self.assertEqual(before,b.snapshot(*args))
                x=root/'untrusted.cld'; x.write_bytes(b'benign')
                with self.assertRaises(ValueError):
                    b.snapshot(*args)
                x.unlink()
                x=root/'daily-2.cvd.sign'; original=x.read_bytes(); x.unlink()
                with self.assertRaises(ValueError):
                    b.snapshot(*args)
                x.write_bytes(b'different mock')
                with self.assertRaises(ValueError):
                    b.snapshot(*args)
                x.write_bytes(original); x.chmod(0o644)
                h.write_bytes(b'123 1001\n')
                self.assertNotEqual(before,b.snapshot(*args))
                with self.assertRaises(ValueError):
                    b.snapshot(root,args[1].replace(b'daily.cvd',b'daily.cld'),*args[2:])

    def test_native_frontend_is_fixed_detached_only(self):
        d=Path(__file__).parent
        native=(d/'prove_detached.sh').read_text()
        launcher=(d/'run-existing-image.sh').read_text()
        self.assertIn('/usr/bin/sigtool --fips-limits --cvdcertsdir=/etc/clamav/certs --info "$file"', native)
        self.assertNotIn('*.cld',native)
        self.assertIn('/var/lib/clamav,readonly,volume-nocopy',launcher)
        self.assertNotIn('volume create',launcher)
        self.assertNotIn('volume rm',launcher)
