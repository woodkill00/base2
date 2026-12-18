"""Explain both runner approval gates before queueing or provisioning visual work."""
import argparse
import json
from pathlib import Path
import subprocess

from visual_fix_preflight import Blobs, dependency_hash
from visual_runner_coverage import SHA, SOURCE_KEYS, coverage
from visual_runner_route import PROFILES, classify

CATALOG = Path('.github/media-reference-release/authorization.json')
EXPECTED = sorted(set(PROFILES.values()))

def plan(catalog, current, fingerprint, valid_source):
    """Structural readiness, never a substitute for signed approval verification."""
    rows = [] if not isinstance(catalog, dict) or not isinstance(catalog.get('profiles'), list) else catalog['profiles']
    status = {}
    for provider in EXPECTED:
        matches = [r for r in rows if isinstance(r, dict) and classify(r.get('worker')) == provider]
        reason = 'missing-qualified-profile'
        reviewed = None
        if len(matches)>1:
            reason = 'duplicate-qualified-profile'
        elif len(matches)==1:
            a = matches[0].get('authorization')
            if not isinstance(a,dict):
                reason='missing-authorization'
            elif not all(isinstance(a.get(k),str) and SHA.fullmatch(a[k]) for k in SOURCE_KEYS):
                reason='invalid-reviewed-source'
            else:
                reviewed = a['candidateCommit']
                try:
                    if not valid_source(reviewed,a['candidateTree']):
                        reason='reviewed-source-not-available-ancestor'
                    elif fingerprint(reviewed)!=current:
                        reason='review-visual-inputs-changed'
                    else:
                        reason='current-source-signature-still-required'
                except (OSError,ValueError,KeyError,subprocess.SubprocessError):
                    reason='review-inputs-unavailable'
        status[provider]={'status':reason,'reviewedSource':reviewed}
    try:
        shape = coverage(catalog)
    except (AttributeError,TypeError,ValueError):
        shape = 'invalid-catalog'
    return {'stage':'visual-runner-authorization-readiness',
            'readyForProtectedVerification':shape is None and all(
                x['status']=='current-source-signature-still-required' for x in status.values()),
            'catalogIssue':shape,
            'providers':status,
            'nextAction':'Use only missing or stale profile evidence. Never reuse the other provider approval.'}

def run(root, head):
    def git(*args):
        return subprocess.check_output(['git',*args],cwd=root,text=True,timeout=12,
                                       stderr=subprocess.DEVNULL).strip()
    if not SHA.fullmatch(head) or git('rev-parse','HEAD')!=head:
        raise ValueError('wrong-checkout')
    catalog=None
    path=root/CATALOG
    if path.exists() or path.is_symlink():
        if path.is_symlink() or not path.is_file() or not 0<path.stat().st_size<=32768:
            raise ValueError('invalid-catalog')
        catalog=json.loads(path.read_bytes())
    with Blobs(root) as blobs:
        def fingerprint(ref):
            return dependency_hash(root,ref,blobs)[0]
        def valid_source(ref,tree):
            if git('rev-parse',ref+'^{tree}')!=tree:
                return False
            git('merge-base','--is-ancestor',ref,head)
            return True
        return {'head':head,**plan(catalog,fingerprint(head),fingerprint,valid_source)}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--head',required=True)
    parser.add_argument('--report-only',action='store_true')
    args=parser.parse_args()
    try:
        result=run(Path.cwd(),args.head)
    except (OSError,ValueError,KeyError,subprocess.SubprocessError):
        result={'stage':'visual-runner-authorization-readiness',
                'readyForProtectedVerification':False,'catalogIssue':'unavailable-readiness'}
    print(json.dumps(result,sort_keys=True))
    if not result['readyForProtectedVerification']:
        print('::notice::See visual runner readiness for the AWS and Azure approval status.')
        if not args.report_only:
            raise SystemExit(2)
if __name__=='__main__':
    main()
