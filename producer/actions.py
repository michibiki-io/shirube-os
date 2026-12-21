"""Trusted main-push release orchestration. Never used by untrusted PR CI."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from .integration import preflight as integration_preflight
from .policy import next_version, release_notes, VERSION_PATTERN, version_parts, require_stream_version
from .release_event import REPO, REPO_ID, admitted_pr_number, is_sha, merged_to_main, push_before
from .release import validate, RELEASE_ASSET_LIMIT
from .sources import sha256

from . import release_plan


def changed_file_paths(pages, expected):
    """Require the complete API inventory; include both sides of every rename."""
    if type(expected) is not int or expected <= 0:
        raise ValueError('A positive changed-file count is required')
    if not isinstance(pages, list) or not pages or any(not isinstance(page, list) for page in pages):
        raise ValueError('Malformed changed-file pages')
    changed = [item for page in pages for item in page]
    if len(changed) != expected:
        raise ValueError('Incomplete changed-file inventory; refusing to classify trigger')

    def path(value):
        if (not isinstance(value, str) or not value
                or any(c in value for c in ('\\', '\x00', '\n', '\r'))
                or any(part in {'', '.', '..'} for part in value.split('/'))):
            raise ValueError('Malformed changed-file path')
        return value

    paths, seen = [], set()
    for item in changed:
        if (not isinstance(item, dict) or not isinstance(item.get('status'), str)
                or item['status'] not in {
                'added', 'removed', 'modified', 'renamed', 'copied', 'changed', 'unchanged'}):
            raise ValueError('Malformed changed-file record')
        name = path(item.get('filename'))
        if name in seen:
            raise ValueError('Duplicate changed-file record')
        seen.add(name)
        paths.append(name)
        if item['status'] == 'renamed' or 'previous_filename' in item:
            paths.append(path(item.get('previous_filename')))
    return paths


def artifact_evidence(artifact, artifact_id, digest, run_id, attempt, version, commit, *, workflow_head=None):
    """Check upload ownership. A recovery controller can have a distinct workflow head."""
    expected_head = commit if workflow_head is None else workflow_head
    if (not re.fullmatch(r'[1-9][0-9]*', str(artifact_id))
            or not re.fullmatch(r'[1-9][0-9]*', str(run_id))
            or not re.fullmatch(r'[1-9][0-9]*', str(attempt))
            or not re.fullmatch('[0-9a-f]{64}', digest or '')):
        raise ValueError('Successful Actions artifact upload evidence is required')
    if (artifact.get('id') != int(artifact_id)
            or artifact.get('workflow_run', {}).get('id') != int(run_id)
            or artifact.get('workflow_run', {}).get('repository_id') != REPO_ID
            or artifact.get('workflow_run', {}).get('head_sha') != expected_head
            or artifact.get('name') != f'shirube-os-{version}-{commit}-{attempt}'
            or artifact.get('expired') is not False
            or artifact.get('digest') != 'sha256:'+digest):
        raise ValueError('Actions artifact identity/run/name/digest/expiry mismatch')
    try:
        expiry = datetime.fromisoformat(artifact['expires_at'].replace('Z', '+00:00'))
        if expiry <= datetime.now(timezone.utc):
            raise ValueError('Actions artifact expired')
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError('Actions artifact expiry is required') from error


def release_snapshot(live):
    """Stable ownership and complete asset identity; download counts may change."""
    fields = ('id', 'node_id', 'name', 'label', 'size', 'digest', 'state',
              'content_type', 'url', 'browser_download_url', 'created_at', 'updated_at')
    assets = live['assets']
    if len({a['id'] for a in assets}) != len(assets) or len({a['name'] for a in assets}) != len(assets):
        raise ValueError('Ambiguous release asset inventory')
    return ({k: live.get(k) for k in ('id', 'tag_name', 'target_commitish', 'body',
                                     'name', 'prerelease', 'draft')},
            sorted([tuple(a.get(k) for k in fields) + ((a.get('uploader') or {}).get('id'),)
                    for a in assets], key=lambda a: a[0]))


def unchanged_draft(version, commit, snapshot):
    live = require_draft(version, commit)
    if release_snapshot(live) != snapshot:
        raise ValueError('Draft ownership or asset inventory changed')
    return live


def gh(*args, json_result=False, timeout=None):
    options = {'timeout': timeout} if timeout is not None else {}
    value = subprocess.check_output(['gh', *args], text=True, **options)
    return json.loads(value) if json_result else value


def git(*args):
    return subprocess.check_output(['git', *args], text=True).strip()


def identity(commit):
    if not re.fullmatch('[0-9a-f]{40}', commit) or git('rev-parse', 'HEAD') != commit:
        raise ValueError('Release checkout does not match the exact merged commit')
    if git('status', '--porcelain'):
        raise ValueError('Release source checkout must be clean')


def releases():
    pages = gh('api', '--paginate', '--slurp', f'repos/{REPO}/releases', json_result=True)
    return [item for page in pages for item in page]


def get_release(version, include_drafts=False):
    if include_drafts:
        # GitHub's get-by-tag endpoint returns published releases only. Drafts
        # are visible in the paginated releases list to users with push access.
        matching = [record for record in releases() if record['tag_name'] == version]
        if len(matching) > 1:
            raise ValueError('Ambiguous releases for the candidate version')
        if matching and matching[0]['draft']:
            return matching[0]
    return gh('api', f'repos/{REPO}/releases/tags/{version}', json_result=True)


def require_draft(version, commit):
    live = get_release(version, include_drafts=True)
    if not live['draft'] or live['target_commitish'] != commit:
        raise ValueError('Refusing to mutate a published release or another source candidate')
    return live


def require_not_superseded(version, existing=None):
    if existing is None:
        existing = releases()
    if any(not r['draft'] and not r['prerelease'] and
           re.fullmatch(VERSION_PATTERN,r['tag_name']) and
           version_parts(r['tag_name']) > version_parts(version) for r in existing):
        raise ValueError('Draft release has been superseded by a newer published version')


def download(version, destination):
    destination.mkdir(parents=True, exist_ok=False)
    gh('release', 'download', version, '--repo', REPO, '--dir', str(destination))


def verify_published(version, commit):
    live = get_release(version)
    if live['draft']:
        raise ValueError('Expected a published release')
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)/'published'
        download(version, root)
        validate(root, commit, version)
        expected = {p.name for p in root.iterdir()}
        if expected != {a['name'] for a in live['assets']}:
            raise ValueError('Published asset inventory changed during verification')
        # Downloaded bytes, metadata and source inventories were all verified;
        # no build/upload/update is permitted on this path.
    return 'NO_OP'


def emit(values):
    with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
        for key,value in values.items():
            encoded = json.dumps(value, separators=(',',':')) if isinstance(value, dict) else str(value)
            if '\n' in encoded or '\r' in encoded:
                raise ValueError('Multiline Actions output is not allowed')
            output.write(f'{key}={encoded}\n')


def individual_commits(pr, base):
    """Collect original PR messages relative to the immutable pre-push tip."""
    head = (pr.get('head') or {}).get('sha')
    expected = pr.get('commits')
    if any(not isinstance(sha, str) or not re.fullmatch('[0-9a-f]{40}', sha)
           for sha in (base, head)):
        raise ValueError('Individual PR commit metadata requires full base/head SHAs')
    if type(expected) is not int or expected <= 0:
        raise ValueError('Individual PR commit metadata requires a positive commit count')
    # PR commit listing is capped at 250; comparison pagination retains all
    # commits, including original messages after squash or rebase merges.
    pages = gh('api', '--paginate', '--slurp',
               f'repos/{REPO}/compare/{base}...{head}?per_page=100', json_result=True)
    raw_commits = []
    for page in pages:
        if page.get('base_commit', {}).get('sha') != base:
            raise ValueError('PR comparison base does not match the event')
        total = page.get('total_commits')
        if type(total) is not int or total != expected:
            raise ValueError('PR comparison total does not match the event commit count')
        raw_commits.extend(page['commits'])
    shas = [item['sha'] for item in raw_commits]
    if len(shas) != expected or len(set(shas)) != expected or head not in shas:
        raise ValueError('Incomplete or duplicate individual PR commit metadata')
    return [{'sha': item['sha'], 'subject': item['commit']['message'].splitlines()[0],
             'message': item['commit']['message']} for item in raw_commits]


def release_pr(number, commit):
    pr = gh('api', f'repos/{REPO}/pulls/{number}', json_result=True, timeout=25)
    if (not isinstance(pr, dict) or pr.get('number') != number
            or not merged_to_main(pr, commit)):
        raise ValueError('Expected one closed, merged PR for this main push')
    if (not all(is_sha((pr.get(side) or {}).get('sha')) for side in ('base', 'head'))
            or any(type(pr.get(field)) is not int or pr[field] <= 0
                   for field in ('commits', 'changed_files'))):
        raise ValueError('Incomplete merged PR metadata')
    return pr


def admit():
    event = json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text())
    commit = os.environ['GITHUB_SHA']
    before = push_before(os.environ, event, commit)
    identity(commit)
    subprocess.run(['git', 'merge-base', '--is-ancestor', before, commit], check=True)
    for delay in (0, 3, 6):
        if delay:
            time.sleep(delay)
        try:
            pages = gh('api', '--paginate', '--slurp',
                       f'repos/{REPO}/commits/{commit}/pulls?per_page=100',
                       json_result=True, timeout=25)
            if not isinstance(pages, list) or not all(isinstance(page, list) for page in pages):
                raise ValueError('Malformed commit-to-PR inventory')
            candidates = [pr['number'] for page in pages for pr in page
                          if pr.get('merge_commit_sha') == commit]
            if len(candidates) != 1 or type(candidates[0]) is not int or candidates[0] <= 0:
                raise ValueError('Expected one associated PR for the pushed commit')
            release_pr(candidates[0], commit)
        except (KeyError, TypeError, AttributeError, ValueError, subprocess.SubprocessError) as error:
            failure = error
            continue
        emit({'pr-number': candidates[0]})
        return
    raise ValueError('Merged PR evidence unavailable or ambiguous for the main push') from failure


def release_inputs(commit):
    event = json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text())
    before = push_before(os.environ, event, commit)
    pr = release_pr(admitted_pr_number(os.environ), commit)
    pages = gh('api', '--paginate', '--slurp',
               f"repos/{REPO}/pulls/{pr['number']}/files", json_result=True)
    paths = changed_file_paths(pages, pr['changed_files'])
    return event, before, pr, pages, paths


def release_records(existing, commit):
    """Find the exact owned release and the highest published stable baseline."""
    matching, published = [], []
    for record in existing:
        tag = record['tag_name']
        if not re.fullmatch(VERSION_PATTERN, tag):
            continue
        target = record['target_commitish'] if record['draft'] else git('rev-parse', tag+'^{commit}')
        if target == commit:
            matching.append(record)
        if not record['draft'] and not record.get('prerelease'):
            published.append((record, target))
    if len(matching) > 1:
        raise ValueError('Ambiguous release versions for the merged commit')
    previous = max(published, key=lambda pair: version_parts(pair[0]['tag_name']), default=(None, None))
    return matching[0] if matching else None, previous


def publication_plan(paths, commit, previous_commit, consumers):
    trigger = release_plan.classify(paths, consumers)
    cumulative, commits, accumulated = None, [], None
    if previous_commit or trigger['publication'] == 'publish':
        if previous_commit:
            try:
                subprocess.run(['git', 'merge-base', '--is-ancestor', previous_commit, commit], check=True)
            except subprocess.CalledProcessError as error:
                if error.returncode != 1:
                    raise
                raise ValueError('Release target is older than or diverges from the highest published version') from None
        cumulative, commits = cumulative_history(previous_commit+'..'+commit if previous_commit else commit)
        effective_paths = sorted(set(paths) | set(cumulative))
        accumulated = {'baseline': previous_commit, **release_plan.classify(effective_paths, consumers)}
        if accumulated['publication'] == 'publish':
            paths = effective_paths
    decision = release_plan.plan(paths, commit, consumers=consumers,
                                 run=os.environ.get('GITHUB_RUN_ID', ''),
                                 attempt=os.environ.get('GITHUB_RUN_ATTEMPT', ''))
    decision['trigger_impact'] = trigger
    if accumulated:
        decision['cumulative'] = accumulated
        if accumulated['publication'] == 'hold' and decision['publication'] != 'hold':
            decision.update(publication='hold', reason='cumulative-unknown-role', candidate_only=True, deferred=True)
            decision['gates']['publication'] = 'skipped-not-required'
    return decision, commits


def resolve():
    commit = os.environ['GITHUB_SHA']
    event, before, pr, pages, paths = release_inputs(commit)
    identity(commit)
    existing = releases()
    selected, (previous, previous_commit) = release_records(existing, commit)
    consumers = release_plan.declared_consumers(Path('.'))
    published_repeat = selected is not None and not selected['draft']
    if published_repeat:
        decision = release_plan.plan(paths, commit, consumers=consumers,
                                     run=os.environ.get('GITHUB_RUN_ID', ''),
                                     attempt=os.environ.get('GITHUB_RUN_ATTEMPT', ''))
        decision.update(publication='publish', reason='already-published-source',
                        candidate_only=False, deferred=False, execution_deferred_gates=[])
    else:
        decision, commits = publication_plan(paths, commit, previous_commit, consumers)
    decision['dependency_changes'] = dependency_evidence(paths, commit, before)
    decision['gates']['focused'] = 'passed'
    decision['seed_trigger'] = {
        'schema_version': 1, 'repository': event['repository'], 'pr_number': pr['number'],
        'source_commit': commit, 'before_commit': before,
        'base_commit': pr['base']['sha'], 'head_commit': pr['head']['sha'],
        'changed_files': pr['changed_files'], 'commits': pr['commits'],
        'pages': [[{k: item[k] for k in ('filename', 'status', 'previous_filename') if k in item}
                   for item in page] for page in pages],
    }
    save_plan(decision)
    stream_version = json.loads(Path('source-lock.json').read_text())['stream']['version']
    if decision['publication'] != 'publish':
        complete_resolution(decision, 'v'+stream_version+'.0')
        return
    if selected:
        version = selected['tag_name']
        require_stream_version(version, stream_version)
        if published_repeat:
            verify_published(version, commit)
            decision['gates'].update(candidate='skipped-not-required', aggregate='skipped-not-required', publication='passed')
            decision['published_evidence'] = 'verified-own-source-version-only'
            complete_resolution(decision, version, noop=True)
            return
        require_not_superseded(version, existing)
        integration_preflight(version)
    else:
        original = individual_commits(pr, before)
        present = {c['sha'] for c in commits}
        commits.extend(dict(c, message=c['message']+'\n\nCurrent PR original message')
                       for c in original if c['sha'] not in present)
        # Failed candidates keep their reserved versions. A later merged commit
        # must advance past those drafts without changing their ownership.
        reserved = [r['tag_name'] for r in existing if r['draft'] and
                    re.fullmatch(VERSION_PATTERN,r['tag_name'])]
        latest = max(([previous['tag_name']] if previous else []) + reserved, key=version_parts, default=None)
        version = next_version(latest,stream_version)
        tag_exists=subprocess.run(['git','show-ref','--verify','--quiet','refs/tags/'+version]).returncode==0
        if tag_exists and git('rev-parse',version+'^{commit}')!=commit:
            raise ValueError('Computed version already points to a different source commit')
        integration_preflight(version)
        with tempfile.NamedTemporaryFile(mode='w',suffix='.md') as notes:
            notes.write('Shirube OS '+version+'\n\nUpstream Stream: `'+stream_version+'`\n\nSource commit: `'+commit+'`\n\n'+release_notes(commits)); notes.flush()
            # Reserve this version/commit durably before compilation. A rerun
            # finds this draft and cannot allocate a different version.
            gh('release','create',version,'--repo',REPO,'--draft','--target',commit,
               '--title','Shirube OS '+version,'--notes-file',notes.name)
    complete_resolution(decision, version)



def dependency_evidence(paths, commit, before):
    """Immutable Git object identities at the old and new push tips."""
    def tree(ref):
        raw = subprocess.check_output(['git', 'ls-tree', '-rz', ref])
        return {row.split(b'\t', 1)[1].decode(): row.split(b'\t', 1)[0].decode()
                for row in raw.split(b'\0') if row}
    old, after = tree(before), tree(commit)
    return {p: {'before': old.get(p, 'absent'), 'after': after.get(p, 'absent')}
            for p in sorted(set(paths))}


def cumulative_history(revision):
    """All intervening commits, including non-published merges; no title inference."""
    commits, paths = [], set()
    for sha in git('rev-list', '--reverse', '--topo-order', revision).splitlines():
        parents = git('rev-list', '--parents', '-n', '1', sha).split()[1:]
        comparison = (['-c', sha] if len(parents) > 1 else
                      [parents[0], sha] if parents else ['--root', sha])
        # Non-merge commits are already included by rev-list. Combined merge
        # diffs retain merge-only resolutions without reimporting either side's
        # already-published history (including main merges into a feature).
        raw = subprocess.check_output(['git', 'diff-tree', '--no-commit-id',
                                       '--name-only', '--no-renames', '-r', '-z', *comparison])
        changed = sorted({p.decode() for p in raw.split(b'\0') if p})
        if changed:
            changed_file_paths([[{'filename': p, 'status': 'changed'} for p in changed]], len(changed))
        paths.update(changed)
        message = git('show', '-s', '--format=%B', sha)
        impact = release_plan.classify(changed, release_plan.declared_consumers(Path('.')))
        commits.append({'sha': sha, 'subject': message.splitlines()[0],
                        'message': message+'\n\nChange roles: '+','.join(sorted(impact['roles']))+
                        '; publication='+impact['publication']+'; validation='+impact['validation']})
    if not commits:
        raise ValueError('Empty cumulative release history')
    return sorted(paths), commits


def complete_resolution(decision, version, noop=False):
    decision.update(version=version, noop=noop)
    save_plan(decision)
    print(json.dumps({k: decision[k] for k in ('publication', 'validation', 'reason', 'source_commit')}, sort_keys=True))
    emit({'eligible': str(decision['publication'] == 'publish').lower(), 'noop': str(noop).lower(),
          'publication': decision['publication'], 'validation': decision['validation'], 'automatic-execution': decision['automatic_execution'],
          'commit': decision['source_commit'], 'version': version})


def save_plan(decision):
    directory = os.environ.get('SHIRUBE_PLAN_DIRECTORY')
    if directory:
        root = Path(directory); root.mkdir(parents=True, exist_ok=True)
        (root/'plan.json').write_text(json.dumps(decision, sort_keys=True, indent=2)+'\n')


def require_product_event():
    """Recompute write authority from the original push even on a failed-job rerun."""
    if os.environ.get('SHIRUBE_PUBLICATION_DECISION') != 'publish':
        raise ValueError('A resolved product publication decision is required')
    commit = os.environ['SHIRUBE_SOURCE_COMMIT']
    version = os.environ['SHIRUBE_VERSION']
    _, _, _, _, paths = release_inputs(commit)
    existing = releases()
    selected, (_, previous_commit) = release_records(existing, commit)
    if not selected or selected['tag_name'] != version:
        raise ValueError('This version is not reserved for the exact release source')
    if not selected['draft']:
        return True
    decision, _ = publication_plan(paths, commit, previous_commit, release_plan.declared_consumers(Path('.')))
    if decision['publication'] != 'publish':
        raise ValueError('Validation-only or held candidates cannot enter release mutation paths')
    require_not_superseded(version, existing)
    return False


def aggregate(root, commit, version):
    """Identical shared provenance/checksum/both-architecture contract for all candidates."""
    candidates=[json.loads((root/f'candidate-{a}.json').read_text()) for a in ['amd64','arm64']]
    manifest=dict(candidates[0]); manifest['architectures']={}; manifest['assets']=[]
    for candidate in candidates:
        for key in ['schema_version','manifest_kind','provider','project','version','source_commit','source_clean','upstream']:
            if candidate[key]!=manifest[key]:
                raise ValueError('Candidates disagree on shared source/version/provenance')
        for arch, record in candidate['architectures'].items():
            if arch in manifest['architectures']:
                raise ValueError('Duplicate architecture candidate')
            manifest['architectures'][arch]=record
        manifest['assets'].extend(candidate['assets'])
    for arch in ['amd64','arm64']:
        (root/f'candidate-{arch}.json').unlink()
    (root/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    names=sorted([x['name'] for x in manifest['assets']]+['manifest.json'])
    (root/'SHA256SUMS').write_text(''.join(f'{sha256(root/name)}  {name}\n' for name in names))
    validate(root,commit,version)


def validate_candidates():
    commit, version = os.environ['SHIRUBE_SOURCE_COMMIT'], os.environ['SHIRUBE_VERSION']
    identity(commit)
    source = Path(os.environ['SHIRUBE_CANDIDATES_DIRECTORY'])
    with tempfile.TemporaryDirectory(dir=source.parent) as temporary:
        root = Path(temporary)
        for arch in ('amd64', 'arm64'):
            candidate = source/('shirube-candidate-'+arch)
            record = validate(candidate, commit, version, architectures={arch})
            (root/('candidate-'+arch+'.json')).write_text(json.dumps(record))
            for item in record['assets']:
                destination = root/item['name']
                if destination.exists(): raise ValueError('Candidate asset names overlap')
                original = candidate/item['name']
                if original.is_symlink() or not original.is_file():
                    raise ValueError('Regular same-run candidate assets required')
                # Same filesystem links avoid a second multi-GB asset set.
                os.link(original, destination)
        aggregate(root, commit, version)


def evidence():
    root = Path(os.environ['SHIRUBE_PLAN_DIRECTORY'])
    decision = json.loads((root/'plan.json').read_text())
    source = os.environ['SHIRUBE_SOURCE_COMMIT']
    identity(source)
    if decision['source_commit'] != source or decision['run_id'] != os.environ['GITHUB_RUN_ID']:
        raise ValueError('Plan source/run does not match this evidence run')
    jobs = json.loads(os.environ['SHIRUBE_JOB_RESULTS'])
    results = {k: v['result'] if isinstance(v, dict) else v for k, v in jobs.items()}
    # resolve already passed its focused checks; required outputs never infer PASS.
    gates = {'focused': results.get('resolve'),
             'candidate': results.get('build') if decision['publication'] == 'publish' else results.get('candidate-validation'),
             'aggregate': results.get('candidate-check'),
             'publication': results.get('resolve') if decision.get('noop') else results.get('publish')}
    final, passed = release_plan.outcomes(decision, gates)
    # The immutable plan artifact retains the full inventory. Do not duplicate
    # all pages in both final evidence and its human-facing step summary.
    if 'seed_trigger' in final:
        final['seed_trigger'] = {k: v for k, v in final['seed_trigger'].items() if k != 'pages'}
    seed_results = {name: results.get(name) for name in ('seed-plan', 'kernel-seed')}
    final['kernel_seed_jobs'] = seed_results
    seed_plan = jobs.get('seed-plan', {})
    maintenance_status = seed_plan.get('outputs', {}).get('status', 'not-requested') if isinstance(seed_plan, dict) else 'not-requested'
    final['kernel_seed_status'] = maintenance_status
    if passed and final['status'] != 'validated-publication-held' and maintenance_status.startswith('pending-'):
        final['status'] = 'pending-required-validation' if final['pending_required_gates'] else 'pending-kernel-seed'

    # A failed attempted maintenance chain is a failed workflow, independently
    # of intentionally deferred full validation. Covered/unknown are not gates.
    if any(value in {'failure', 'cancelled'} for value in seed_results.values()):
        final['status'] = 'failed'
        passed = False
    final['plan_run_attempt'] = decision['run_attempt']
    final['evidence_run_attempt'] = os.environ['GITHUB_RUN_ATTEMPT']
    (root/'result.json').write_text(json.dumps(final, sort_keys=True, indent=2)+'\n')
    with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as output:
        output.write('```json\n'+json.dumps(final, sort_keys=True, indent=2)+'\n```\n')
    if final.get('pending_required_gates'):
        message = 'PENDING: required-but-deferred candidate/aggregate validation; seed success is not full validation.'
        print('::warning::' + message)
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as output:
            output.write('\n**' + message + '**\n')
    if not passed: raise ValueError('Required validation/publication failed or was not run')


def stage():
    arch,version,commit = (os.environ[x] for x in ['SHIRUBE_ARCHITECTURE','SHIRUBE_VERSION','SHIRUBE_SOURCE_COMMIT'])
    identity(commit)
    if require_product_event() is True:
        verify_published(version, commit)
        return
    root = Path(os.environ['SHIRUBE_CANDIDATE_DIRECTORY'])
    manifest = validate(root, commit, version, architectures={arch})
    live = require_draft(version, commit)
    prefix = f'shirube-os-{version}-{arch}'
    if any(not item['name'].startswith(prefix) for item in manifest['assets']):
        raise ValueError('Candidate assets must have architecture-specific owned names')
    retained = sum(not (item['name'].startswith(prefix) or
                        item['name'] == f'candidate-{arch}.json') for item in live['assets'])
    if retained+len(manifest['assets'])+1 > RELEASE_ASSET_LIMIT:
        raise ValueError('Staged candidates exceed the GitHub release asset count limit')
    # Remove only this architecture's previous unpublished candidate. Never
    # reuse part of a signing generation, touch the other architecture or clobber
    # any published material. Workflow-wide concurrency serializes releases.
    for asset in live['assets']:
        if asset['name'].startswith(prefix) or asset['name'] == f'candidate-{arch}.json':
            require_draft(version,commit)
            gh('api','--method','DELETE',f'repos/{REPO}/releases/assets/{asset["id"]}')
    files = [root/item['name'] for item in manifest['assets']]
    candidate = root/f'candidate-{arch}.json'
    candidate.write_text(json.dumps(manifest,indent=2)+'\n')
    require_draft(version,commit)
    gh('release','upload',version,'--repo',REPO,*[str(p) for p in files],str(candidate))


def publish():
    version,commit = (os.environ[x] for x in ['SHIRUBE_VERSION','SHIRUBE_SOURCE_COMMIT'])
    identity(commit)
    require_product_event()
    live = get_release(version, include_drafts=True)
    if not live['draft']:
        verify_published(version,commit); return
    require_draft(version,commit)
    require_not_superseded(version)
    public=Path(os.environ['SHIRUBE_PUBLIC_DIRECTORY'])
    if public.exists() or public.is_symlink():
        raise FileExistsError('Fresh public destination required')
    with tempfile.TemporaryDirectory() as temporary:
        root=Path(temporary)/'candidates'; download(version,root)
        aggregate(root, commit, version)
        for asset in live['assets']:
            if asset['name'] in {'candidate-amd64.json','candidate-arm64.json','manifest.json','SHA256SUMS'}:
                require_draft(version,commit)
                gh('api','--method','DELETE',f'repos/{REPO}/releases/assets/{asset["id"]}')
        require_draft(version,commit)
        gh('release','upload',version,'--repo',REPO,str(root/'manifest.json'),str(root/'SHA256SUMS'))
        import shutil
        # Only this internally generated tree is disposable after upload succeeds.
        shutil.rmtree(root)
        # Verify remote staging bytes, not only the local directory, before the
        # one publication transition. Uncertain outcomes are reconciled once.
        remote=Path(temporary)/'remote'; download(version,remote); validate(remote,commit,version)
        # move() would otherwise nest into an existing caller-owned directory.
        if public.exists() or public.is_symlink():
            raise FileExistsError('Fresh public destination required')
        shutil.move(str(remote), str(public))


def promote():
    version,commit=(os.environ[x] for x in ['SHIRUBE_VERSION','SHIRUBE_SOURCE_COMMIT'])
    identity(commit)
    require_product_event()
    live=get_release(version, include_drafts=True)
    if not live['draft']:
        verify_published(version,commit);return
    require_draft(version,commit)
    if (type(live.get('id')) is not int or live['id'] <= 0
            or live.get('tag_name') != version
            or f'Source commit: `{commit}`' not in (live.get('body') or '')):
        raise ValueError('Draft release ID/body/source ownership is required')
    snapshot=release_snapshot(live)
    require_not_superseded(version)
    artifact_id=os.environ.get('SHIRUBE_ACTIONS_ARTIFACT_ID','')
    digest=os.environ.get('SHIRUBE_ACTIONS_ARTIFACT_DIGEST','')
    run_id=os.environ.get('GITHUB_RUN_ID', '')
    attempt=os.environ.get('GITHUB_RUN_ATTEMPT', '')
    if not all(re.fullmatch(r'[1-9][0-9]*', v) for v in (artifact_id, run_id, attempt)) or not re.fullmatch('[0-9a-f]{64}', digest):
        raise ValueError('Successful Actions artifact upload evidence is required')
    artifact=gh('api',f'repos/{REPO}/actions/artifacts/{artifact_id}',json_result=True)
    artifact_evidence(artifact, artifact_id, digest, run_id, attempt, version, commit)
    with tempfile.TemporaryDirectory() as temporary:
        remote=Path(temporary)/'remote';download(version,remote);validate(remote,commit,version)
        unchanged_draft(version,commit,snapshot)
        notes=Path(temporary)/'notes.md'
        notes.write_text((live.get('body') or '')+'\n\nVerified Actions artifact: '+
                         f'https://github.com/{REPO}/actions/runs/{artifact["workflow_run"]["id"]}/artifacts/{artifact_id}'+
                         '\nArtifact SHA256: `'+digest+'`\n')
        artifact_evidence(gh('api', f'repos/{REPO}/actions/artifacts/{artifact_id}', json_result=True),
                          artifact_id, digest, run_id, attempt, version, commit)
        require_not_superseded(version)
        unchanged_draft(version,commit,snapshot)
        try:
            gh('release','edit',version,'--repo',REPO,'--notes-file',str(notes),'--draft=false')
        except subprocess.CalledProcessError:
            current=get_release(version)
            if current['draft']:raise
            verify_published(version,commit)


def main():
    parser=argparse.ArgumentParser(); parser.add_argument('command',choices=['admit','resolve','stage','publish','promote','validate_candidates','evidence'])
    args=parser.parse_args(); globals()[args.command]()


if __name__=='__main__':main()
