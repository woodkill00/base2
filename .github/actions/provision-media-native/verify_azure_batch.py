"""Additional exact approval route. Returns proof data, never writes a seal."""
import hashlib,json,re

SRC='1c7ac0c624a56943db5f27324bc9be5e7e2088ed'; TREE='99fa491ea81e633e170a39934b7981a6e0b74039'
APP=49994295058; RUN=49990697266
APP_HEAD='f54cbc67df19e4c860b025b94bcc51881f8b53bb'; RUN_HEAD='0b18de86cceb9cc95b382bfd25d2d29f0242adac'
APP_WORKFLOW='.github/workflows/pr107-batch-reference-metadata-review-once.yml'
CAPTURE_WORKFLOW='.github/workflows/pr107-batched-visual-qualification-once.yml'
PROPOSAL='cfd601bb7be051852494314bbc21577438800a57edbc60557c5cef412bf0fa2d'
MEDIA='821aa6b9e5654840e5647f06d0378e8f7f5b2a94f0919f33b92b6cadc7edc418'
WORKER=dict(architecture='x86_64',image='20261129.29.1',kernel='7.0.0-1020-azure',os='ubuntu',osVersion='24.04')
def need(c,v):
 if not c: raise ValueError(v)
def h(d):return hashlib.sha256(d).hexdigest()
def owner(rows):
 x=[r for r in rows if any(e.get('id')==30904031875 and e.get('name')=='base2-media-reference-review' for e in r.get('environments',[]))]
 need(len(x)==1 and x[0]['state']=='approved' and x[0]['user']['id']==43331523 and x[0]['user']['type']=='User','exact-owner-decision')
def matched(log, job, pred):
 need(0<len(log)<=2*1024*1024,'logged-evidence-size')
 stamp=re.compile(r'^20[0-9]{2}-[0-9]{2}-[0-9]{2}T[0-9:.]+Z ')
 selected=[]
 for l in log.decode().splitlines():
  parts=l.split('\t',2)
  if len(parts)==3 and parts[0]==job:
   m=stamp.match(parts[2])
   if m:
    v=parts[2][m.end():]
    if pred(v): selected.append(v)
 return selected
def verify(*,worker,review,reviewjob,workflow,decisions,reviewlog,source,capture,capturejob,captureowners,capturelog,reviewbytes,capturebytes,proposal,media):
 need(worker==WORKER,'worker-profile-not-reviewed')
 need((workflow['id'],workflow['path'])==(457548699,APP_WORKFLOW),'approval-workflow-identity')
 need((review['id'],review['workflow_id'],review['head_sha'],review['path'],review['event'],review['head_branch'],review['run_attempt'],review['status'],review['conclusion'],review['repository']['full_name'])==(APP,457548699,APP_HEAD,APP_WORKFLOW,'push','base2-media-reference-approval',1,'completed','success','woodkill00/base2'),'approval-run-identity')
 need((reviewjob['id'],reviewjob['head_sha'],reviewjob['run_attempt'],reviewjob['status'],reviewjob['conclusion'])==(154105120184,APP_HEAD,1,'completed','success') and any(s['name']=='Validate exact owner decision and signed-off evidence inventory' and s['conclusion']=='success' for s in reviewjob['steps']),'approval-job-identity')
 owner(decisions); owner(captureowners)
 need((source['sha'],source['tree']['sha'])==(SRC,TREE),'source-identity')
 need((capture['id'],capture['workflow_id'],capture['head_sha'],capture['path'],capture['event'],capture['run_attempt'],capture['status'],capture['conclusion'],capture['repository']['full_name'])==(RUN,457528406,RUN_HEAD,CAPTURE_WORKFLOW,'push',1,'completed','failure','woodkill00/base2'),'evidence-run-identity')
 need((capturejob['id'],capturejob['name'],capturejob['head_sha'],capturejob['run_attempt'],capturejob['status'],capturejob['conclusion'])==(154095450811,'media',RUN_HEAD,1,'completed','failure'),'evidence-job-identity')
 need(h(reviewbytes)=='3cfa2b986a1fb73b941cb73906e7b58194a6eaa54944b8bbbb8966b5a3cfb332' and h(capturebytes)=='54cd2aaa105ff72a4d0c35b21f8fc252f7ee883bf21c2771f22c8a31e4d6ab80','workflow-content-digest')
 need(h(proposal)==PROPOSAL and h(media)==MEDIA,'approval-projection-digest')
 target=f'protected-metadata-review approved bundle={PROPOSAL} profile=exact-observed-azure-visual-only scopes=84 prior-owner-approved-frame-replacements=4 source={SRC} run={APP}'
 need(matched(reviewlog,'review',lambda x:x.startswith('protected-metadata-review '))==[target],'protected-approval-marker')
 need(matched(capturelog,'media',lambda x:x.startswith('runnerImage='))==['runnerImage=20261129.29.1 kernel=7.0.0-1020-azure'],'actual-worker-evidence')
 proof=matched(capturelog,'media',lambda x:x.startswith('{"key":"actual-test-renderer-proof"'))
 need(len(proof)==1,'renderer-evidence')
 sandbox=json.loads(proof[0])['value']
 need(sandbox['exactBrowserProcess'] is True and sandbox['engine']['uid']==sandbox['renderer']['uid'] and sandbox['renderer']['uid']>0 and sandbox['renderer']['ns']>sandbox['engine']['ns'] and sandbox['renderer']['seccomp']==2,'sandbox-evidence')
 summary=matched(capturelog,'media',lambda x:x.startswith('{"kind":"media-full-matrix-evidence"'))
 need(len(summary)==1,'sequence-evidence')
 out=json.loads(summary[0]); need((out['scopeCount'],out['passedFrames'],out['failedFrames'])==(35,141,0),'sequence-pixel-proof')
 need(matched(capturelog,'media',lambda x:x.startswith('Private trial cleanup verified.'))==['Private trial cleanup verified.'],'cleanup-evidence')
 return {'source':SRC,'tree':TREE,'bundleSHA256':PROPOSAL,'projectionSHA256':MEDIA,'profile':WORKER,'protectedApprovalRun':APP,'mediaEvidenceRun':RUN}
