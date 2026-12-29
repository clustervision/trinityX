#!/bin/bash

if [ ! -d /etc/trinity ]; then
    mkdir /etc/trinity
fi

if [ -f /etc/trinity/airgap_install ]; then
    export IS_AIRGAP=1
    AG_SERVER=$(cat /etc/trinity/airgap_server)
    export AG_SERVER
    if grep -q 'Red Hat Enterprise' /etc/redhat-release 2>/dev/null; then
        AG_DISTRIBUTION='RedHat'
    elif grep -q 'Rocky' /etc/redhat-release 2>/dev/null; then
        AG_DISTRIBUTION='Rocky'
    elif grep -q 'AlmaLinux' /etc/redhat-release 2>/dev/null; then
        AG_DISTRIBUTION='AlmaLinux'
    fi
    AG_RELEASE=$(grep VERSION_ID /etc/os-release | awk -F '=' '{ print $2 }' | grep -oE '[0-9\.]+' | awk -F'.' '{ print $1 }')
    AG_REPO="${AG_DISTRIBUTION:-}-${AG_RELEASE}"
    export AG_REPO
fi

# --------------------------------------------------------------------------------------

function add_message() {
  echo -e "$1" | fold -w70 -s >> /tmp/mesg.$$.dat
}

function show_message() {
  echo "****************************************************************************"
  echo "*                                                                          *"
  while read -r LINE
  do
    printf '*  %-70s  *\n' "$LINE"
  done < /tmp/mesg.$$.dat
  echo "*                                                                          *"
  echo "****************************************************************************"
  truncate -s0 /tmp/mesg.$$.dat
}

function get_confirmation() {
  local DEFAULT=$1
  local MESG=$2
  local CONFIRM=""
  while [ ! "$CONFIRM" ]; do
    case $DEFAULT in
      [Yy]|yes|Yes|YES)
        echo -n "$MESG? (<y>|n): " >&2
        ;;
      *)
        echo -n "$MESG? (y|<n>): " >&2
        ;;
    esac
    read -t 600 CONFIRM
    RET=$?
    if [ "$RET" == "142" ] || [ ! "$CONFIRM" ]; then
      CONFIRM=$DEFAULT
    fi
    case $CONFIRM in
      [Yy]|yes|Yes|YES)
         echo yes
         ;;
      [Nn]|no|No|NO)
         echo no
         ;;
      *)
         CONFIRM=""
         ;;
    esac
  done
}

function store_config() {
  local KEY=$1
  local VALUE=$2
  if [ -f /etc/trinity/prepare.conf ] && [ "$(grep '^'$KEY'=' /etc/trinity/prepare.conf)" ]; then
    sed -i 's/^'$KEY'=.*$/'$KEY'='$VALUE'/' /etc/trinity/prepare.conf
  else
    echo "$KEY=$VALUE" >> /etc/trinity/prepare.conf
  fi
}

# --------------------------------------------------------------------------------------

if [ -f /etc/trinity/prepare.conf ]; then
  while IFS='=' read -ra line; do
    comment=$(echo $line | grep '^#')
    if [ ! "$comment" ]; then
      if [ "$line" ]; then
	key=$(echo ${line[0]})
        value=$(echo ${line[1]})
        declare -x "${key}"="${value}"
        echo "$key = $value"
      fi
    fi
  done < /etc/trinity/prepare.conf
fi

# --------------------------------------------------------------------------------------

if [ ! -f TrinityX.pdf ]; then
  add_message "Please run from within the cloned TrinityX folder"
  show_message
  exit 1
fi

# --------------------- SELINUX TASKS ----------------------

SELINUX=$(getenforce)
if [ "$SELINUX" == "Disabled" ]; then
    add_message "SELinux seems to be disabled on the controller"
    add_message "If you continue, the flag enable_selinux will be set to false"
    add_message "This means you will continue without using SELinux"
    show_message
    if [ ! "$NO_SELINUX" ] && [ ! "$GITLAB_CI" ]; then
      NO_SELINUX=$(get_confirmation n "Do you want to proceed without SELinux")
      store_config 'NO_SELINUX' $NO_SELINUX
    fi
    if [ "$NO_SELINUX" == "no" ]; then
      add_message "Please have a look in /etc/selinux/config, configure SELINUX to permissive, reboot and try the installation again"
      show_message
      exit 1
    fi
    sed -i 's/^enable_selinux:\s\+true/enable_selinux: false/g' site/group_vars/all.yml*
