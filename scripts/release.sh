#!/usr/bin/env bash
# Release Fetchbox: one PR, its version bump inside it, then the tag publishes it.
#
#   scripts/release.sh 0.10.52 my-branch notes.md "What's in it"
#
# Run from the working copy of the branch to release (a clean one: everything committed).
#   1. the branch is rebased on main and its version bumped (pyproject, uv.lock,
#      web/package.json, the typed client, docs) unless an earlier try did;
#   2. the quick checks run here (lint, types, imports, the web app's check); the suite is
#      the PR's CI (every OS and Python), not run here too (RELEASE_LOCAL_SUITE=1 runs it
#      here first as well: in parallel, a failure tried once more);
#   3. the branch is pushed (as rel-<version>: CI's "release-*" names are release branches)
#      and its PR opened, or the open one updated; its checks must pass (failed ones are
#      run once more);
#   4. the PR is merged at exactly the commit tested, main's version is checked, and
#      v<version> is tagged on the merge: release.yml publishes once CI passed for that
#      commit on every OS and Python, notify-desktop.yml starts the desktop builds;
#   5. the desktop builds are watched with a limit (a hung one is force-cancelled and run
#      again once); only then is the release marked Latest, the reference plugins'
#      wheels attached, and the release checked (its files, the web UI in the wheel, the
#      macOS signing certificate).
# Each step stops the release when it fails, saying why; run it again to carry on (a
# done bump, an open PR, a merged one and a pushed tag are each picked up).
#
# Needs: gh (signed in), uv, npm, git. Optional: RELEASE_TRAILERS, lines added to the
# version commit (e.g. Co-Authored-By); RELEASE_REPO / RELEASE_DESKTOP_REPO for forks.
set -euo pipefail

V=${1:?version, e.g. 0.10.52}
BRANCH=${2:?the local branch to release}
NOTES=${3:?a file with the PR description}
TITLE=${4:-$V}
R=${RELEASE_REPO:-MichaelYagi/fetchbox}
A=${RELEASE_DESKTOP_REPO:-MichaelYagi/fetchbox-artifacts}
REMOTE_BRANCH="rel-$V"
export UV_LINK_MODE=${UV_LINK_MODE:-copy}

[[ "$V" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "not a version: $V"; exit 1; }
[ -f "$NOTES" ] || { echo "no notes file: $NOTES"; exit 1; }
NOTES=$(cd "$(dirname "$NOTES")" && pwd)/$(basename "$NOTES")
T0=$(date +%s)
say() { echo "[$(( ($(date +%s) - T0) / 60 )) min] $*"; }
stop() { echo "stopping: $*"; exit 1; }
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

[ "$(git rev-parse --abbrev-ref HEAD)" = "$BRANCH" ] || stop "not on $BRANCH here"
[ -z "$(git status --short)" ] || { git status --short; stop "uncommitted changes"; }
git fetch -q origin

# ---- 1. version ------------------------------------------------------------------------------
current() { python3 -c "import tomllib; print(tomllib.load(open('pyproject.toml','rb'))['project']['version'])"; }
if [ "$(current)" != "$V" ]; then
  git rebase -q origin/main || stop "the rebase on main didn't apply cleanly"
  OLD=$(current)
  uv sync -q
  sed -i "s/^version = \"$OLD\"/version = \"$V\"/" pyproject.toml
  [ "$(current)" = "$V" ] || stop "couldn't set the version in pyproject.toml"
  uv lock -q
  (cd web && npm ci --silent > /dev/null 2>&1 && npm version "$V" --no-git-tag-version > /dev/null \
    && npm run -s gen > /dev/null 2>&1 && npm run -s build > /dev/null 2>&1) || stop "the web build failed"
  # only the install example (download/v<old>, fetchbox-<old>-py3), never a "since" version
  sed -i -e "s/download\/v${OLD//./\\.}/download\/v$V/" \
    -e "s/fetchbox-${OLD//./\\.}-py3/fetchbox-$V-py3/" docs/plugins.md
  git commit -qam "Version $V${RELEASE_TRAILERS:+

$RELEASE_TRAILERS}"
  say "version $OLD -> $V"
fi

