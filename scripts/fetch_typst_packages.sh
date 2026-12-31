#!/usr/bin/env bash
# Put the Typst Universe packages that the given files import where Typst looks for them, so its
# first compile downloads nothing. A package that is already there is left alone.
set -euo pipefail

if [[ $# -eq 0 ]]; then
	printf 'usage: %s <file.typ> [<file.typ> ...]\n' "$0" >&2
	exit 2
fi

# https://github.com/typst/packages#downloads
cache="${XDG_CACHE_HOME:-$HOME/.cache}/typst/packages/preview"
found="$(sed -nE 's/^#import "@preview\/([a-z0-9-]+):([0-9]+\.[0-9]+\.[0-9]+)".*/\1 \2/p' "$@" | sort -u)"
[[ -n "$found" ]] || {
	printf 'FAIL: no @preview package is imported in: %s\n' "$*" >&2
	exit 1
}
while read -r name version; do
	folder="$cache/$name/$version"
	[[ -f "$folder/typst.toml" ]] && continue
	mkdir -p "$cache/$name"
	part="$(mktemp -d "$cache/$name/.part-XXXXXX")"
	trap 'rm -rf -- "${part:?}" "${part:?}.tar.gz"' EXIT
	curl -fsSL --retry 5 --retry-all-errors --max-time 60 \
		"https://packages.typst.org/preview/$name-$version.tar.gz" -o "$part.tar.gz"
	tar -xzf "$part.tar.gz" -C "$part"
	mv -T "$part" "$folder"
	printf 'fetched %s %s\n' "$name" "$version"
done <<<"$found"