else
  if [ "$SELINUX" == "Permissive" ]; then
    echo "SELinux in permissive state"
  else
    add_message "SELinux is currently not configured in permissive state"
    add_message "TrinityX currently only supports permissive SELinux"
    show_message
    PERM_SELINUX=$(get_confirmation y "Do you want to proceed with permissive SELinux")
    if [ "$PERM_SELINUX" == "no" ] && [ ! "$GITLAB_CI" ]; then
      add_message "Please reconsider having a look in /etc/selinux/config, configure SELINUX to permissive, setenforce 0 and try the installation again"
      show_message
      exit 1
    fi
    setenforce 0
    sed -i 's/SELINUX=enforcing/SELINUX=permissive/g' /etc/selinux/config
  fi
fi

# --------------------- TUI INSTALL ---------------------

if [ ! "$GITLAB_CI" ]; then
  if [ ! -f site/tui_configurator ]; then
    if [ ! "$(which wget)" ]; then
      dnf -y install wget
    fi
    ARCH=$(uname -m)
    TRIX_VER=$(grep 'trix_version' site/group_vars/all.yml* 2> /dev/null | grep -oE '[0-9\.]+' | sort -n | tail -n1 | grep -v '^$' || echo '15')
    if [ "$IS_AIRGAP" ]; then
      wget --directory-prefix site/ https://${AG_SERVER}/${AG_REPO}/trinityx/${TRIX_VER}/install/${ARCH}/tui_configurator
    else
      wget --directory-prefix site/ https://updates.clustervision.com/trinityx/${TRIX_VER}/install/${ARCH}/tui_configurator
    fi
    chmod 755 site/tui_configurator
  fi
fi

# inside a runner (test mode) we do not update the kernel.
if [ "$GITLAB_CI" ]; then
    dnf update -y --exclude=kernel*
else
    if [ ! "$DNF_UPGRADE" ]; then
      add_message "All installed packages will now be upgraded to the latest available versions, including the kernel."
      add_message "If you choose not to upgrade, you are responsible for making sure that kernel-dependent packages, such as ZFS and DRBD, match the running kernel ($(uname -r))."
      show_message
      DNF_UPGRADE=$(get_confirmation y "Do you want to upgrade all packages")
    fi
    store_config 'DNF_UPGRADE' $DNF_UPGRADE
    if [ "$DNF_UPGRADE" == "yes" ]; then
      dnf update -y
    else
      echo "Skipping package upgrade, as requested"
    fi
fi
dnf install curl tar git -y

# ------------------- ANSIBLE INSTALL --------------------

REDHAT_RELEASE=$(grep -i "Red Hat Enterprise Linux" /etc/os-release | grep -oE '[0-9]+' | head -n1)
if [ "$REDHAT_RELEASE" ]; then
  ARCH=$(uname -m)
  subscription-manager repos --enable codeready-builder-for-rhel-${REDHAT_RELEASE}-${ARCH}-rpms
  if [ ! "$IS_AIRGAP" ]; then
    dnf install https://dl.fedoraproject.org/pub/epel/epel-release-latest-${REDHAT_RELEASE}.noarch.rpm -y
  fi
else
  if [ ! "$IS_AIRGAP" ]; then
    dnf install epel-release -y
  fi
fi

dnf install ansible -y 2> /dev/null || true
dnf install ansible-core -y
dnf install ansible-collection-community-general -y 2> /dev/null
dnf install ansible-collection-ansible-posix -y 2> /dev/null
if [ ! "$IS_AIRGAP" ]; then
  # EOL ansible-core (2.14) builds its own TLS context and cannot reach the
  # Galaxy API against newer OpenSSL (ASN1 error), though git and dnf over
  # HTTPS are fine. Fall back to EPEL for the collections and to the git
  # source for the role (no package exists). Distros with a matched
  # ansible-core/OpenSSL pairing keep using Galaxy untouched.
  if ! ansible-galaxy collection install community.mysql community.crypto; then
    add_message "Galaxy collection install failed; falling back to EPEL packages for community.mysql and community.crypto."
    dnf install ansible-collection-community-mysql ansible-collection-community-crypto -y
  fi
  if ! ansible-galaxy install OndrejHome.pcs-modules-2; then
    add_message "Galaxy role install failed; falling back to git source for OndrejHome.pcs-modules-2."
    # ansible-galaxy only reads a role file named .yml or .yaml.
    pcs_req=$(mktemp --suffix=.yml)
    cat > "$pcs_req" <<EOF
- src: https://github.com/OndrejHome/ansible.pcs-modules-2.git
  scm: git
  name: OndrejHome.pcs-modules-2
EOF
    ansible-galaxy install -r "$pcs_req"
    rm -f "$pcs_req"
  fi
