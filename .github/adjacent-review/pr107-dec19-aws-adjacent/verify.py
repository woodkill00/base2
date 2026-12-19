import copy, hashlib, json, pathlib, re, subprocess, sys, zipfile

SOURCE = '7029f5b8ea823f53f56b48bdc2985401a4ea6f54'
TREE = '7e722d12e51be117bae501cdfce420f2b3b82945'
BASE = '79dfe99248697c00bb0bb63db31102e12768a2c6'
DEPENDENCY = 'e14ec23a59d7dda04d0f30555e8a7d2789ac98ac97dd82c04e4aa437424d02b2'
DIGEST = 'c08e117aac8581b3ea817ccbca0de9d9b1a6a489e5eaa1904552bbf4dd3eb0ee'
RUN = '50449230801'
JOB = 155664341253
ARTIFACT = 17293914673
SUITES = {
    'journeys': ('journeys/public-journeys.spec.ts-snapshots', r'journey-contact-received', 1, 4, 1),
    'volcano': ('layout/volcano-preservation.spec.ts-snapshots', r'named-route-[a-f0-9]{20}', 22, 88, 3),
    'workspace': ('workspace/workspace-release.spec.ts-snapshots', r'workspace-(exports|imports|records|schema)', 20, 170, 4),
}
FORMS_APPLIED = 'fa9e17456afcf19be50fc24a4d3042bdffef9678'
FORMS_TREE = '031d7b789fdaa3a459f6ee3bc2af4f829134a366'
FORM_PINS = {
    'named-route-f07688a6603ccb2cfb12': ('7408933f7ff48a1e86d0b2337f74e85cf2a4c0aba81b03b3f7c2d3dbe19dccca','d0c57404324d4ec0e8be20b52f6bf88f8552f89a6b5902440b9cbc06ff744fe4'),
    'named-route-4aca76737b8f900cafe4': ('c378cc9ecc9f3e07a1c67ad85021f60167ab84e8bfa7c0320e04a2a93ed2bca9','b476370cb8eda4495b21b251209ad6965b96877700e247a52803e095ad3027a9'),
}
CONFIG = {
    'architecture': 'x64', 'browserVersion': '159.0.8154.58', 'kernel': '7.0.0-1018-aws',
    'node': 'v24.20.0', 'platform': 'linux', 'runnerImage': 'ubuntu24', 'runnerVersion': '20261129.29.1',
}

def digest(data):
    return hashlib.sha256(data).hexdigest()

def git(*args):
    return subprocess.check_output(['git', *args])

def committed(path):
    return git('show', SOURCE + ':' + path)

def unique(items):
    result = dict(items)
    assert len(result) == len(items)
    return result

def load(data):
    return json.loads(data, object_pairs_hook=unique)

def read_archive(path):
    assert digest(path.read_bytes()) == DIGEST
    docs = {}
    names = {'frontend-npm.json'} | {suite+'-chromium'+tail+'.json' for suite in SUITES for tail in ('', '-host')}
    with zipfile.ZipFile(path) as z:
        assert len(z.infolist()) == len(names) and set(z.namelist()) == names
        for entry in z.infolist():
            assert not entry.is_dir() and entry.file_size <= 1024**2
            assert (entry.external_attr >> 16) & 0o170000 in (0, 0o100000)
            docs[entry.filename] = load(z.read(entry))
    return docs

def prior_forms_approval():
    assert git('rev-parse',FORMS_APPLIED+'^{tree}').decode().strip() == FORMS_TREE
    git('merge-base','--is-ancestor',FORMS_APPLIED,SOURCE)
    folder='react-app/e2e/layout/volcano-preservation.spec.ts-snapshots'
    changed=git('diff','--name-only',FORMS_APPLIED+'^',FORMS_APPLIED,'--',folder).decode().splitlines()
    for state,(old,new) in FORM_PINS.items():
        for label in ('overview','000'):
            png=f'{folder}/sequence-{state}-{label}-chromium-linux.png'
            assert png in changed
            assert digest(git('show',FORMS_APPLIED+'^:'+png)) == old
            assert digest(git('show',FORMS_APPLIED+':'+png)) == digest(committed(png)) == new
        qualified=[]
        for f in changed:
            if not (f.startswith(f'{folder}/sequence-{state}-env-') and f.endswith('-chromium-linux.json')):
                continue
            manifest=load(git('show',FORMS_APPLIED+':'+f))
            images={i['name']:i['sha256'] for i in manifest['images']}
            if any(images.get(f'sequence-{state}-{k}.png') != new for k in ('overview','000')):
                continue
            review_path=f[:-5]+'.review.json'
            assert review_path in changed
            review=git('show',FORMS_APPLIED+':'+review_path)
            assert digest(review) == manifest['review']['recordSha256'] and load(review)['decision']=='approved-sequence'
            qualified.append(f)
        assert len(qualified) == 1

