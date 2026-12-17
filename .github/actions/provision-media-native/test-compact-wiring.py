"""Exercise the actual invocation against the real entry guard; no privileged operations."""
from pathlib import Path
import os,subprocess
root=Path(__file__).parent
text=(root/'action.yml').read_text()
marker="if: inputs.compact-workspace == 'true'"
assert text.count(marker)==1 and text.index(marker)>text.index('Stage the reviewed Media launcher')
command=next(s.strip() for s in text.splitlines() if s.strip().startswith('bash "$GITHUB_ACTION_PATH/stage-required-adjacent-tools"'))
assert command.endswith(' compact-chromium-only')
fixture='a'*40
command=command.replace('$(git rev-parse HEAD)',fixture)
env={**os.environ,'GITHUB_ACTION_PATH':str(root.resolve()),'GITHUB_ACTIONS':'false','RUNNER_ENVIRONMENT':'offline','RUNNER_TEMP':'/tmp'}
def test(cmd,cause):
 result=subprocess.run(['bash','-c',cmd],env=env,text=True,capture_output=True,check=False,timeout=5)
 assert result.returncode==1 and f'stage={cause} exit=1 cleanup=0' in result.stdout,result.stdout
test(command.removesuffix(' compact-chromium-only'),'entry-argument-count')
test(command.replace(' compact-chromium-only',' wrong-mode'),'entry-mode')
test(command,'entry-hosted-context' if os.geteuid()!=0 else 'entry-non-root')
print('Exact composite command passes argument checks; missing or wrong mode fails before setup.')
