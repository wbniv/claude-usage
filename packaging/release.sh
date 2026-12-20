#!/usr/bin/env bash
# Build only committed files. A retry can publish an already pushed tag.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
version=$(awk '/^Version:/ {print $2}' packaging/control)
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
tag=v$version
commit=$(git rev-parse HEAD)
[[ $(git branch --show-current) == main ]] || { echo 'Release from main only' >&2; exit 1; }
git diff --exit-code HEAD -- . ':(exclude)docs/transcripts/' ':(exclude).claude/memory/'
gh auth status >/dev/null
if git show-ref --verify --quiet "refs/tags/$tag"; then
    [[ $(git rev-parse "$tag^{commit}") == "$commit" ]] || { echo "$tag points elsewhere" >&2; exit 1; }
fi
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
git archive "$commit" | tar -x -C "$stage"
deb="claude-usage_${version}_all.deb"
zip="claude-usage-chrome-$version.zip"
(
    cd "$stage"
    [[ $(python3 -c 'import json; print(json.load(open("chrome-extension/manifest.json"))["version"])') == "$version" ]]
    # Supply the staged star to the icon generator even on KDE and headless hosts.
    mkdir -p data/gnome-shell/extensions
    ln -s "$stage/desktop/gnome" data/gnome-shell/extensions/claude-usage@indri.studio
    XDG_DATA_HOME="$stage/data" bash packaging/build-deb.sh
    bash packaging/build-chrome-zip.sh
    unzip -tq "dist/$zip"
)
deps=$(sed -n '/^Depends:/ {s/^Depends: //; s/([^)]*)//g; s/,//g; p;}' "$stage/packaging/control")
for base in 24.04 26.04; do
    image="claude-usage-test:$base"
    docker build --build-arg BASE="ubuntu:$base" --build-arg DEPS="$deps" \
        -f packaging/test-deb.Dockerfile -t "$image" packaging
    docker run --rm --network none -v "$stage/dist:/dist:ro" -v "$PWD/packaging:/tests:ro" \
        "$image" bash -ec 'dpkg -i "$1"; python3 /tests/test-installed.py; bash /tests/test-deb-verify.sh' _ "/dist/$deb"
done
mkdir -p dist
cp "$stage/dist/$deb" "$stage/dist/$zip" dist/
[[ $(git rev-parse HEAD) == "$commit" ]]
git show-ref --verify --quiet "refs/tags/$tag" || git tag "$tag" "$commit"
git push --atomic origin "$commit:refs/heads/main" "refs/tags/$tag"
gh release create "$tag" --verify-tag --title "Claude Usage $tag" --generate-notes \
    "$stage/dist/$deb" "$stage/dist/$zip"
