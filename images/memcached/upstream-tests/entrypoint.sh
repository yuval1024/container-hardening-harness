#!/bin/bash
# Memcached upstream test entrypoint
#
# Modes:
#   default:  full t/*.t suite minus the documented skip list
#   --quick:  core subset (get/set, incr/decr, touch, flags, cas, noreply); every
#             file in it also runs in the default mode
set -uo pipefail

cd /usr/src/memcached || exit 1

# Tests that require a real -DMEMCACHED_DEBUG build or build-tree internals that a
# shipped production binary cannot provide. Reviewed 2026-07-04; keep in sync with
# ../TESTING.md "Upstream skip list".
SKIP_TESTS=(
    t/whitespace.t          # lints the source tree, not the binary
    t/64bit.t               # inspects debug-build internals
    t/chunked-extstore.t    # requires MEMCACHED_DEBUG slab tweaks
    t/misbehave.t           # requires debug build_have_MEMCACHED_DEBUG
    t/watcher.t             # depends on debug fixture timing
    t/expirations.t         # uses mem_move_time (debug-only clock travel)
    t/slabs-mover.t         # uses mem_move_time (debug-only clock travel)
    t/stats.t               # subtest 111 uses mem_move_time; rest covered by functional suite
    t/extstore.t            # MEMCACHED_DEBUG-dependent aging/flush control
    t/proxyslotcache.t      # debug-only proxy slot introspection
    t/issue_67.t            # spawns with build-tree/debug invocation assumptions (exits 2, 0 tests)
)

echo "=== memcached under test: $(./memcached --version) ==="

if [[ "${1:-}" == "--quick" ]]; then
    QUICK_TESTS=(t/getset.t t/incrdecr.t t/touch.t t/flags.t t/cas.t t/noreply.t)
    for q in "${QUICK_TESTS[@]}"; do
        [[ -f "$q" ]] || { echo "ERROR: quick test $q does not exist in this source tree" >&2; exit 1; }
        for s in "${SKIP_TESTS[@]}"; do
            [[ "$q" == "$s" ]] && { echo "ERROR: quick test $q is on the skip list" >&2; exit 1; }
        done
    done
    echo "=== Quick subset: ${QUICK_TESTS[*]} ==="
    exec prove -v "${QUICK_TESTS[@]}"
fi

mapfile -t all_tests < <(ls t/*.t | sort)
tests=()
for t in "${all_tests[@]}"; do
    skip=0
    for s in "${SKIP_TESTS[@]}"; do
        [[ "$t" == "$s" ]] && skip=1 && break
    done
    [[ $skip -eq 0 ]] && tests+=("$t")
done

echo "=== Running ${#tests[@]} of ${#all_tests[@]} test files (skipping: ${SKIP_TESTS[*]}) ==="
# Bounded parallelism with serial retry — mirrors docker-library's
# `make test PARALLEL=$nproc || make test`. High -j values (e.g. 96) make several
# suites deadlock on pipes; individual tests pass serially.
if ! timeout 900 prove -j 4 "${tests[@]}"; then
    echo "=== parallel run failed; retrying serially ==="
    timeout 1800 prove "${tests[@]}"
fi
rc=$?
echo "=== prove exit code: $rc ==="
exit "$rc"
