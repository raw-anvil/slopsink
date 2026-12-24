#!/bin/sh
# Run a complete local handoff trial in a disposable Git repository.
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
trial=$(mktemp -d)
trap 'rm -rf -- "$trial"' EXIT
repo="$trial/shop project"
mkdir "$repo"
cp -R "$root/examples/samesame/." "$repo/"
cd "$repo"
git init -q
n="$root/skills/notdone/scripts/evidence.py"
m="$root/skills/samesame/scripts/mutate.py"
u="$root/skills/samesame/scripts/run_unittest.py"

# The same test command initially exercises the weak suite only.
cp tests/test_rubber_stamp.py tests/test_active.py
python3 "$n" init shop "pricing tests pass" "four pricing changes detected"
check_tests() {
    python3 "$n" run shop 1 -- python3 -B "$u" tests.test_active
}
check_changes() {
    python3 "$n" run shop 2 -- python3 "$m" mutations.json --strict --json -- \
        python3 -B "$u" tests.test_active > "$trial/$1.json" 2> "$trial/$1.log"
}
check_tests
if check_changes before; then
    echo "Expected the weak suite to miss pricing changes" >&2
    exit 1
else
    test "$?" -eq 1
fi
python3 "$n" status shop || test "$?" -eq 1

# Replace only the tests. Handoff evidence for the previous suite is stale.
cp tests/test_guards.py tests/test_active.py
python3 "$n" status shop || test "$?" -eq 1
check_tests
check_changes after || { cat "$trial/after.log" >&2; exit 1; }
python3 "$m" --compare "$trial/before.json" "$trial/after.json"
python3 "$n" status shop
