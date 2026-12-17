"""Project exact Workspace binding differences without uploading raw receipts."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import json,re
STATES={'workspace-records','workspace-schema'}
COUNTS={'workspace-records':9,'workspace-schema':13}
MATCH=re.compile('[a-f0-9]{64}')
STATUSES={'matched','mismatch','missing-reference','invalid-reference','comparison-error',
          'missing-reference-set','invalid-reference-set'}
def need(ok,label):
    if not ok:raise ValueError(label)
def project(receipt,approved,read_reference,source,tree,run,attempt):
    need((receipt['sourceCommit'],receipt['sourceTree'],receipt['runId'],receipt['attempt'])==(source,tree,run,attempt),'receipt-identity')
    need(receipt['kind']=='sequence-comparison' and receipt['schemaVersion']==1,'receipt-schema')
    ob=receipt['binding']; old=approved['binding']; state=ob['state']
    need(state in STATES and old['state']==state and ob['project']==old['project']=='chromium-compact','receipt-scope')
    env=ob['environmentHash']; expected=old['environmentHash']
    need(all(MATCH.fullmatch(h) for h in (env,expected,ob['dependencyHash'],old['dependencyHash'])),'binding-identity')
    prefix='e2e/workspace/workspace-release.spec.ts-snapshots/sequence-'+state
    exact=prefix+'-env-'+env+'-chromium-compact-linux.json'
    legacy=prefix+'-chromium-compact-linux.json'
    ref=receipt['referenceManifest']; recorded=receipt['referenceManifestSha256']
    need(ref in (exact,legacy),'reference-path')
    reference=read_reference(ref)
    need(recorded==(sha256(reference).hexdigest() if reference is not None else None),'reference-digest')
    fields=sorted(k for k in set(old) | set(ob) if k in old and old[k]!=ob.get(k))
    if set(ob)!=set(old):fields.append('binding-key-set')
    statuses=Counter(row.get('status') for row in receipt['results'])
    need(set(statuses)<=STATUSES and sum(statuses.values())<=COUNTS[state],'frame-status-inventory')
    code=receipt['manifestError']
    need(code in (None,'invalid-reference-set','missing-reference-set'),'manifest-error-schema')
    return dict(state=state,manifestError=code,selected='exact' if ref==exact else 'legacy',
                complete=receipt['complete'] is True,expectedEnvironment=expected,observedEnvironment=env,
                differingApprovedFields=fields,statusCounts=dict(statuses))
