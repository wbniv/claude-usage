#!/usr/bin/env bash
# GNOME Shell embeds its JavaScript sources in libshell.
set -euo pipefail
export LC_ALL=C
libs=(/usr/lib/gnome-shell/libshell-*.so)
lib=${1:-${libs[0]}}
if [[ ! -r "$lib" ]]; then
    echo "lint-gnome: cannot read $lib" >&2
    exit 1
fi
echo "lint-gnome: checking $lib"
failed=0
for symbol in getSystemSource isTransient 'addAction(label, callback)' launch_default_for_uri; do
    if grep -aFq -- "$symbol" "$lib"; then
        echo "lint-gnome: PRESENT  $symbol"
    else
        echo "lint-gnome: MISSING  $symbol" >&2
        failed=1
    fi
done
exit "$failed"
