"""Offline contracts for publication of the existing v2026.03.16 draft."""
import copy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import yaml

from producer import release_plan
from producer import recover_release as recovery


def sha(data):
    return hashlib.sha256(data).hexdigest()


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)/'recovery'
        self.state = {'run': '22', 'attempt': '3', 'head': 'e'*40}
        self.body = f'Source commit: {recovery.SOURCE}'
        payload = b'installed guest fixture'
        manifest = json.dumps({'assets': [{'name': 'image.qcow2', 'size': len(payload),
                                          'sha256': sha(payload)}]}).encode()
        sums = f'{sha(payload)}  image.qcow2\n{sha(manifest)}  manifest.json\n'.encode()
        files = {'manifest.json': manifest, 'SHA256SUMS': sums, 'image.qcow2': payload}
        self.files = files
        self.assets = [dict(id=index, name=name, size=len(data), digest='sha256:'+sha(data),
                            state='uploaded', browser_download_url=f'https://example.test/draft/{name}')
                       for index, (name, data) in enumerate(files.items(), 1)]
        self.draft = dict(id=recovery.RELEASE_ID, tag_name=recovery.VERSION, target_commitish=recovery.SOURCE,
                          name=f'Shirube OS {recovery.VERSION}', draft=True, prerelease=False,
                          body=self.body, assets=self.assets)
        pins = {a['name']: (a['id'], a['size'], a['digest'].removeprefix('sha256:'))
                for a in self.assets if a['name'] != 'image.qcow2'}
        for name, value in (
            ('METADATA', pins), ('PAYLOAD_COUNT', 1), ('DRAFT_BODY', sha(self.body.encode())),
            ('HEADROOM', 0),
        ):
            mock = patch.object(recovery, name, value)
            mock.start()
            self.addCleanup(mock.stop)

    def download(self, version, destination):
        self.assertEqual(version, recovery.VERSION)
        destination.mkdir()
        for name, data in self.files.items():
            (destination/name).write_bytes(data)

    def artifact(self):
        return {'id': 42, 'expired': False, 'digest': 'sha256:'+'f'*64,
                'expires_at': (datetime.now(timezone.utc)+timedelta(days=1)).isoformat(),
                'name': f'shirube-os-{recovery.VERSION}-{recovery.SOURCE}-3',
                'workflow_run': {'id': 22, 'repository_id': recovery.REPO_ID,
                                 'head_sha': self.state['head']}}

    def write_proof(self, state=None):
        self.root.mkdir(exist_ok=True)
        (self.root/'proof.json').write_text(json.dumps({
            'snapshot': recovery.snapshot(self.draft), 'run': state or self.state}))

    def test_verification_reuses_one_download_and_public_repeats_are_read_only(self):
        for draft in (True, False):
            with self.subTest(draft=draft):
                live = dict(self.draft, draft=draft)
                with patch.object(recovery, 'context', return_value=self.state), \
                     patch.object(recovery, 'original_evidence'), patch.object(recovery, 'live_release', return_value=live), \
                     patch.object(recovery, 'owned_draft') as check_draft, patch.object(recovery, 'verify_tag') as tag, \
                     patch.object(recovery, 'recovery_root', return_value=self.root), \
                     patch.object(recovery.actions, 'download', side_effect=self.download) as download, \
                     patch.object(recovery, 'product_validation') as validate, patch.object(recovery.actions, 'emit') as output:
                    recovery.verify()
                download.assert_called_once_with(recovery.VERSION, self.root/'public')
                validate.assert_called_once_with(self.root/'public')
                output.assert_called_once_with({'publish': str(draft).lower()})
                self.assertEqual(check_draft.call_count, int(draft))
                self.assertEqual(tag.call_count, 0 if draft else 2)
                self.assertEqual((self.root/'proof.json').exists(), draft)
                shutil.rmtree(self.root)

    def test_context_rejects_other_refs_and_binds_live_controller(self):
        controller = self.root.parent/'controller'
        event = self.root.parent/'event.json'
        repo = {'id': recovery.REPO_ID, 'full_name': recovery.REPO}
        event.write_text(json.dumps({'ref': 'refs/heads/main', 'inputs': {}, 'repository': repo}))
        env = {'GITHUB_REPOSITORY': recovery.REPO, 'GITHUB_REPOSITORY_ID': str(recovery.REPO_ID),
               'GITHUB_EVENT_NAME': 'workflow_dispatch', 'GITHUB_REF': 'refs/heads/main',
               'GITHUB_REF_PROTECTED': 'true', 'GITHUB_SHA': self.state['head'],
               'GITHUB_WORKFLOW_SHA': self.state['head'], 'GITHUB_RUN_ID': self.state['run'],
               'GITHUB_RUN_ATTEMPT': self.state['attempt'], 'GITHUB_EVENT_PATH': str(event),
               'GITHUB_WORKFLOW_REF': f'{recovery.REPO}/{recovery.WORKFLOW}@refs/heads/main',
               'GITHUB_WORKSPACE': str(self.root.parent)}
        run = dict(repository=repo, head_repository=repo, head_sha=self.state['head'],
                   head_branch='main', event='workflow_dispatch', path=recovery.WORKFLOW,
                   id=22, run_attempt=3, status='in_progress')
        with patch.dict(os.environ, env, clear=True), patch.object(Path, 'cwd', return_value=controller), \
             patch.object(recovery, '__file__', str(controller/'producer/recover_release.py')), \
             patch.object(recovery.actions, 'identity') as clean, patch.object(recovery.subprocess, 'run') as ancestry, \
             patch.object(recovery, 'api', return_value=run) as api:
            self.assertEqual(recovery.context(), self.state)
            clean.assert_called_once_with(self.state['head'])
            ancestry.assert_called_once_with(
                ['git', 'merge-base', '--is-ancestor', recovery.SOURCE, self.state['head']], check=True)
            api.assert_called_once_with('actions/runs/22/attempts/3')
            for key, value in (('GITHUB_REF_PROTECTED', 'false'), ('GITHUB_REF', 'refs/heads/feature'),
                               ('GITHUB_EVENT_NAME', 'pull_request'), ('GITHUB_WORKFLOW_SHA', recovery.SOURCE)):
                with patch.dict(os.environ, {key: value}), self.assertRaisesRegex(ValueError, 'Protected main'):
                    recovery.context()
            with patch.object(recovery, 'api', return_value=dict(run, run_attempt=2)), self.assertRaises(ValueError):
                recovery.context()

    def test_product_validator_has_no_github_credentials_and_checks_the_exact_source(self):
        with patch.dict(os.environ, {'GITHUB_WORKSPACE': str(self.root.parent), 'GH_TOKEN': 'fixture-only'}), \
             patch.object(recovery.subprocess, 'run') as run:
            recovery.product_validation(self.root)
        self.assertEqual(run.call_args.args[0][-3:], [str(self.root), recovery.SOURCE, recovery.VERSION])
        self.assertEqual(run.call_args.kwargs['cwd'], self.root.parent/'original-source')
        self.assertNotIn('GH_TOKEN', run.call_args.kwargs['env'])
        self.assertIn('-I', run.call_args.args[0])

    def test_inventory_rejects_missing_duplicate_invalid_and_changed_metadata(self):
        cases = (self.assets[:-1], self.assets+[self.assets[-1]], [
            dict(a, id=1) for a in self.assets], [
            dict(a, state='starter') for a in self.assets], [
            dict(a, digest='sha256:'+'0'*64) for a in self.assets])
        for assets in cases:
            with self.subTest(assets=assets), self.assertRaises(ValueError):
                recovery.inventory(dict(self.draft, assets=assets))
        assets = recovery.inventory(self.draft)
        self.download(recovery.VERSION, self.root)
        recovery.verify_files(self.root, assets)
        with self.assertRaisesRegex(ValueError, 'Remote asset'):
            recovery.verify_files(self.root, dict(assets, **{'image.qcow2': dict(assets['image.qcow2'], size=50)}))
        (self.root/'manifest.json').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'metadata bytes'):
            recovery.verify_files(self.root, assets)

    def test_original_successful_validation_is_bound_to_the_cancelled_job(self):
        repo = dict(id=recovery.REPO_ID, full_name=recovery.REPO)
        run = dict(id=recovery.ORIGINAL_RUN, run_attempt=2, workflow_id=414368882, event='push',
                   path='.github/workflows/release.yml', head_branch='main', head_sha=recovery.SOURCE,
                   status='completed', conclusion='cancelled', repository=repo, head_repository=repo)
        job = dict(id=recovery.ORIGINAL_JOB, name='publish', head_sha=recovery.SOURCE,
                   run_id=recovery.ORIGINAL_RUN, status='completed', conclusion='cancelled', steps=[
                       dict(number=3, name='Verify both candidates, sources, checksums and every required gate', conclusion='success'),
                       dict(number=4, name='Run actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9', conclusion='cancelled'),
                       dict(number=5, name='Publish only after successful verified Actions artifact upload', conclusion='skipped')])
        with patch.object(recovery, 'api', return_value=run), patch.object(recovery, 'pages', return_value=[{'jobs': [job]}]):
            recovery.original_evidence()
            job['steps'][0]['conclusion'] = 'failure'
            with self.assertRaisesRegex(ValueError, 'verification'):
                recovery.original_evidence()

    def test_tag_is_optional_until_publication_and_must_point_to_fixed_source(self):
        ref = 'refs/tags/'+recovery.VERSION
        with patch.object(recovery, 'pages', return_value=[[]]):
            recovery.verify_tag(required=False)
            with self.assertRaisesRegex(ValueError, 'Missing'):
                recovery.verify_tag(required=True)
        annotated = {'ref': ref, 'object': {'type': 'tag', 'sha': 'a'*40}}
        with patch.object(recovery, 'pages', return_value=[[annotated]]):
            with patch.object(recovery, 'api', side_effect=[
                    {'object': {'type': 'tag', 'sha': 'b'*40}},
                    {'object': {'type': 'commit', 'sha': recovery.SOURCE}}]):
                recovery.verify_tag(required=True)
        wrong = {'ref': ref, 'object': {'type': 'commit', 'sha': 'c'*40}}
        with patch.object(recovery, 'pages', return_value=[[wrong]]):
            with self.assertRaisesRegex(ValueError, 'another source'):
                recovery.verify_tag(required=False)

    def run_promotion(self, *, outcome='success', artifact=None, live=None, state=None, outputs=None):
        self.write_proof(state)
        current = [copy.deepcopy(live or self.draft)]
        mutations = []
        def mutate(*args, **kwargs):
            mutations.append(args)
            self.assertEqual(args[:4], ('api', '--method', 'PATCH', f'repos/{recovery.REPO}/{recovery.RELEASE}'))
            data = json.loads(Path(args[-1]).read_text())
            self.assertIn(self.body, data['body'])
            self.assertIn(self.state['head'], data['body'])
            self.assertIn('artifacts/42', data['body'])
            self.assertIn('f'*64, data['body'])
            if outcome == 'rejected-write':
                raise subprocess.CalledProcessError(1, ['gh'])
            current[0].update(data)
            for a in current[0]['assets']:
                a['browser_download_url'] = a['browser_download_url'].replace('draft', recovery.VERSION)
            if outcome == 'mismatch':
                current[0]['body'] += 'unexpected'
            if outcome in {'uncertain', 'mismatch'}:
                raise subprocess.TimeoutExpired(['gh'], 30)
        env = {'SHIRUBE_ACTIONS_ARTIFACT_ID': '42', 'SHIRUBE_ACTIONS_ARTIFACT_DIGEST': 'f'*64}
        env.update(outputs or {})
        with patch.dict(os.environ, env), patch.object(recovery, 'context', return_value=self.state), \
             patch.object(recovery, 'recovery_root', return_value=self.root), patch.object(recovery, 'time'), \
             patch.object(recovery, 'live_release', side_effect=lambda: current[0]), \
             patch.object(recovery, 'verify_tag') as tag, \
             patch.object(recovery.actions, 'releases', side_effect=lambda: [current[0]]), \
             patch.object(recovery, 'api', return_value=artifact or self.artifact()), \
             patch.object(recovery.actions, 'gh', side_effect=mutate):
            if outcome in {'success', 'uncertain'}:
                recovery.promote()
                tag.assert_called_with(required=True)
            elif outcome == 'rejected-write':
                with self.assertRaisesRegex(ValueError, 'still a draft'):
                    recovery.promote()
            else:
                with self.assertRaises(ValueError):
                    recovery.promote()
        return len(mutations)

    def test_publish_once_and_reconcile_an_uncertain_response(self):
        for outcome in ('success', 'uncertain', 'mismatch', 'rejected-write'):
            with self.subTest(outcome=outcome):
                self.assertEqual(self.run_promotion(outcome=outcome), 1)
                (self.root/'publish.json').unlink()

    def test_rejects_stale_run_artifact_or_changed_draft_before_writing(self):
        original = self.artifact()
        for changes in ({'expired': True}, {'digest': 'sha256:'+'e'*64},
                        {'workflow_run': dict(original['workflow_run'], head_sha=recovery.SOURCE)},
                        {'name': original['name'][:-1]+'2'}):
            with self.subTest(changes=changes):
                self.assertEqual(self.run_promotion(outcome='reject', artifact=dict(original, **changes)), 0)
        self.assertEqual(self.run_promotion(outcome='reject', live=dict(self.draft, draft=False)), 0)
        self.assertEqual(self.run_promotion(outcome='reject', live=dict(self.draft, body='other')), 0)
        self.assertEqual(self.run_promotion(outcome='reject', state=dict(self.state, attempt='2')), 0)
        changed = copy.deepcopy(self.draft)
        changed['assets'][-1]['id'] = 999
        self.assertEqual(self.run_promotion(outcome='reject', live=changed), 0)
        for field in ('SHIRUBE_ACTIONS_ARTIFACT_ID', 'SHIRUBE_ACTIONS_ARTIFACT_DIGEST'):
            self.assertEqual(self.run_promotion(outcome='reject', outputs={field: ''}), 0)

    def test_recovery_paths_and_workflow_keep_publication_scope_fixed(self):
        workflow = yaml.load(Path(recovery.WORKFLOW).read_text(), Loader=yaml.BaseLoader)
        self.assertEqual(set(workflow['on']), {'workflow_dispatch'})
        self.assertEqual(workflow['concurrency']['group'], 'shirube-os-release')
        job = workflow['jobs']['recover']
        self.assertIn('github.ref_protected', job['if'])
        self.assertEqual(job['steps'][1]['with']['ref'], recovery.SOURCE)
        self.assertEqual(job['steps'][3]['if'], "steps.verify.outputs.publish == 'true'")
        self.assertEqual(job['steps'][4]['if'], job['steps'][3]['if'])
        paths = [recovery.WORKFLOW, 'producer/recover_release.py', 'producer/actions.py',
                 'tests/test_recover_release.py', 'docs/RELEASE.md']
        for inventory in (paths, paths[:2]+['tests/test_recover_release.py']):
            impact = release_plan.classify(inventory)
            self.assertEqual(impact['publication'], 'none')
            self.assertEqual(impact['validation'], 'focused')
            self.assertLessEqual(set(impact['roles']), {'control', 'test', 'docs'})
