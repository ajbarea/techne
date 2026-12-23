#!/usr/bin/env bash
# Install apt packages on CI with a per-attempt timeout and one retry, from the runner's next
# mirror, so a slow Ubuntu mirror fails fast instead of exhausting the job's 30-minute budget.
set -euo pipefail

if [[ $# -eq 0 ]]; then
	printf 'usage: %s <pkg> [<pkg> ...]\n' "$0" >&2
	exit 2
fi

# 400 s per attempt: the slowest green run fetched 159 MB at 480 kB/s in 349 s.
TIMEOUT_SEC="${APT_TIMEOUT_SEC:-400}"
RETRY_SLEEP="${APT_RETRY_SLEEP:-5}"
# research(2026-12): GitHub's image lists azure.archive.ubuntu.com as priority:1 here and
# archive.ubuntu.com as priority:2 (actions/runner-images configure-apt-sources.sh). apt moves
# to the next mirror only when a download fails (man apt-transport-mirror), so one that is slow
# but answers is kept: run 51312057872 got 38 of 159 MB in its first 400 s, retried on the same
# mirror and timed out again.
MIRRORS="${APT_MIRRORS_FILE:-/etc/apt/apt-mirrors.txt}"

# Bound apt's per-socket wait (default 120s) so stalled mirror connections abort promptly.
sudo tee /etc/apt/apt.conf.d/99-ci-timeouts >/dev/null <<'EOF'
Acquire::http::Timeout "20";
Acquire::https::Timeout "20";
Acquire::Retries "2";
EOF

for attempt in 1 2; do
	if sudo timeout -k 10 "$TIMEOUT_SEC" bash -c '
		set -euo pipefail
		apt-get update
		DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "$@"
	' _ "$@"; then
		exit 0
	else
		rc=$?
	fi

	if [[ "$attempt" -eq 2 ]]; then
		printf 'FAIL: apt-get install failed after 2 attempts (exit %d)\n' "$rc" >&2
		exit "$rc"
	fi

	printf 'WARN: apt-get attempt %d failed or timed out (exit %d); repairing state and retrying once\n' \
		"$attempt" "$rc" >&2
	# Finish any install the timeout cut off, bounded so the step's own cap never fires first.
	sudo timeout -k 10 60 dpkg --configure -a ||
		printf 'WARN: dpkg --configure -a exited %d; retrying anyway\n' "$?" >&2
	if grep -qsE '[[:space:]]priority:1$' "$MIRRORS" &&
		grep -qE '^[^#].*[[:space:]]priority:[2-9]' "$MIRRORS"; then
		sudo sed -i -E '/[[:space:]]priority:1$/d' "$MIRRORS"
		printf 'WARN: retrying without the first mirror; left: %s\n' "$(cut -f1 "$MIRRORS" | xargs)" >&2
	fi
	# The package lists stay: apt promotes a list only once it verifies, and keeps fetched
	# .debs in /var/cache/apt/archives, so the retry resumes rather than restarts.
	sleep "$RETRY_SLEEP"
done