# ---- 2. checks ---------------------------------------------------------------------------------
uv sync -q
uv run -q ruff check . > /dev/null || stop "ruff check"
uv run -q ruff format --check . > /dev/null || stop "ruff format"
uv run -q mypy > /dev/null || stop "mypy"
uv run -q lint-imports > /dev/null || stop "lint-imports"
(cd web && npm run -s check 2>&1 | grep -q " 0 ERRORS 0 WARNINGS") || stop "the web app's type check"
# The suite: the PR's CI runs it on every OS and Python, so not here as well (it doubled a
# release's time); RELEASE_LOCAL_SUITE=1 runs it here first too
if [ "${RELEASE_LOCAL_SUITE:-}" = 1 ]; then
  # it writes torrents, audio and databases to the temporary folder, eight tests at a
  # time: one that fills up makes downloads stall and unrelated tests time out (0.10.50)
  TMP=$(python3 -c "import tempfile; print(tempfile.gettempdir())")
  FREE_MB=$(df -Pm "$TMP" | awk 'NR == 2 {print $4}')
  [ "${FREE_MB:-0}" -ge 3000 ] || stop "only ${FREE_MB} MB free in $TMP: the suite needs 3 GB (free some, then run this again)"
  uv run -q pytest -n auto --dist worksteal --reruns 1 -q -p no:cacheprovider > "$WORK/suite.txt" 2>&1 || true
  grep -E "^[0-9]+ (passed|failed)|^FAILED|^ERROR" "$WORK/suite.txt" || true
  grep -qE "^[0-9]+ passed" "$WORK/suite.txt" && ! grep -qE "[0-9]+ failed|^FAILED|^ERROR" "$WORK/suite.txt" \
    || { tail -40 "$WORK/suite.txt"; stop "the suite"; }
fi
[ -z "$(git status --short)" ] || { git status --short; stop "the checks changed files"; }
say "checks pass"

# ---- 3. the PR ---------------------------------------------------------------------------------
git push -q -f origin "$BRANCH:$REMOTE_BRANCH"
SHA=$(git rev-parse HEAD)
N=$(gh pr list -R "$R" --head "$REMOTE_BRANCH" --state open --json number -q '.[0].number')
if [ -n "$N" ]; then
  gh api -X PATCH "repos/$R/pulls/$N" -f title="$V: $TITLE" -F body=@"$NOTES" > /dev/null
else
  N=$(gh pr create -R "$R" --head "$REMOTE_BRANCH" --base main --title "$V: $TITLE" --body-file "$NOTES" \
    | grep -oE '[0-9]+$')
fi
say "PR #$N ($SHA)"

checks_done() {  # the PR's checks for this commit all finished (and some were reported)
  local out
  out=$(gh pr checks "$N" -R "$R" 2>/dev/null || true)
  printf '%s' "$out" | grep -q "$(printf '\t')" && ! printf '%s\n' "$out" | awk -F'\t' '{print $2}' | grep -q pending
}
checks_pass() { ! gh pr checks "$N" -R "$R" 2>/dev/null | awk -F'\t' '{print $2}' | grep -qvE "^pass$|^skipping$"; }
sleep 20
until checks_done; do sleep 30; done
if ! checks_pass; then
  gh pr checks "$N" -R "$R" | grep fail || true
  RID=$(gh pr checks "$N" -R "$R" 2>/dev/null | grep fail | grep -oE 'runs/[0-9]+' | head -1 | cut -d/ -f2)
  say "a check failed: running it once more"
  gh run rerun "$RID" -R "$R" --failed
  sleep 30
  until checks_done; do sleep 30; done
  checks_pass || stop "the PR's checks failed twice"
fi
say "PR checks pass"

# ---- 4. merge and tag --------------------------------------------------------------------------
if [ "$(gh pr view "$N" -R "$R" --json state -q .state)" != MERGED ]; then
  gh api -X PUT "repos/$R/pulls/$N/merge" -f sha="$SHA" -f merge_method=merge \
    -f commit_title="Merge pull request #$N: $V" > /dev/null || stop "the merge was refused"
fi
git fetch -q origin
MERGED=$(git rev-parse origin/main)
[ "$(git show origin/main:pyproject.toml | grep -m1 '^version')" = "version = \"$V\"" ] \
  || stop "main isn't version $V after the merge"
if ! git ls-remote --exit-code --tags origin "refs/tags/v$V" > /dev/null; then
  git tag -a "v$V" -m "Fetchbox $V" "$MERGED"
  git push -q origin "v$V"