def build(docs):
    rows = []
    for suite, (folder, state_pattern, count, frames, proofs) in SUITES.items():
        name = suite+'-chromium'
        result, host = docs[name+'.json'], docs[name+'-host.json']
        assert (result['source'], result['tree'], str(result['run']), str(result['attempt'])) == (SOURCE,TREE,RUN,'1')
        assert result['nativeExits'] == [1] and result['blockers'] == result['missingScopes'] == []
        assert result['scopeCount'] == result['expectedScopes'] == len(result['rows']) == count
        assert result['frameCount'] == result['frameMatches'] == frames
        assert (host['suite'],host['engineGroup'],host['wrapperExit'],host['firstObservedCause']) == (suite,'chromium',1,'sequence-binding')
        runtime = unique([(x['environmentHash'],x) for x in host['runtimeEvidence']])
        assert len(runtime) == proofs
        for key,value in runtime.items():
            assert re.fullmatch(r'[0-9a-f]{64}',key) and value['engine'] == 'chromium'
            fields = value['runtimeFields']
            assert {k:fields[k] for k in CONFIG} == CONFIG and re.fullmatch(r'[0-9a-f]{64}',fields['fontsHash'])
        assert set(runtime) == {r['environmentHash'] for r in result['rows']}
        assert len({(r['project'], r['state']) for r in result['rows']}) == count
        for r in result['rows']:
            project,state,e = r['project'],r['state'],r['environmentHash']
            assert r['suite'] == suite and r['dependencyHash'] == DEPENDENCY
            assert re.fullmatch(r'chromium(?:-[a-z0-9-]+)?',project) and re.fullmatch(state_pattern,state)
            expected = ['dependencyHash'] if suite == 'journeys' else ['dependencyHash','environmentHash']
            assert r['differingFields'] == expected
            prefix = 'react-app/e2e/'+folder+'/sequence-'+state
            candidate = prefix+'-env-'+e+'-'+project+'-linux.json'
            fallback = prefix+'-'+project+'-linux.json'
            path = candidate if git('ls-tree','--name-only',SOURCE,'--',candidate).strip() else fallback
            raw = committed(path)
            assert digest(raw) == r['referenceSha256']
            old = load(raw); binding = old['binding']; review_path = path[:-5]+'.review.json'
            review_raw = committed(review_path); review = load(review_raw)
            assert digest(review_raw) == old['review']['recordSha256'] and review['decision']=='approved-sequence'
            assert git('rev-parse',review['sourceCommit']+'^{tree}').decode().strip() == review['sourceTree']
            git('merge-base','--is-ancestor',review['sourceCommit'],SOURCE)
            assert binding['project'] == project and binding['state'] == state
            assert binding['dependencyHash'] != DEPENDENCY and ((binding['environmentHash'] != e) == ('environmentHash' in expected))
            assert len(old['images']) == len(r['frames'])
            assert len({f['label'] for f in r['frames']}) == len(r['frames'])
            immutable = []
            for image,frame in zip(old['images'],r['frames']):
                label = frame['label']; assert re.fullmatch(r'overview|[0-9]{3}',label)
                assert frame['match'] is True and re.fullmatch(r'[0-9a-f]{64}',frame['actualSha256'])
                assert image['name'] == f'sequence-{state}-{label}.png'
                if 'historicalManifestFrameSha256' in frame:
                    assert suite == 'volcano' and project == 'chromium' and label in {'overview','000'}
                    assert frame['historicalManifestFrameSha256'] == image['sha256']
                    assert FORM_PINS.get(state) == (image['sha256'],frame['approvedSha256'])
                else:
                    assert image['sha256'] == frame['approvedSha256']
                assert digest(committed(prefix+'-'+label+'-'+project+'-linux.png')) == frame['approvedSha256']
                immutable.append(dict(image,sha256=frame['approvedSha256']))
            rows.append(dict(suite=suite,project=project,state=state,priorManifestPath=path,priorManifestSha256=digest(raw),
                             priorReviewPath=review_path,priorReviewSha256=digest(review_raw),manifestPath=candidate,reviewPath=candidate[:-5]+'.review.json',
                             proposedBinding=dict(binding,dependencyHash=DEPENDENCY,environmentHash=e),immutableImages=immutable,
                             comparison=r['frames'],runtime=runtime[e]))
        assert sum(len(r['comparison']) for r in rows if r['suite']==suite) == frames
    assert len(rows) == 43 and len({r['manifestPath'] for r in rows}) == 43
    all_frames = [f for r in rows for f in r['comparison']]
    assert len(all_frames) == 262 and sum(f['approvedSha256']==f['actualSha256'] for f in all_frames) == 50
    assert sum('historicalManifestFrameSha256' in f for f in all_frames) == 4
    return dict(schemaVersion=1,decision='unsigned-proposal-not-approval',requiresExactOwnerApproval=True,
                nativeVerdict='failed-sequence-binding',sourceCommit=SOURCE,sourceTree=TREE,provider='aws',
                artifact=ARTIFACT,archiveSha256=DIGEST,run=RUN,attempt='1',job=JOB,pngChanges=False,rows=rows)

def main():
    assert git('rev-parse','HEAD').decode().strip() == SOURCE
    assert git('rev-parse','HEAD^{tree}').decode().strip() == TREE
    git('merge-base','--is-ancestor',BASE,SOURCE)
    prior_forms_approval()
    docs = read_archive(pathlib.Path(sys.argv[1]))
    output = build(docs)
    for mutation in ('source','missing','runtime','pixels','wrong-reference','native','attempt','form-relink'):
        bad = copy.deepcopy(docs)
        row=bad['journeys-chromium.json']; host=bad['journeys-chromium-host.json']
        if mutation == 'source': row['source'] = '0'*40
        if mutation == 'missing': row['rows'].pop()
        if mutation == 'runtime': host['runtimeEvidence'][0]['runtimeFields']['kernel']='7.0.0-1020-azure'
        if mutation == 'pixels': row['rows'][0]['frames'][0]['match']=False
        if mutation == 'wrong-reference': row['rows'][0]['referenceSha256']='0'*64
        if mutation == 'native': host['firstObservedCause']='assertion'
        if mutation == 'attempt': row['attempt']='2'
        if mutation == 'form-relink': row['rows'][0]['frames'][0]['historicalManifestFrameSha256']='0'*64
        try: build(bad)
        except (AssertionError,KeyError): pass
        else: raise AssertionError('accepted invalid '+mutation)
    print(json.dumps(output, sort_keys=True, indent=2))

if __name__ == '__main__':
    main()
