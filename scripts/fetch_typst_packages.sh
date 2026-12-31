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
mkdir -p "$cache"
work="$(mktemp -d "$cache/.part-XXXXXX")"
trap 'rm -rf -- "${work:?}"' EXIT
while read -r name version; do
	folder="$cache/$name/$version"
	[[ -d "$folder" ]] && continue # it was moved there whole
	mkdir -p "$cache/$name" "$work/$name-$version"
	curl -fsSL --retry 5 --retry-all-errors --max-time 60 \
		"https://packages.typst.org/preview/$name-$version.tar.gz" -o "$work/package.tar.gz"
	tar -xzf "$work/package.tar.gz" -C "$work/$name-$version"
	mv -T "$work/$name-$version" "$folder"
	printf 'fetched %s %s\n' "$name" "$version"
done <<<"$found"
