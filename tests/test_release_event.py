"""Protected push admission and cumulative release authorization regressions."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from producer import actions, release_event, release_plan
from tests.release_push_fixture import merged_pr, push


class MainPushTests(unittest.TestCase):
    def test_push_context_binds_protection_ref_repo_and_workflow_source(self):
        env, event = push()
        self.assertEqual(release_event.push_before(env, event, env['GITHUB_SHA']), event['before'])
        for key, value in (
            ('GITHUB_EVENT_NAME', 'pull_request_target'), ('GITHUB_REPOSITORY', 'fork/shirube-os'),
            ('GITHUB_REF', 'refs/heads/feature'), ('GITHUB_REF_PROTECTED', 'false'),
            ('GITHUB_SHA', 'c'*40), ('GITHUB_WORKFLOW_SHA', 'c'*40),
            ('GITHUB_WORKFLOW_REF', release_event.WORKFLOW_REF.replace('release.yml', 'test.yml')),
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                release_event.push_before(dict(env, **{key: value}), event, event['after'])
        for key, value in (
            ('ref', 'refs/heads/other'), ('repository', dict(event['repository'], id=1)),
            ('before', '0'*40), ('before', event['after']), ('after', '0'*40),
            ('forced', True), ('created', True), ('deleted', True),
        ):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                release_event.push_before(env, dict(event, **{key: value}), event['after'])

    def test_admission_retries_empty_and_transient_metadata_then_reads_later_page(self):
        env, event = push()
        pr = merged_pr()
        listing = f"repos/{actions.REPO}/commits/{event['after']}/pulls?per_page=100"
        responses = [
            [[]], subprocess.TimeoutExpired(['gh'], 25),
            [[{'number': 4, 'merge_commit_sha': 'e'*40}], [pr]], pr,
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'event'
            path.write_text(json.dumps(event))
            with patch.dict(os.environ, dict(env, GITHUB_EVENT_PATH=str(path))), \
                    patch.object(actions, 'identity') as checkout, patch.object(actions, 'emit') as emit, \
                    patch.object(actions.subprocess, 'run') as ancestry, patch.object(actions.time, 'sleep') as wait, \
                    patch.object(actions, 'gh', side_effect=responses) as api:
                actions.admit()
        self.assertEqual([call.args[-1] for call in api.call_args_list],
                         [listing] * 3 + [f'repos/{actions.REPO}/pulls/58'])
        self.assertEqual([call.args for call in wait.call_args_list], [(3,), (6,)])
        checkout.assert_called_once_with(event['after'])
        ancestry.assert_called_once_with(['git', 'merge-base', '--is-ancestor', event['before'], event['after']], check=True)
        emit.assert_called_once_with({'pr-number': 58})

    def test_admission_fails_closed_for_absent_ambiguous_or_mismatched_merge(self):
        env, event = push()
        candidate = merged_pr()
        for reply, detail in (
            ([[]], candidate),
            ([[candidate], [dict(candidate, number=59)]], candidate),
            ([[candidate]], dict(candidate, merged=False)),
            ([[candidate]], dict(candidate, state='open')),
            ([[candidate]], dict(candidate, merge_commit_sha='e'*40)),
            ([[candidate]], dict(candidate, base=dict(candidate['base'], ref='other'))),
            ([[candidate]], dict(candidate, base=dict(candidate['base'], repo={'id': 1}))),
            ([[candidate]], dict(candidate, base=dict(candidate['base'], sha=None))),
            ([[candidate]], dict(candidate, head=None)),
            ([[candidate]], dict(candidate, commits=True)),
            ([[candidate]], dict(candidate, changed_files=0)),
        ):
            with self.subTest(detail=detail), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp)/'event'
                path.write_text(json.dumps(event))
                def api(*args, **kwargs):
                    return reply if '/commits/' in args[-1] else detail
                with patch.dict(os.environ, dict(env, GITHUB_EVENT_PATH=str(path))), \
                        patch.object(actions, 'identity'), patch.object(actions, 'emit') as emit, \
                        patch.object(actions.subprocess, 'run'), patch.object(actions.time, 'sleep'), \
                        patch.object(actions, 'gh', side_effect=api):
                    with self.assertRaisesRegex(ValueError, 'unavailable or ambiguous'):
                        actions.admit()
                    emit.assert_not_called()


class CumulativeReleaseTests(unittest.TestCase):
    def test_workflow_only_repair_recovers_previous_product_and_failed_job_authorization(self):
        env, event = push()
        commit, before = event['after'], event['before']
        published = {'tag_name': 'v2026.03.15', 'draft': False, 'prerelease': False}
        draft = {'tag_name': 'v2026.03.16', 'draft': True, 'target_commitish': commit}
        newest = {'tag_name': 'v2026.03.17', 'draft': False, 'prerelease': False}
        pr = merged_pr(base=dict(ref='main', repo=event['repository'], sha=commit))
        paths = [[{'filename': '.github/workflows/release.yml', 'status': 'modified'}]]
        old_tip, newest_tip = 'd'*40, 'f'*40
        known = {'v2026.03.15^{commit}': old_tip, 'v2026.03.16^{commit}': commit, 'v2026.03.17^{commit}': newest_tip}
        cumulative = (['source-lock.json'], [{'sha': before, 'subject': 'Maintenance', 'message': 'Maintenance'}])
        records = [published]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root/'event'; path.write_text(json.dumps(event))
            def api(*args, **kwargs):
                if args[-1].endswith('/pulls/58'): return pr
                if args[-1].endswith('/pulls/58/files'): return paths
                if '/compare/' in args[-1]:
                    self.assertIn(f'/compare/{before}...', args[-1])
                    return [{'base_commit': {'sha': before}, 'total_commits': 1,
                             'commits': [{'sha': 'c'*40, 'commit': {'message': 'Repair release trigger'}}]}]
                self.assertEqual(args[:3], ('release', 'create', 'v2026.03.16'))
                self.assertEqual(args[args.index('--target')+1], commit)
                self.assertIn('Maintenance', Path(args[args.index('--notes-file')+1]).read_text())
                records.append(draft)
            def git(*args):
                return known[args[-1]]
            def run(args, **kwargs):
                if args[:2] == ['git', 'show-ref']:
                    return subprocess.CompletedProcess(args, 1)
                if args[-2] == newest_tip:
                    raise subprocess.CalledProcessError(1, args)
                return subprocess.CompletedProcess(args, 0)
            with patch.dict(os.environ, dict(env, GITHUB_EVENT_PATH=str(path), GITHUB_RUN_ID='123',
                            GITHUB_RUN_ATTEMPT='1', SHIRUBE_PLAN_DIRECTORY=str(root),
                            SHIRUBE_PUBLICATION_DECISION='publish', SHIRUBE_VERSION=draft['tag_name'],
                            SHIRUBE_SOURCE_COMMIT=commit)), patch.object(actions, 'gh', side_effect=api) as calls, \
                    patch.object(actions, 'git', side_effect=git), patch.object(actions.subprocess, 'run', side_effect=run), \
                    patch.object(actions, 'dependency_evidence', return_value={}), patch.object(actions, 'identity'), \
                    patch.object(actions, 'integration_preflight'), patch.object(actions, 'cumulative_history', return_value=cumulative), \
                    patch.object(actions, 'releases', side_effect=lambda: records[:]), patch.object(actions, 'emit') as outputs:
                actions.resolve()
                plan = json.loads((root/'plan.json').read_text())
                self.assertEqual(plan['trigger_impact']['publication'], 'none')
                self.assertTrue(all(value != 'skipped-not-required' for value in plan['gates'].values()))
                self.assertEqual(outputs.call_args.args[0]['version'], draft['tag_name'])
                with patch.dict(os.environ, {'GITHUB_RUN_ATTEMPT': '2'}):
                    self.assertFalse(actions.require_product_event())
                    actions.resolve()
                    self.assertEqual(outputs.call_args.args[0]['version'], draft['tag_name'])
                records.append(newest)
                with self.assertRaisesRegex(ValueError, 'older than or diverges'):
                    actions.require_product_event()
                with self.assertRaisesRegex(ValueError, 'older than or diverges'):
                    actions.resolve()
                records[1] = dict(draft, draft=False)
                with patch.object(actions, 'verify_published') as verify:
                    actions.resolve()
                    verify.assert_called_once_with(draft['tag_name'], commit)
                    self.assertTrue(actions.require_product_event())
                self.assertEqual(sum(call.args[:2] == ('release', 'create') for call in calls.call_args_list), 1)

    def test_cumulative_hold_preserves_control_and_build_gate_scopes(self):
        for path, expected in (('producer/actions.py', 'validated-publication-held'),
                               ('containers/native/Dockerfile', 'pending-required-validation')):
            with self.subTest(path=path), patch.object(actions.subprocess, 'run'), \
                    patch.object(actions, 'cumulative_history', return_value=(['unknown-root'], [])):
                decision, _ = actions.publication_plan([path], 'a'*40, 'b'*40, set())
                self.assertEqual(decision['publication'], 'hold')
                self.assertEqual(decision['reason'], 'cumulative-unknown-role')
                self.assertEqual(decision['automatic_execution'], 'focused')
                result, ok = release_plan.outcomes(decision, {'focused': 'success'})
                self.assertTrue(ok)
                self.assertEqual(result['status'], expected)
                with tempfile.TemporaryDirectory() as temporary:
                    root = Path(temporary)
                    decision.update(run_id='123', run_attempt='1')
                    (root/'plan.json').write_text(json.dumps(decision))
                    jobs = {'resolve': {'result': 'success'},
                            'seed-plan': {'result': 'success', 'outputs': {'status': 'pending-unknown'}},
                            'kernel-seed': {'result': 'skipped'}}
                    env = dict(SHIRUBE_PLAN_DIRECTORY=temporary, SHIRUBE_SOURCE_COMMIT='a'*40,
                               SHIRUBE_JOB_RESULTS=json.dumps(jobs), GITHUB_RUN_ID='123',
                               GITHUB_RUN_ATTEMPT='2', GITHUB_STEP_SUMMARY=str(root/'summary'))
                    with patch.dict(os.environ, env), patch.object(actions, 'identity'):
                        actions.evidence()
                    evidence = json.loads((root/'result.json').read_text())
                    self.assertEqual(evidence['status'], expected)
                    self.assertEqual(evidence['kernel_seed_status'], 'pending-unknown')
                    self.assertEqual(evidence['reason'], 'cumulative-unknown-role')
