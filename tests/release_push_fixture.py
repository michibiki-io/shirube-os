"""GitHub metadata fixtures for protected-main release tests."""
from contextlib import contextmanager
import json
import os
from unittest.mock import patch

from producer import actions, release_event


def push(commit='a' * 40, before='b' * 40, number=58):
    repo = {'id': release_event.REPO_ID, 'full_name': release_event.REPO}
    event = dict(repository=repo, ref=release_event.MAIN_REF, before=before, after=commit,
                 created=False, deleted=False, forced=False)
    env = dict(GITHUB_EVENT_NAME='push', GITHUB_REPOSITORY=release_event.REPO,
               GITHUB_REF=release_event.MAIN_REF, GITHUB_REF_PROTECTED='true',
               GITHUB_SHA=commit, GITHUB_WORKFLOW_SHA=commit,
               GITHUB_WORKFLOW_REF=release_event.WORKFLOW_REF, SHIRUBE_RELEASE_PR=str(number))
    return env, event


def merged_pr(commit='a' * 40, before='b' * 40, head='c' * 40, number=58, **overrides):
    _, event = push(commit, before, number)
    return dict(dict(number=number, state='closed', merged=True, merge_commit_sha=commit,
                     changed_files=1, commits=1,
                     base=dict(ref='main', sha=before, repo=event['repository']),
                     head=dict(sha=head, ref='feature')),
                **overrides)


@contextmanager
def resolve_fixture(payload, **overrides):
    """Adapt a publication fixture's PR record to the admitted push boundary."""
    source = json.loads(payload.read_text())
    pr = dict(source['pull_request'], number=source.get('number', 1))
    commit = pr.get('merge_commit_sha', 'a' * 40)
    before = pr.get('base', {}).get('sha') or 'b' * 40
    pr['base'] = dict(dict(sha=before), **pr.get('base', {}))
    pr.setdefault('head', {'sha': 'c' * 40})
    pr.setdefault('commits', 1)
    env, event = push(commit, before, pr['number'])
    event_path = payload.with_suffix('.push')
    event_path.write_text(json.dumps(event))
    with patch.dict(os.environ, dict(env, GITHUB_EVENT_PATH=str(event_path), **overrides)), \
            patch.object(actions, 'release_pr', return_value=pr):
        yield
