#!/bin/bash

validate_cluster_name() {
    local LC_ALL=C
    if ! [[ "$1" =~ ^[a-z0-9_]+$ ]]; then
        printf 'invalid cluster name: %q (use only a-z, 0-9, and _)\n' "$1" >&2
        return 1
    fi
}
