#!/bin/bash
# Helpers for the Caddy site files shared by managed clusters.

caddy_sites_dir() {
    local directory
    directory=$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/etc/caddy/sites"}}{{.Source}}{{end}}{{end}}' pycluster-caddy) || return
    if [ -z "$directory" ] || [ ! -d "$directory" ]; then
        echo "Caddy sites mount is unavailable on this host" >&2
        return 1
    fi
    printf '%s\n' "$directory"
}

caddy_site_for_host() {
    local directory=$1 host=$2 site
    for site in "$directory"/*.caddy; do
        if [ -f "$site" ] && grep -Fxiq -e "https://$host {" -e "$host {" -- "$site"; then
            printf '%s\n' "$site"
            return
        fi
    done
    return 1
}

caddy_container_host() {
    local environment
    environment=$(docker inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$1") || return
    if grep -Fxq 'PYCLUSTER_SSL=true' <<<"$environment"; then
        sed -n 's/^PYCLUSTER_HOST=//p' <<<"$environment"
    fi
}

caddy_release_site() {
    local directory=$1 cluster=$2 host=${3,,} marker reference legacy shared
    local in_use=false containers container other_host
    marker="$directory/.cluster-$cluster.host"
    legacy="$directory/$cluster.caddy"
    CADDY_SITE_CHANGED=false
    if [ -f "$marker" ]; then
        host=$(<"$marker")
        rm -- "$marker"
    elif [ -f "$legacy" ]; then
        # Site files made by releases that used one file per cluster.
        host=$(sed -nE 's|^https://([A-Za-z0-9._-]+) \{$|\1|p' "$legacy")
        host=${host,,}
    fi
    if ! [[ "$host" =~ ^[a-z0-9._-]+$ ]]; then
        return
    fi
    shared="$directory/@$host.caddy"

    for reference in "$directory"/.cluster-*.host; do
        if [ -f "$reference" ] && [ "$(<"$reference")" = "$host" ]; then
            in_use=true
            break
        fi
    done
    if [ "$in_use" = false ]; then
        # A cluster using PYCLUSTER_MANAGE_CADDY=false can share this site
        # without a marker.
        containers=$(docker ps -aq --filter label=pycluster.managed=true) || return
        for container in $containers; do
            other_host=$(caddy_container_host "$container") || return
            if [ "${other_host,,}" = "$host" ]; then
                in_use=true
                break
            fi
        done
    fi
    if [ "$in_use" = true ]; then
        if [ -f "$legacy" ] && [ ! -f "$shared" ] &&
            grep -Fxiq -- "https://$host {" "$legacy"; then
            mv -- "$legacy" "$shared"
        fi
        return
    fi

    for reference in "$shared" "$legacy"; do
        if [ -f "$reference" ] && grep -Fxiq -- "https://$host {" "$reference"; then
            rm -- "$reference"
            CADDY_SITE_CHANGED=true
        fi
    done
}
