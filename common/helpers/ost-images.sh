#!/bin/bash -xe

if [[ -n "$CUSTOM_OST_IMAGES_REPO" ]]; then
  echo "Installing custom ost-images from $CUSTOM_OST_IMAGES_REPO"
  sudo dnf -y --installroot="$OST_REPO_ROOT/custom-ost-images" --releasever=/  install bash
  sudo dnf -y --installroot="$OST_REPO_ROOT/custom-ost-images" --releasever=/ --repo=custom-ost-images --repofrompath custom-ost-images,${CUSTOM_OST_IMAGES_REPO} --setopt=custom-ost-images.gpgcheck=0 --setopt=custom-ost-images.metadata_expire=60 --setopt=sslverify=0 install ost-images-\* || exit 1
  sudo chown `id -u`:`id -g` -R custom-ost-images
  chmod ug+rwX -R "$OST_REPO_ROOT/custom-ost-images"
  find "$OST_REPO_ROOT/custom-ost-images" -name \*id_rsa | xargs chmod 600
  OST_IMAGES_DIR="$OST_REPO_ROOT/custom-ost-images/usr/share/ost-images"
else
  OST_IMAGES_DIR=${OST_IMAGES_DIR:=/usr/share/ost-images}
fi

OST_IMAGES_DISTRO=${OST_IMAGES_DISTRO:=centos9}

# Per-distro image path. role = lowercased dash-joined tail of an OST_IMAGES_* var
# (OST_IMAGES_HOST_INSTALLED -> host-installed).
ost_image_path() {  # $1 = distro ; $2 = role
  echo "${OST_IMAGES_DIR}/$1-$2.qcow2"
}

OST_IMAGES_BASE=${OST_IMAGES_BASE:-${OST_IMAGES_DIR}/${OST_IMAGES_DISTRO}-base.qcow2}
OST_IMAGES_ENGINE_INSTALLED=${OST_IMAGES_ENGINE_INSTALLED:-${OST_IMAGES_DIR}/${OST_IMAGES_DISTRO}-engine-installed.qcow2}
OST_IMAGES_HOST_INSTALLED=${OST_IMAGES_HOST_INSTALLED:-${OST_IMAGES_DIR}/${OST_IMAGES_DISTRO}-host-installed.qcow2}
OST_IMAGES_HE_INSTALLED=${OST_IMAGES_HE_INSTALLED:-${OST_IMAGES_DIR}/${OST_IMAGES_DISTRO}-he-installed.qcow2}
OST_IMAGES_STORAGE=${OST_IMAGES_STORAGE:=${OST_IMAGES_DIR}/${OST_IMAGES_DISTRO}-storage.qcow2}
OST_IMAGES_SSH_KEY=${OST_IMAGES_SSH_KEY:-${OST_IMAGES_DIR}/${OST_IMAGES_DISTRO}_id_rsa}

package_base=ost-images-
distro_package_base=${package_base}${OST_IMAGES_DISTRO}-
OST_IMAGES_BASE_PACKAGE=${distro_package_base}base
OST_IMAGES_ENGINE_INSTALLED_PACKAGE=${distro_package_base}engine-installed
OST_IMAGES_HOST_INSTALLED_PACKAGE=${distro_package_base}host-installed
OST_IMAGES_HE_INSTALLED_PACKAGE=${distro_package_base}he-installed
OST_IMAGES_STORAGE_PACKAGE=${distro_package_base}storage

for i in OST_IMAGES_BASE OST_IMAGES_ENGINE_INSTALLED OST_IMAGES_HOST_INSTALLED OST_IMAGES_HE_INSTALLED OST_IMAGES_STORAGE OST_IMAGES_SSH_KEY; do
  [[ -r "${!i}" ]] || declare $i=/usr/share/ost-images/$(basename ${!i})
  echo "${i} ${!i} $(rpm -qf ${!i} 2>/dev/null)"
done

export $(set | grep ^OST_IMAGES_ | cut -d= -f1)
