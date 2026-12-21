"""Immutable event and PR identities for the canonical release workflow."""
import re

REPO = 'michibiki-io/shirube-os'
REPO_ID = 1449410161
MAIN_REF = 'refs/heads/main'
WORKFLOW_REF = REPO + '/.github/workflows/release.yml@' + MAIN_REF


def same_repo(repository):
    return (isinstance(repository, dict) and repository.get('full_name') == REPO
            and repository.get('id') == REPO_ID)


def is_sha(value):
    return (isinstance(value, str) and re.fullmatch('[0-9a-f]{40}', value) is not None
            and value != '0' * 40)


def push_before(env, event, commit):
    """Return the old tip only for a regular push run of the protected release workflow."""
    before = event.get('before')
    if not (env.get('GITHUB_EVENT_NAME') == 'push'
            and env.get('GITHUB_REPOSITORY') == REPO and same_repo(event.get('repository'))
            and env.get('GITHUB_REF') == event.get('ref') == MAIN_REF
            and env.get('GITHUB_REF_PROTECTED') == 'true'
            and all(event.get(flag) is False for flag in ('created', 'deleted', 'forced'))
            and is_sha(before) and is_sha(commit) and before != commit
            and commit == event.get('after') == env.get('GITHUB_SHA') == env.get('GITHUB_WORKFLOW_SHA')
            and env.get('GITHUB_WORKFLOW_REF') == WORKFLOW_REF):
        raise ValueError('Protected main push event required')
    return before


def merged_to_main(pr, commit):
    base = pr.get('base') or {}
    return (pr.get('state') == 'closed' and pr.get('merged') is True
            and pr.get('merge_commit_sha') == commit and base.get('ref') == 'main'
            and same_repo(base.get('repo')))


def admitted_pr_number(env):
    value = env.get('SHIRUBE_RELEASE_PR', '')
    if not isinstance(value, str) or not re.fullmatch('[1-9][0-9]*', value):
        raise ValueError('Verified release PR number required')
    return int(value)
