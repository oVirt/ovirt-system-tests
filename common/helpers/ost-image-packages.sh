#!/bin/bash

suite=$1
OST_IMAGES_DISTRO=$2

source common/helpers/ost-images.sh

if [[ -f "$suite/ost.json" ]]; then
    ost_json_file="$suite/ost.json"

    packages=()
    # "<distro-or-empty>|<root_disk_var>" per VM; empty distro = the suite's global one
    while IFS='|' read -r vm_distro var; do
        # role = lowercased dash-joined tail of an OST_IMAGES_* var
        # (OST_IMAGES_HOST_INSTALLED -> host-installed), same as lagofy.sh
        role=$(echo "${var#OST_IMAGES_}" | tr 'A-Z_' 'a-z-')
        packages+=("ost-images-${vm_distro:-$OST_IMAGES_DISTRO}-${role}")
    done < <(jq -r '.vms[] | "\(.distro // "")|\(.root_disk_var)"' "$ost_json_file")

    {
        printf '{"ost_images_rpms":['
        for e in "${packages[@]}"; do
            printf '"%s",' "$e"
        done | sed 's/,$//'
        printf ']}\n'
    } > ost_image_vars.json
fi