fi

# Bulletproof gate (online and airgap): the mariadb/alertx roles need a
# resolvable mysql module. Surface a missing collection here, not mid-playbook.
mysql_module_present() {
  for ns in community.mysql ansible.mysql; do
    ansible-doc -t module "${ns}.mysql_db" 2>/dev/null | grep -qi "^> ${ns}.mysql_db" && return 0
  done
  ansible-doc -t module mysql_db 2>/dev/null | grep -qi "^> .*mysql_db" && return 0
  return 1
}
if ! mysql_module_present; then
  if [ "$IS_AIRGAP" ]; then
    add_message "No mysql Ansible module resolves yet. On airgap it comes from the bundled community.mysql tarball installed by prepare_airgap.sh - confirm that ran; the mariadb/alertx roles will abort if it is still missing."
    show_message
  else
    add_message "No mysql Ansible module after installing community.mysql. Check connectivity to galaxy.ansible.com, then re-run prepare.sh."
    show_message
    exit 1
  fi
fi

# --------------------- KERNEL CHECK ----------------------
# kernel check. Did we pull in a newer kernel?
# We might want to reboot before using ZFS...
CURRENT_KERNEL=$(uname -r)
LATEST_KERNEL=$(ls -tr /lib/modules/|tail -n1)

if [ "$USE_CURRENT_KERNEL" != "yes" ] && [ "$CURRENT_KERNEL" != "$LATEST_KERNEL" ] && [ ! "$GITLAB_CI" ]; then
  add_message "Current running kernel is not the latest installed. It comes highly recommended to reboot prior continuing installation."
  add_message "After reboot, please re-run prepare.sh to make sure all requirements are met."
  show_message
  USE_CURRENT_KERNEL=$(get_confirmation n "Do you want to proceed with current kernel")
  if [ "$USE_CURRENT_KERNEL" == "no" ]; then
    exit 1
  fi
fi

# ---------------------- ZFS INSTALL ----------------------

if [ ! "$WITH_ZFS" ] && [ ! "$GITLAB_CI" ]; then
  add_message "Would you prefer to include ZFS?" 
  add_message "ZFS is supported in the shared_fs_disk/HA role. If you prefer to use ZFS there, please confirm below."
  show_message
  WITH_ZFS=$(get_confirmation y "Do you want to install ZFS")
fi
store_config 'WITH_ZFS' $WITH_ZFS

if [ "$WITH_ZFS" == "yes" ] || [ "$GITLAB_CI" ]; then
  ARCH=$(uname -m)
  if [ "$ARCH" == "aarch64" ]; then
    add_message "Automated ZFS support for ARM is limited. To have ZFS support for ARM based systems, please follow the below steps:"
    add_message "- have CRB repo installed and available if applicable"
    add_message "- dnf install -y kernel-devel kernel-headers dkms libtirpc-devel"
    add_message "- dnf install -y libblkid-devel libuuid-devel zlib-devel autoconf automake libtool"
    add_message "- git clone https://github.com/openzfs/zfs.git"
    add_message "- cd zfs"
    add_message "- sh autogen.sh"
    add_message "- ./configure"
    add_message "- make -s -j8"
    add_message "- make install"
    show_message
  else
    if [ ! "$IS_AIRGAP" ]; then
      yes y | dnf -y install https://zfsonlinux.org/epel/zfs-release-2-8$(rpm --eval "%{dist}").noarch.rpm
    fi
    yes y | dnf -y install zfs zfs-dkms
    echo "zfs" >> /etc/modules-load.d/zfs.conf
    modprobe zfs
  fi
fi

# ---------------------- MISC TASKS -----------------------

if [ ! -f site/hosts ]; then
  add_message "Please modify the site/hosts.example and save it as site/hosts"  
else
  if ! grep -q "^$(hostname -s)\s*" site/hosts; then
    add_message "Please note the hostnames are not matching (see site/hosts)."
  fi
fi
if [ ! -f site/group_vars/all.yml ]; then
    add_message "Please modify the site/group_vars/all.yml.example and save it as site/group_vars/all.yml"
else
  for HOST_NR in 1 2 3 4; do
    if grep -q "^trix_ctrl${HOST_NR}_hostname:\s*$(hostname -s)\s*$" site/group_vars/all.yml; then
      HOST_CHKOK=1
      break
    fi
  done
  if [ ! "$HOST_CHKOK" ]; then
    add_message "Please note the hostnames are not matching (see site/group_vars/all.yml)."
  fi
fi
add_message "Please configure the network before starting Ansible"

touch /etc/trinity/prepare.done
show_message


