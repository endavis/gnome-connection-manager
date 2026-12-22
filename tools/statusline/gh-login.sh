#!/bin/bash

# GitHub login lookup with a cache, shared by .claude/statusline-command.sh and
# tools/statusline/agy-statusline.sh. Both source this file and call
# `statusline_gh_login <dir>`, which prints the login, or nothing on failure.
# See docs/development/ai/statusline.md#github-login-cache.
#
# The login is kept in the project's tmp/ for a day, so a refresh makes no
# network request once it is known. Only a validated login is stored.

GH_LOGIN_TTL=86400    # seconds a cached login stays valid
GH_FAIL_BACKOFF=300   # seconds to wait after a failed lookup
GH_LOOKUP_LIMIT=3     # seconds a lookup may take

# Age in seconds of a file's mtime; prints nothing when it cannot be read.
# Probe for BSD stat first (GNU `stat -f` is "filesystem status" and prints junk).
_gh_file_age() {
    local mtime
    if stat -f %m "$1" >/dev/null 2>&1; then
        mtime=$(stat -f %m "$1" 2>/dev/null)
    else
        mtime=$(stat -c %Y "$1" 2>/dev/null)
    fi
    [[ "$mtime" =~ ^[0-9]+$ ]] && echo $(( $(date +%s) - mtime ))
}

# A GitHub login is letters, digits and hyphens (underscore for managed users).
# The callers print it through `printf '%b'`, so nothing else may pass.
_gh_valid_login() { [[ "$1" =~ ^[A-Za-z0-9_-]{1,64}$ ]]; }

# Look the login up, giving up after GH_LOOKUP_LIMIT seconds. A watchdog is used
# instead of `timeout`, which macOS does not ship. `gh api` writes the HTTP error
# body to stdout on failure, so the caller discards the output on a non-zero exit.
_gh_lookup() {
    local gp wd rc
    gh api user --jq ".login" 2>/dev/null &
    gp=$!
    ( sleep "$GH_LOOKUP_LIMIT"; kill "$gp" ) >/dev/null 2>&1 &
    wd=$!
    wait "$gp" 2>/dev/null
    rc=$?
    kill "$wd" 2>/dev/null
    return $rc
}

statusline_gh_login() {
    local dir="$1" root tmp="" cache fail age cached out tmpfile
    if [[ -n "$dir" && -d "$dir" ]]; then
        root=$(git -C "$dir" rev-parse --show-toplevel 2>/dev/null)
        if [[ -n "$root" ]]; then
            tmp="$root/tmp"
            # A missing tmp/ is created only when git ignores files in it. The
            # probe names a file inside tmp/, which also matches a `tmp/*` rule.
            # Nothing is written outside the project, and an unignored tmp/ is
            # left alone.
            if [[ ! -d "$tmp" ]] && git -C "$root" check-ignore -q tmp/.statusline-gh-login 2>/dev/null; then
                mkdir "$tmp" 2>/dev/null
            fi
            [[ -d "$tmp" && -w "$tmp" ]] || tmp=""
        fi
    fi
    if [[ -n "$tmp" ]]; then
        cache="$tmp/.statusline-gh-login"
        fail="$tmp/.statusline-gh-login.fail"
        if [[ -f "$cache" ]]; then
            age=$(_gh_file_age "$cache")
            if [[ -n "$age" && "$age" -ge 0 && "$age" -lt "$GH_LOGIN_TTL" ]]; then
                IFS= read -r cached < "$cache" 2>/dev/null
                if _gh_valid_login "$cached"; then
                    printf '%s' "$cached"
                    return 0
                fi
            fi
        fi
        if [[ -f "$fail" ]]; then
            age=$(_gh_file_age "$fail")
            [[ -n "$age" && "$age" -ge 0 && "$age" -lt "$GH_FAIL_BACKOFF" ]] && return 0
        fi
    fi
    if out=$(_gh_lookup) && _gh_valid_login "$out"; then
        if [[ -n "$tmp" ]]; then
            # Per-process file, then rename: sessions refreshing at once never
            # read a half-written login.
            tmpfile="$cache.$$"
            if printf '%s\n' "$out" > "$tmpfile" 2>/dev/null; then
                mv -f "$tmpfile" "$cache" 2>/dev/null || rm -f "$tmpfile" 2>/dev/null
                rm -f "$fail" 2>/dev/null
            else
                rm -f "$tmpfile" 2>/dev/null
            fi
        fi
        printf '%s' "$out"
    elif [[ -n "$tmp" ]]; then
        : > "$fail" 2>/dev/null
    fi
    return 0
}
