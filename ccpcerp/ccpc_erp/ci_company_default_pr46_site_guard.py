# Copyright (c) 2026, CCPC and contributors
"""Fail-closed guard for synthetic PR46 Frappe/MariaDB integration tests only.

Never authorize a persistent DEVELOPMENT, PRODUCTION, or other site. Requires
the exact draft PR, reviewer branch, GitHub-hosted runner, and isolated CI site.
This module itself imports no Frappe or secrets.
"""
import json
import os
import re

REPO = "ccpcerp/ccpcerp"
SITE = "ci-company-default-pr46.localhost"
WORKFLOW = "CCPC Company Default PR46 - disposable MariaDB"
JOB = "company-default-disposable-db"
HEAD_BRANCH = "review/company-default-cost-centers-2026-11-28"
BASE_BRANCH = "review/stockroom-center-proposer-2026-11-27"
SOURCE_SHA_RE = re.compile(r"^[0-9a-f]{40}$")


def is_disposable_pr46_site(site, db_host=None, db_type=None):
    env = os.environ
    sha = env.get("CCPC_PR46_SOURCE_SHA", "")
    event_path = env.get("GITHUB_EVENT_PATH", "")
    if not all((
        type(site) is str and site == SITE,
        db_host == "127.0.0.1",
        db_type in (None, "mariadb"),
        env.get("GITHUB_ACTIONS") == "true",
        env.get("CI") == "true",
        env.get("GITHUB_EVENT_NAME") == "pull_request",
        env.get("GITHUB_REPOSITORY") == REPO,
        env.get("GITHUB_REF") == "refs/pull/46/merge",
        env.get("GITHUB_HEAD_REF") == HEAD_BRANCH,
        env.get("GITHUB_BASE_REF") == BASE_BRANCH,
        env.get("GITHUB_WORKFLOW") == WORKFLOW,
        env.get("GITHUB_JOB") == JOB,
        env.get("GITHUB_RUN_ATTEMPT") == "1",
        (env.get("GITHUB_RUN_ID") or "").isdigit(),
        int(env.get("GITHUB_RUN_ID") or "0") > 0,
        env.get("CCPC_ALLOW_COMPANY_DEFAULT_PR46_DB") == "synthetic-ci-only",
        SOURCE_SHA_RE.fullmatch(sha),
        event_path and os.path.isfile(event_path),
    )):
        return False
    try:
        with open(event_path, encoding="utf-8") as stream:
            event = json.load(stream)
        pr = event["pull_request"]
        return all((
            event.get("action") == "synchronize",
            pr.get("number") == 46,
            pr.get("draft") is True,
            pr["head"]["repo"]["full_name"] == REPO,
            pr["head"]["ref"] == HEAD_BRANCH,
            pr["head"]["sha"] == sha,
            pr["base"]["repo"]["full_name"] == REPO,
            pr["base"]["ref"] == BASE_BRANCH,
        ))
    except (OSError, UnicodeError, ValueError, KeyError, TypeError):
        return False


def assert_disposable_pr46_site(site, db_host=None, db_type=None):
    if not is_disposable_pr46_site(site, db_host=db_host, db_type=db_type):
        raise RuntimeError(
            "Company-default financial SQL tests are restricted to the exact "
            "isolated GitHub Actions PR46 synthetic Frappe/MariaDB site."
        )
