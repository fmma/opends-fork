#!/bin/bash
# SPDX-License-Identifier: BSD-3-Clause
# Run a command with OPENDS_HOMI_MNT at a file system on a loop device, which
# is on no drive the homi group holds. Once at an XFS file system and once at
# an ext4 one, whose id xal does not tell. Fail unless the driver refused each
# mount for its reason.
set -u

if [ $# -lt 1 ]; then
	echo "usage: foreign_mount.sh COMMAND [ARG...]" >&2
	exit 1
fi

img=$(mktemp) || exit 1
mnt=$(mktemp -d) || exit 1
log=$(mktemp) || exit 1
cleanup() {
	umount "$mnt" 2>/dev/null
	rmdir "$mnt"
	rm -f "$img" "$log"
}
trap cleanup EXIT

# refused MKFS REASON COMMAND [ARG...]
refused() {
	local mkfs=$1 reason=$2 rc
	shift 2

	# an image without the file system of the pass before
	: > "$img" && truncate -s 512M "$img" || return 1
	$mkfs "$img" || return 1
	mount -o loop "$img" "$mnt" || return 1
	OPENDS_HOMI_MNT="$mnt" "$@" 2> "$log"
	rc=$?
	umount "$mnt"
	cat "$log" >&2
	if ! grep -q "$reason" "$log"; then
		echo "error: the mount check did not refuse $mnt ($mkfs)" >&2
		return 1
	fi
	return $rc
}

refused "mkfs.xfs -q" "is not the one on" "$@" || exit 1
refused "mkfs.ext4 -q -F" "is not XFS" "$@"
