"""One-time publication of the already assembled Shirube OS v2026.03.16 draft."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

from . import actions
from .release_event import MAIN_REF, REPO, REPO_ID, is_sha, same_repo
from .source_contract import LIMIT, filename
from .sources import sha256

VERSION = 'v2026.03.16'
SOURCE = '8f601c57239e4f3bb0d250b0cc3a4085d80cafab'
RELEASE_ID = 490532649
RELEASE = f'releases/{RELEASE_ID}'
ORIGINAL_RUN = 50698212848
ORIGINAL_ATTEMPT = 2
ORIGINAL_JOB = 156550216527
WORKFLOW = '.github/workflows/recover-release.yml'
DRAFT_BODY = 'f86cab205a3d849713e609386c0c1531dc0fae2439ac38c58c1b917fa152d773'
METADATA = {
    'manifest.json': (914157335, 62721, '1b9913bc2817b581f461a91ea00dbb501db5ab11234d572e98f76be9853105fd'),
    'SHA256SUMS': (914157337, 20612, '171e66ebaca1267bc89cfe685ac38f7f6e609c1a5c2cdac27e575f6dc3c13dd6'),
}
PAYLOAD_COUNT = 178
HEADROOM = 2 * 1024**3


def require(condition, message):
    if not condition:
        raise ValueError(message)


def api(path):
    return actions.gh('api', f'repos/{REPO}/{path}', json_result=True, timeout=30)


def pages(path):
    return actions.gh('api', '--paginate', '--slurp', f'repos/{REPO}/{path}', json_result=True, timeout=60)


def original_evidence():
    path = f'actions/runs/{ORIGINAL_RUN}/attempts/{ORIGINAL_ATTEMPT}'
    run = api(path)
    require(run.get('id') == ORIGINAL_RUN and run.get('run_attempt') == ORIGINAL_ATTEMPT
            and run.get('workflow_id') == 414368882 and run.get('path') == '.github/workflows/release.yml'
            and run.get('event') == 'push' and run.get('head_branch') == 'main'
            and run.get('head_sha') == SOURCE and run.get('status') == 'completed'
            and run.get('conclusion') == 'cancelled' and same_repo(run.get('repository'))
            and same_repo(run.get('head_repository')), 'Original release attempt identity differs')
    jobs = [job for page in pages(path+'/jobs?per_page=100') for job in page['jobs']
            if job.get('name') == 'publish']
    require(len(jobs) == 1, 'Original publish job is missing or ambiguous')
    job = jobs[0]
    require(job.get('id') == ORIGINAL_JOB and job.get('head_sha') == SOURCE
            and job.get('run_id') == ORIGINAL_RUN and job.get('status') == 'completed'
            and job.get('conclusion') == 'cancelled', 'Original publish job identity differs')
    steps = {(step.get('number'), step.get('name'), step.get('conclusion')) for step in job['steps']}
    require((3, 'Verify both candidates, sources, checksums and every required gate', 'success') in steps
            and (4, 'Run actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9', 'cancelled') in steps
            and (5, 'Publish only after successful verified Actions artifact upload', 'skipped') in steps,
            'Original draft verification or interruption evidence differs')


def context():
    env = os.environ
    head = env.get('GITHUB_SHA')
    run_id = env.get('GITHUB_RUN_ID', '')
    attempt = env.get('GITHUB_RUN_ATTEMPT', '')
    expected = {'GITHUB_REPOSITORY': REPO, 'GITHUB_REPOSITORY_ID': str(REPO_ID),
                'GITHUB_EVENT_NAME': 'workflow_dispatch', 'GITHUB_REF': MAIN_REF,
                'GITHUB_REF_PROTECTED': 'true', 'GITHUB_WORKFLOW_REF': f'{REPO}/{WORKFLOW}@{MAIN_REF}',
                'GITHUB_WORKFLOW_SHA': head}
    require(is_sha(head) and head != SOURCE and run_id != str(ORIGINAL_RUN)
            and all(re.fullmatch('[1-9][0-9]*', value) for value in (run_id, attempt))
            and all(env.get(key) == value for key, value in expected.items()), 'Protected main recovery dispatch required')
    event = json.loads(Path(env['GITHUB_EVENT_PATH']).read_text())
    require(event.get('ref') == MAIN_REF and event.get('inputs') in (None, {})
            and same_repo(event.get('repository')), 'Unexpected recovery dispatch payload')
    controller = Path(env['GITHUB_WORKSPACE'])/'controller'
    require(Path.cwd() == controller == Path(__file__).resolve().parents[1], 'Separate controller checkout required')
    actions.identity(head)
    subprocess.run(['git', 'merge-base', '--is-ancestor', SOURCE, head], check=True)
    run = api(f'actions/runs/{run_id}/attempts/{attempt}')
    require(run.get('id') == int(run_id) and run.get('run_attempt') == int(attempt)
            and run.get('head_sha') == head and run.get('head_branch') == 'main'
            and run.get('event') == 'workflow_dispatch' and run.get('path') == WORKFLOW
            and run.get('status') == 'in_progress' and same_repo(run.get('repository'))
            and same_repo(run.get('head_repository')), 'Recovery run is not the active protected main dispatch')
    return {'run': run_id, 'attempt': attempt, 'head': head}


def verify_tag(*, required):
    ref = f'refs/tags/{VERSION}'
    matches = [item for page in pages(f'git/matching-refs/tags/{VERSION}') for item in page
               if item.get('ref') == ref]
    require(len(matches) == 1 or (not matches and not required), 'Missing or ambiguous fixed release tag')
    if matches:
        target = matches[0]['object']
        seen = set()
        while target.get('type') == 'tag':
            sha = target.get('sha')
            require(is_sha(sha) and sha not in seen and len(seen) < 8, 'Unexpected annotated tag chain')
            seen.add(sha)
            target = api(f'git/tags/{sha}')['object']
        require(target.get('type') == 'commit' and target.get('sha') == SOURCE, 'Release tag targets another source')


def live_release():
    release = api(RELEASE)
    require(release.get('id') == RELEASE_ID and release.get('tag_name') == VERSION
            and release.get('target_commitish') == SOURCE and release.get('name') == f'Shirube OS {VERSION}'
            and release.get('prerelease') is False and type(release.get('draft')) is bool,
            'Unexpected release identity')
    release['assets'] = [asset for page in pages(RELEASE+'/assets?per_page=100') for asset in page]
    inventory(release)
    return release


def inventory(release):
    assets = release['assets']
    result = {filename(asset.get('name')): asset for asset in assets}
    require(len(assets) == len(result) == len({a.get('id') for a in assets}) == PAYLOAD_COUNT + len(METADATA),
            'Incomplete or ambiguous assembled draft inventory')
    require(all(type(a.get('id')) is int and a['id'] > 0 and type(a.get('size')) is int
                and 0 < a['size'] < LIMIT and a.get('state') == 'uploaded'
                and re.fullmatch('sha256:[0-9a-f]{64}', a.get('digest') or '') for a in assets),
            'A release asset has no valid size, digest or uploaded state')
    for name, (id_, size, digest) in METADATA.items():
        asset = result.get(name, {})
        require((asset.get('id'), asset.get('size'), asset.get('digest')) == (id_, size, 'sha256:'+digest),
                f'Fixed integrated metadata differs: {name}')
    return result


def owned_draft(release):
    body = release.get('body')
    require(release['draft'] is True and isinstance(body, str)
            and hashlib.sha256(body.encode()).hexdigest() == DRAFT_BODY, 'Fixed draft ownership or notes changed')
    records = actions.releases()
    require([r.get('id') for r in records if r.get('tag_name') == VERSION] == [RELEASE_ID],
            'Version no longer uniquely identifies the fixed draft')
    actions.require_not_superseded(VERSION, records)
    verify_tag(required=False)


def snapshot(release):
    # GitHub changes the browser URL from draft to tagged when publishing.
    assets = [{k: v for k, v in a.items() if k != 'browser_download_url'} for a in release['assets']]
    return hashlib.sha256(json.dumps(actions.release_snapshot(dict(release, assets=assets)),
                                     sort_keys=True).encode()).hexdigest()


def verify_files(root, assets):
    require({p.name for p in root.iterdir()} == set(assets), 'Downloaded release inventory differs')
    for name, (_, size, digest) in METADATA.items():
        path = root/name
        require(path.stat().st_size == size and sha256(path) == digest, f'Integrated metadata bytes differ: {name}')
    manifest = json.loads((root/'manifest.json').read_text())
    payload = manifest['assets']
    expected = {item['name']: (item['size'], 'sha256:'+item['sha256']) for item in payload}
    actual = {name: (item['size'], item['digest']) for name, item in assets.items() if name not in METADATA}
    require(len(payload) == len(expected) == PAYLOAD_COUNT and expected == actual,
            'Remote asset sizes or digests differ from the fixed manifest')


def product_validation(root):
    source = Path(os.environ['GITHUB_WORKSPACE'])/'original-source'
    validator = '''
from pathlib import Path
import sys
sys.path.insert(0, str(Path.cwd()))
from producer import actions, release
root, commit, version = sys.argv[1:]
actions.identity(commit)
release.validate(Path(root), commit, version)
'''
    subprocess.run([sys.executable, '-I', '-B', '-c', validator, str(root), SOURCE, VERSION],
                   cwd=source, env={'PATH': os.defpath, 'LANG': 'C.UTF-8'}, check=True)


def recovery_root():
    return Path(os.environ['RUNNER_TEMP'])/'shirube-recover16'


def verify():
    run = context()
    original_evidence()
    release = live_release()
    if release['draft']:
        owned_draft(release)
    else:
        verify_tag(required=True)
    assets = inventory(release)
    root = recovery_root()
    require(shutil.disk_usage(root.parent).free >= sum(a['size'] for a in assets.values()) + HEADROOM,
            'Insufficient free disk to verify the complete release')
    root.mkdir()
    public = root/'public'
    print(f'Downloading {len(assets)} existing release files for verification', flush=True)
    actions.download(VERSION, public)
    verify_files(public, assets)
    product_validation(public)
    before = snapshot(release)
    require(snapshot(live_release()) == before, 'Release changed during byte validation')
    if release['draft']:
        (root/'proof.json').write_text(json.dumps({'run': run, 'snapshot': before}))
        actions.emit({'publish': 'true'})
    else:
        verify_tag(required=True)
        actions.emit({'publish': 'false'})
    print(f'Validated all assets for {VERSION} from {SOURCE}', flush=True)


def read_with_retry(read):
    for delay in (0, 5, 15):
        if delay:
            time.sleep(delay)
        try:
            return read()
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            failure = error
    raise failure


def promote():
    run = context()
    root = recovery_root()
    proof = json.loads((root/'proof.json').read_text())
    require(proof['run'] == run, 'Validated bytes belong to a different recovery run or attempt')
    artifact_id = os.environ.get('SHIRUBE_ACTIONS_ARTIFACT_ID', '')
    digest = os.environ.get('SHIRUBE_ACTIONS_ARTIFACT_DIGEST', '')
    require(re.fullmatch('[1-9][0-9]*', artifact_id) and re.fullmatch('[0-9a-f]{64}', digest),
            'Successful current Actions upload outputs required')
    artifact = read_with_retry(lambda: api(f'actions/artifacts/{artifact_id}'))
    actions.artifact_evidence(artifact, artifact_id, digest, run['run'], run['attempt'], VERSION, SOURCE,
                              workflow_head=run['head'])
    live = live_release()
    owned_draft(live)
    require(snapshot(live) == proof['snapshot'], 'Draft changed after verification')
    notes = (live['body'] + f'\n\nRecovery source: {SOURCE}\nRecovery controller: {run["head"]}\n'
             f'Original run: https://github.com/{REPO}/actions/runs/{ORIGINAL_RUN}/attempts/{ORIGINAL_ATTEMPT}\n'
             f'Verified Actions artifact: https://github.com/{REPO}/actions/runs/{run["run"]}/artifacts/{artifact_id}\n'
             f'Artifact SHA256: {digest}\n')
    expected = snapshot(dict(live, body=notes, draft=False))
    patch = root/'publish.json'
    with patch.open('x') as stream:
        json.dump({'body': notes, 'draft': False}, stream)

    def readback():
        current = live_release()
        require(not current['draft'], 'Release is still a draft after the publication request')
        require(snapshot(current) == expected, 'Published release or inventory does not match the verified draft')
        verify_tag(required=True)

    try:
        actions.gh('api', '--method', 'PATCH', f'repos/{REPO}/{RELEASE}', '--input', str(patch), timeout=30)
    except subprocess.CalledProcessError as error:
        print(f'Publication request failed (gh exit {error.returncode}). Checking the actual release state.', flush=True)
    except (OSError, subprocess.SubprocessError) as error:
        print(f'Publication response was not received ({type(error).__name__}). Checking the actual release state.', flush=True)
    read_with_retry(readback)
    print(f'Published and verified {VERSION} on release {RELEASE_ID}', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=('verify', 'promote'))
    {'verify': verify, 'promote': promote}[parser.parse_args().operation]()
