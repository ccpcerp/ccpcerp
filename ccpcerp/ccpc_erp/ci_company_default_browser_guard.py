"""Synthetic-only browser race gate; not a production policy."""
import json
import os
from pathlib import Path
import re

SITE = "ci-company-default-browser.localhost"
BRANCH = "review/company-default-browser-race-2026-12-01"
AUTHORIZED_PARENT = "7554ff659f61b615bea3761850cb5cd21c257418"

def assert_browser_site(site, db_host=None, db_type=None):
    env = os.environ
    sha = env.get("CCPC_BROWSER_SOURCE_SHA", "")
    if not (site == SITE and db_host == "127.0.0.1" and db_type == "mariadb"):
        raise RuntimeError('Browser race restricted to the exact hosted synthetic CI event/site')
    if not (env.get("GITHUB_ACTIONS") == "true" and env.get("CI") == "true"):
        raise RuntimeError('Browser race restricted to the exact hosted synthetic CI event/site')
    if not (env.get("RUNNER_ENVIRONMENT") == "github-hosted"):
        raise RuntimeError('Browser race restricted to the exact hosted synthetic CI event/site')
    if not (env.get("GITHUB_REPOSITORY") == "ccpcerp/ccpcerp"):
        raise RuntimeError('Browser race restricted to the exact hosted synthetic CI event/site')
    if not (env.get("GITHUB_EVENT_NAME") == "push"):
        raise RuntimeError('Browser race restricted to the exact hosted synthetic CI event/site')
    if not (env.get("GITHUB_REF") == "refs/heads/" + BRANCH):
        raise RuntimeError('Browser race restricted to the exact hosted synthetic CI event/site')
    if not (env.get("GITHUB_WORKFLOW") == "CCPC Company Default - browser race"):
        raise RuntimeError('Browser race restricted to the exact hosted synthetic CI event/site')
    if not (env.get("GITHUB_JOB") == "browser-race"):
        raise RuntimeError('Browser race restricted to the exact hosted synthetic CI event/site')
    if not (env.get("GITHUB_RUN_ATTEMPT") == "1"):
        raise RuntimeError('Browser race restricted to the exact hosted synthetic CI event/site')
    if not (env.get("CCPC_ALLOW_BROWSER_RACE") == "synthetic-ci-only"):
        raise RuntimeError('Browser race restricted to the exact hosted synthetic CI event/site')
    if not (re.fullmatch(r"[0-9a-f]{40}", sha) and sha == env.get("GITHUB_SHA")):
        raise RuntimeError('Browser race restricted to the exact hosted synthetic CI event/site')
    event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text())
    if not (event["ref"] == env["GITHUB_REF"] and event["after"] == sha):
        raise RuntimeError('Browser race restricted to the exact hosted synthetic CI event/site')
    if not (event["before"] == AUTHORIZED_PARENT and event["repository"]["full_name"] == env["GITHUB_REPOSITORY"]):
        raise RuntimeError('Browser race restricted to the exact hosted synthetic CI event/site')
    if not (event.get("forced") is False and event.get("deleted") is False):
        raise RuntimeError('Browser race restricted to the exact hosted synthetic CI event/site')
