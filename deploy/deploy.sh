#!/usr/bin/env bash
# Puts the newest main of both repositories on the site. GitHub Actions starts it over SSH after
# the tests pass (see "Automatic deploy" in README.md); it can also be run by hand on the server.
#
# If the build fails, the site is not touched. If the new version does not answer, the previous one
# comes back, unless the database was already migrated: old code cannot run on a newer database, so
# then a person decides (the copy made just before the deploy is in backups/).
#
# Only the lines written with "say" reach GitHub, where the logs are public. Everything else stays
# on the server, in ~/nailsbyscooby/deploy-logs.
set -Eeuo pipefail

ROOT="${NBS_ROOT:-$HOME/nailsbyscooby}"
GITHUB_API="${NBS_GITHUB_API:-https://api.github.com/repos/beatriz-oz}"
LOGS="$ROOT/deploy-logs"
# The commits on the site, written when a deploy ends well.
LIVE_FILE="$LOGS/live"
# Exists while a deploy is not finished (or was interrupted, or left for a person): it holds the
# version of the database from before, so the next deploy still knows what it can go back to.
UNFINISHED="$LOGS/unfinished"
BACK=bx-sch-4-nbs
FRONT=bx-sch-4-nbs-front
IMAGES=(api scheduler web)
MIN_FREE_KB=$((5 * 1024 * 1024))
TESTS_TIMEOUT="${NBS_TESTS_TIMEOUT:-900}"
HEALTH_TIMEOUT="${NBS_HEALTH_TIMEOUT:-150}"

# The name of the tests of each repository in its .github/workflows/tests.yml.
declare -A TESTS=(
    [$BACK]="Lint, migrations and pytest"
    [$FRONT]="Translations, unit tests and build"
)
declare -A LIVE NEXT

say() { echo "$(date -u +%H:%M:%S) $*" | tee -a /dev/fd/3; }
stop() { say "STOPPED: $*"; exit 1; }
compose() { docker compose --project-directory "$ROOT/$BACK/deploy" "$@"; }
in_repo() { git -C "$ROOT/$1" "${@:2}"; }

# Waits until GitHub says the tests of this commit passed: the two repositories are often merged
# together, and the tests of the other one may still be running.
wait_for_tests() {
    local repo=$1 commit=$2 deadline=$((SECONDS + TESTS_TIMEOUT)) result announced=''
    while true; do
        result=$(curl -fsS --max-time 20 "$GITHUB_API/$repo/commits/$commit/check-runs?per_page=100" |
            jq -r --arg name "${TESTS[$repo]}" \
                '[.check_runs[] | select(.name == $name)] | max_by(.id) | .conclusion // "waiting"') || result=waiting
        case "$result" in
            success) return ;;
            waiting) ;;
            *) stop "the tests of $repo ${commit:0:7} did not pass ($result)." ;;
        esac
        ((SECONDS < deadline)) || stop "no result for the tests of $repo ${commit:0:7} yet."
        [[ -n $announced ]] || say "Waiting for the tests of $repo ${commit:0:7}."
        announced=yes
        sleep 30
    done
}

public_url() { sed -n 's/^PUBLIC_URL=//p' "$ROOT/$BACK/deploy/.env" | tr -d '"\r'; }

# The site as a visitor sees it, and an answer of the API that comes from the database.
is_healthy() {
    local url
    url=$(public_url)
    curl -fsS --max-time 10 -o /dev/null "$url/pt-PT/" &&
        curl -fsS --max-time 10 -o /dev/null "$url/v1/policies/current" &&
        [[ -n $(compose ps --status running --quiet scheduler) ]]
}

wait_until_healthy() {
    local deadline=$((SECONDS + HEALTH_TIMEOUT))
    until is_healthy; do
        ((SECONDS < deadline)) || return 1
        sleep 5
    done
}

database_version() {
    compose exec -T db sh -c \
        'mysql -N -uroot -p"$MYSQL_ROOT_PASSWORD" "$MYSQL_DATABASE" -e "SELECT version_num FROM alembic_version"'
}

# A copy of the database, only accepted if mysqldump wrote its last line. The backup container
# deletes it with the daily ones, after 14 days.
back_up_database() {
    compose exec -T -e NAME="$1" backup bash -c '
        set -euo pipefail
        trap "rm -f /backups/$NAME.tmp" EXIT
        mysqldump -h db -uroot -p"$MYSQL_ROOT_PASSWORD" --single-transaction --routines --no-tablespaces \
            "$MYSQL_DATABASE" | gzip > "/backups/$NAME.tmp"
        gunzip -c "/backups/$NAME.tmp" | tail -n 1 | grep "^-- Dump completed" > /dev/null
        mv "/backups/$NAME.tmp" "/backups/$NAME"'
}

move_code_to() { # live | next
    local repo
    for repo in "$BACK" "$FRONT"; do
        if [[ $1 == next ]]; then
            in_repo "$repo" merge --ff-only "${NEXT[$repo]}"
        else
            in_repo "$repo" reset --hard "${LIVE[$repo]}"
        fi
    done
}

