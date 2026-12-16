import base64,hashlib,importlib.util,io,json,tarfile,tempfile,unittest
from pathlib import Path
spec=importlib.util.spec_from_file_location('stage',Path(__file__).with_name('adjacent-core-stage.py'))
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
def pack(p, members):
    with tarfile.open(p,'w:gz') as t:
        for name,data,kind in members:
            i=tarfile.TarInfo(name);i.type=kind;i.size=len(data)
            if kind==tarfile.SYMTYPE:i.linkname='../../external'
            t.addfile(i,io.BytesIO(data))
    return 'sha512-'+base64.b64encode(hashlib.sha512(p.read_bytes()).digest()).decode()
PKG=('package/package.json',json.dumps({'name':'playwright-core','version':'1.58.2'}).encode(),tarfile.REGTYPE)
class Stage(unittest.TestCase):
    def test_traversal_and_link_refused_before_create(self):
        for name,kind in [('package/../outside',tarfile.REGTYPE),('package/hijack',tarfile.SYMTYPE)]:
            with tempfile.TemporaryDirectory() as d:
                p=Path(d)/'file.tgz';o=Path(d)/'staged';s=pack(p,[PKG,(name,b'a' if kind==tarfile.REGTYPE else b'',kind)])
                with self.assertRaisesRegex(ValueError,'invalid-adjacent-core-member'):m.stage(p,o,s,False)
                self.assertFalse(o.exists())
    def test_digest_is_checked_before_create_and_no_replacement(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'file.tgz';o=Path(d)/'staged';s=pack(p,[PKG,('package/lib/a.js',b'bytes',tarfile.REGTYPE)])
            with self.assertRaisesRegex(ValueError,'digest-mismatch'):m.stage(p,o,'sha512-invalid',False)
            self.assertFalse(o.exists());m.stage(p,o,s,False)
            self.assertEqual((o/'lib/a.js').read_bytes(),b'bytes')
            with self.assertRaisesRegex(ValueError,'invalid-adjacent-core-destination'):m.stage(p,o,s,False)
    def test_duplicate_and_file_ancestor_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'file.tgz';o=Path(d)/'staged'
            s=pack(p,[PKG,PKG]);self.assertRaisesRegex(ValueError,'inventory',m.stage,p,o,s,False)
            s=pack(p,[PKG,('package/lib/a.js',b'x',tarfile.REGTYPE),('package/lib',b'not dir',tarfile.REGTYPE)])
            self.assertRaisesRegex(ValueError,'path-conflict',m.stage,p,o,s,False)
            self.assertFalse(o.exists())
if __name__=='__main__':unittest.main()