fi
say "merged and tagged v$V ($(git rev-parse --short "$MERGED"))"

# ---- 5. publish --------------------------------------------------------------------------------
run_of() {  # repo, workflow file, branch or tag: its newest run's id
  gh run list -R "$1" --workflow "$2" --branch "$3" -L1 --json databaseId -q '.[0].databaseId'
}
# until the run (repo, id) has finished, whatever it ends as: "gh run watch" can return
# while it's still going (0.14.4: its Docker job still building, taken for a failure)
wait_run() {
  until [ "$(gh run view "$2" -R "$1" --json status -q .status 2> /dev/null)" = completed ]; do
    sleep 30
  done
}
sleep 30
RID=$(run_of "$R" release.yml "v$V")
[ -n "$RID" ] || stop "no release run for v$V"
wait_run "$R" "$RID"
if [ "$(gh run view "$RID" -R "$R" --json conclusion -q .conclusion)" != success ]; then
  say "the release run failed: running it once more"
  gh run rerun "$RID" -R "$R" --failed
  sleep 30
  wait_run "$R" "$RID"
  [ "$(gh run view "$RID" -R "$R" --json conclusion -q .conclusion)" = success ] || stop "the release run failed twice"
fi
say "released (packages, Docker image)"

# The desktop build (in $A) started with the tag: ~6-10 minutes. One still going at 25 is
# hung (a silent installer, once): force-cancelled, its failed jobs run again once.
AID=$(gh run list -R "$A" --event repository_dispatch -L5 --json databaseId,createdAt \
  -q "[.[] | select(.createdAt >= \"$(date -u -d "@$T0" +%Y-%m-%dT%H:%M:%SZ)\")][0].databaseId")
[ -n "$AID" ] || AID=$(gh run list -R "$A" --event repository_dispatch -L1 --json databaseId -q '.[0].databaseId')
desktop() { gh api "repos/$A/actions/runs/$AID" -q ".$1"; }
wait_desktop() {
  local end=$(( $(date +%s) + $1 * 60 ))
  while [ "$(date +%s)" -lt "$end" ]; do [ "$(desktop status)" = completed ] && return 0; sleep 20; done
  return 1
}
for try in 1 2; do
  if ! wait_desktop 25; then
    say "the desktop build is still going after 25 minutes: hung; force-cancelling it"
    gh api -X POST "repos/$A/actions/runs/$AID/force-cancel" > /dev/null || true
    wait_desktop 5 || true
  fi
  [ "$(desktop conclusion)" = success ] && break
  [ "$try" = 2 ] && break
  say "desktop build: $(desktop conclusion); running its failed jobs once more"
  gh api "repos/$A/actions/runs/$AID/jobs" -q '.jobs[] | select(.conclusion!="success") | "  \(.name): \(.conclusion)"'
  BEFORE=$(desktop run_attempt)
  gh run rerun "$AID" -R "$A" --failed
  for _ in $(seq 30); do [ "$(desktop run_attempt)" != "$BEFORE" ] && break; sleep 5; done
done
[ "$(desktop conclusion)" = success ] || stop "the desktop build failed twice: not marking v$V Latest"
say "desktop apps attached"

gh release edit "v$V" -R "$R" --prerelease=false --latest > /dev/null
gh release download "v$V" -R "$R" -p "fetchbox-$V-*.whl" -D "$WORK" --clobber
python3 -c "import glob, zipfile, sys; n = zipfile.ZipFile(glob.glob('$WORK/fetchbox-$V-*.whl')[0]).namelist(); \
sys.exit(0 if 'fetchbox/static/index.html' in n else 'the wheel has no web UI')"
mkdir -p "$WORK/plugins"
for p in plugins/*/; do uv build --wheel -q -o "$WORK/plugins" "$p"; done
gh release upload "v$V" "$WORK"/plugins/*.whl -R "$R" --clobber
git push -q origin --delete "$REMOTE_BRANCH" || true
echo "files: $(gh release view "v$V" -R "$R" --json assets -q '.assets | length')"
gh run view "$AID" -R "$A" --log 2> /dev/null | grep -o 'certificate root = H"[0-9a-f]\{8\}' | head -1 || true
say "v$V is out (Latest)"