tag_images() { # from-tag to-tag
    local image
    for image in "${IMAGES[@]}"; do
        docker tag "$PROJECT-$image:$1" "$PROJECT-$image:$2"
    done
}

finished_with() { # live | next
    if [[ $1 == next ]]; then
        printf '%s\n' "${NEXT[$BACK]}" "${NEXT[$FRONT]}" > "$LIVE_FILE"
    fi
    rm -f "$UNFINISHED"
}

# Before the new version starts: only the code and the names of the images have changed.
undo_build() {
    move_code_to live
    tag_images previous latest
}

# If an earlier deploy had already started a newer version, it is still unfinished.
cancel_build() {
    undo_build
    [[ -s $UNFINISHED ]] || finished_with live
}

restore_previous_version() {
    undo_build
    compose up -d --no-build
    wait_until_healthy
}

deploy() {
    local repo changed='' backup before after recorded=()

    exec 9> "$LOGS/.lock"
    flock -w 2400 9 || stop "another deploy is still running."

    [[ ! -f $LIVE_FILE ]] || mapfile -t recorded < "$LIVE_FILE"
    for repo in "$BACK" "$FRONT"; do
        [[ $(in_repo "$repo" branch --show-current) == main ]] || stop "$repo on the server is not on main."
        [[ -z $(in_repo "$repo" status --porcelain --untracked-files=no) ]] || stop "$repo has changes made on the server."
        in_repo "$repo" fetch --quiet origin main
        LIVE[$repo]=$(in_repo "$repo" rev-parse HEAD)
        NEXT[$repo]=$(in_repo "$repo" rev-parse origin/main)
        in_repo "$repo" merge-base --is-ancestor HEAD origin/main || stop "$repo on the server is not a past version of main."
        # After an interrupted deploy the code is already the new one, but the site is not.
        if [[ -f $UNFINISHED && ${#recorded[@]} == 2 ]]; then
            [[ $repo == "$BACK" ]] && LIVE[$repo]=${recorded[0]} || LIVE[$repo]=${recorded[1]}
        fi
        if [[ ${LIVE[$repo]} != "${NEXT[$repo]}" ]]; then
            changed=yes
            say "$repo: ${LIVE[$repo]:0:7} -> ${NEXT[$repo]:0:7}"
        fi
    done
    if [[ -z $changed && ! -f $UNFINISHED ]] && is_healthy; then
        say "The newest version is already on the site."
        return
    fi

    for repo in "$BACK" "$FRONT"; do
        wait_for_tests "$repo" "${NEXT[$repo]}"
    done
    (($(df --output=avail -k "$ROOT" | tail -n 1) > MIN_FREE_KB)) || stop "less than 5 GB free on the server."

    PROJECT=$(compose config --format json | jq -r .name)
    if [[ -f $UNFINISHED ]]; then
        say "The last deploy did not finish: starting over."
    else
        # What is on the site now, also for the first time this script runs.
        printf '%s\n' "${LIVE[$BACK]}" "${LIVE[$FRONT]}" > "$LIVE_FILE"
        tag_images latest previous
        : > "$UNFINISHED"
    fi
    say "Building. The site stays as it is meanwhile."
    move_code_to next
    if ! compose build; then
        cancel_build
        stop "the build failed. The site was not touched."
    fi

    backup="before-deploy-$(date -u +%Y-%m-%d_%H%M%S).sql.gz"
    if ! back_up_database "$backup" || ! before=$(database_version); then
        cancel_build
        stop "the copy of the database failed. The site was not touched."
    fi
    say "Database copied: $backup"
    if [[ -s $UNFINISHED ]]; then
        before=$(< "$UNFINISHED")
    else
        echo "$before" > "$UNFINISHED"
    fi

    say "Starting the new version."
    if compose up -d && wait_until_healthy; then
        finished_with next
        say "Done: the new version is on the site and answering."
        docker image prune --force # only images without a name: the ones just replaced
        return
    fi

    compose logs --tail 100 api web scheduler
    after=$(database_version) || after=unknown
    if [[ $after != "$before" ]]; then
        stop "the new version does not answer, and the database was already migrated ($before -> $after). NOT undone: it needs a person. Copy from before: $backup"
    fi
    say "The new version does not answer. Going back to the previous one."
    restore_previous_version || stop "the previous version does not answer either: the site is DOWN."
    finished_with live
    stop "the new version did not answer. The previous one is back on the site."
}

main() {
    local name status=0 job
    mkdir -p "$LOGS"
    chmod 700 "$LOGS"
    find "$LOGS" -name '*.log' -mtime +60 -delete
    name="$LOGS/$(date -u +%Y-%m-%d_%H%M%S)-$$"

    # In the background, writing to files: if the connection drops, the deploy still finishes.
    : > "$name.public.log"
    trap '' HUP
    (deploy) > "$name.log" 2>&1 3>> "$name.public.log" < /dev/null &
    job=$!
    tail -n +1 -s 1 -f --pid="$job" "$name.public.log"
    wait "$job" || status=$?
    ((status == 0)) || echo "The deploy failed. Full log on the server: $name.log"
    exit "$status"
}

main
