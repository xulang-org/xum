#!/usr/bin/env sh
set -eu

REPO="xulang-org/xum"
DEFAULT_VERSION="latest"
VERSION="${XUM_VERSION:-$DEFAULT_VERSION}"
RELEASE_BASE_URL="${XUM_RELEASE_BASE_URL:-https://github.com/${REPO}/releases}"
RELEASE_BASE_URL="${RELEASE_BASE_URL%/}"
INSTALL_DIR="${XUM_INSTALL_DIR:-$HOME/.local/share/xum}"
BIN_DIR="${XUM_BIN_DIR:-$HOME/.local/bin}"

OS="$(uname -s)"
ARCH="$(uname -m)"

case "$OS" in
  Darwin) OS_TAG="macos" ;;
  Linux)  OS_TAG="linux" ;;
  *)
    echo "Unsupported OS: $OS (Windows users: download the .zip from https://github.com/$REPO/releases)" >&2
    exit 1
    ;;
esac

case "$ARCH" in
  arm64|aarch64) ARCH_TAG="arm64" ;;
  x86_64|amd64)  ARCH_TAG="x64" ;;
  *)
    echo "Unsupported architecture: $ARCH" >&2
    exit 1
    ;;
esac

TARGET="${OS_TAG}-${ARCH_TAG}"

if [ "$VERSION" = "latest" ]; then
  BASE_URL="${RELEASE_BASE_URL}/latest/download"
  ASSET="xum-${TARGET}.tar.gz"
else
  case "$VERSION" in
    v*) TAG="$VERSION" ;;
    *)  TAG="v$VERSION" ;;
  esac
  BASE_URL="${RELEASE_BASE_URL}/download/${TAG}"
  ASSET="xum-${TAG}-${TARGET}.tar.gz"
fi

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/xum-install.XXXXXX")"
STAGE_DIR=""
BACKUP_DIR=""
WRAPPER_STAGE=""
WRAPPER_BAK=""
SWAPPED_DIR=0
SWAPPED_WRAPPER=0
HAS_OLD_WRAPPER=0

cleanup() {
  rm -rf "$TMP_DIR"
  if [ -n "$STAGE_DIR" ] && [ -d "$STAGE_DIR" ]; then
    rm -rf "$STAGE_DIR"
  fi
  if [ -n "$WRAPPER_STAGE" ]; then
    rm -f "$WRAPPER_STAGE"
  fi
  if [ -n "$WRAPPER_BAK" ]; then
    rm -f "$WRAPPER_BAK"
  fi
}

rollback() {
  if [ "$SWAPPED_WRAPPER" -eq 1 ]; then
    if [ "$HAS_OLD_WRAPPER" -eq 1 ] && [ -n "$WRAPPER_BAK" ] && [ -e "$WRAPPER_BAK" ]; then
      mv -f "$WRAPPER_BAK" "${BIN_DIR}/xum" || true
    else
      rm -f "${BIN_DIR}/xum" || true
    fi
  fi
  if [ "$SWAPPED_DIR" -eq 1 ]; then
    rm -rf "$INSTALL_DIR" || true
    if [ -n "$BACKUP_DIR" ] && [ -d "$BACKUP_DIR" ]; then
      mv "$BACKUP_DIR" "$INSTALL_DIR" || true
    fi
  fi
}

trap 'cleanup' EXIT
trap 'rollback; exit 130' INT TERM

echo "Downloading ${ASSET} from ${BASE_URL}..."
curl -fsSL "${BASE_URL}/${ASSET}" -o "${TMP_DIR}/${ASSET}"
curl -fsSL "${BASE_URL}/SHA256SUMS" -o "${TMP_DIR}/SHA256SUMS"

MATCH_COUNT="$(awk -v name="$ASSET" '
  {
    gsub(/\r$/, "")
    f = $2
    sub(/^\*/, "", f)
    if (f == name) c++
  }
  END { print c + 0 }
' "${TMP_DIR}/SHA256SUMS")"
if [ "$MATCH_COUNT" -eq 0 ]; then
  echo "SHA256SUMS is missing checksum entry for ${ASSET}" >&2
  exit 1
fi
if [ "$MATCH_COUNT" -gt 1 ]; then
  echo "SHA256SUMS contains duplicate entries (${MATCH_COUNT}) for ${ASSET}" >&2
  exit 1
fi

EXPECTED_SHA="$(awk -v name="$ASSET" '
  {
    gsub(/\r$/, "")
    f = $2
    sub(/^\*/, "", f)
    if (f == name) { print tolower($1); exit }
  }
' "${TMP_DIR}/SHA256SUMS")"
if [ -z "$EXPECTED_SHA" ] || [ "${#EXPECTED_SHA}" -ne 64 ] || [ -n "$(printf '%s' "$EXPECTED_SHA" | tr -d '0-9a-f')" ]; then
  echo "Invalid SHA-256 digest in SHA256SUMS for ${ASSET}: ${EXPECTED_SHA}" >&2
  exit 1
fi

if command -v sha256sum >/dev/null 2>&1; then
  ACTUAL_SHA="$(sha256sum "${TMP_DIR}/${ASSET}" | awk '{print tolower($1)}')"
elif command -v shasum >/dev/null 2>&1; then
  ACTUAL_SHA="$(shasum -a 256 "${TMP_DIR}/${ASSET}" | awk '{print tolower($1)}')"
elif command -v openssl >/dev/null 2>&1; then
  ACTUAL_SHA="$(openssl dgst -sha256 "${TMP_DIR}/${ASSET}" | awk '{print tolower($NF)}')"
else
  echo "No SHA-256 verification tool found (requires sha256sum, shasum, or openssl)" >&2
  exit 1
fi

if [ "$ACTUAL_SHA" != "$EXPECTED_SHA" ]; then
  echo "SHA-256 checksum mismatch for ${ASSET}!" >&2
  echo "  expected: ${EXPECTED_SHA}" >&2
  echo "  actual:   ${ACTUAL_SHA}" >&2
  exit 1
fi

mkdir -p "${TMP_DIR}/extract"
tar -xzf "${TMP_DIR}/${ASSET}" -C "${TMP_DIR}/extract"
BUNDLE_DIR="$(find "${TMP_DIR}/extract" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
if [ -z "$BUNDLE_DIR" ] || [ ! -f "${BUNDLE_DIR}/xum" ] || [ ! -d "${BUNDLE_DIR}/native" ]; then
  echo "Unexpected archive layout in ${ASSET}" >&2
  exit 1
fi

INSTALL_PARENT="$(dirname "$INSTALL_DIR")"
mkdir -p "$INSTALL_PARENT" "$BIN_DIR"
STAGE_DIR="$(mktemp -d "${INSTALL_PARENT}/.xum-stage.XXXXXX")"
cp -R "${BUNDLE_DIR}/." "$STAGE_DIR/"
chmod +x "${STAGE_DIR}/xum"

if ! STAGED_VER="$("${STAGE_DIR}/xum" --version 2>/dev/null)"; then
  echo "Staged xum binary failed verification; keeping existing installation untouched" >&2
  exit 1
fi
if [ "$VERSION" != "latest" ]; then
  EXP_VER="${TAG#v}"
  case "$STAGED_VER" in
    *"xum ${EXP_VER}"*) ;;
    *)
      echo "Staged binary version mismatch (expected xum ${EXP_VER}, got: ${STAGED_VER})" >&2
      exit 1
      ;;
  esac
fi

WRAPPER_STAGE="${BIN_DIR}/.xum-wrapper.$$"
WRAPPER_BAK="${BIN_DIR}/.xum-wrapper-bak.$$"
cat > "$WRAPPER_STAGE" <<EOF
#!/usr/bin/env sh
exec "${INSTALL_DIR}/xum" "\$@"
EOF
chmod +x "$WRAPPER_STAGE"

if [ -d "$INSTALL_DIR" ]; then
  BACKUP_DIR="${INSTALL_PARENT}/.xum-backup.$$"
  rm -rf "$BACKUP_DIR"
  mv "$INSTALL_DIR" "$BACKUP_DIR"
fi
if ! mv "$STAGE_DIR" "$INSTALL_DIR"; then
  SWAPPED_DIR=1
  rollback
  echo "Failed to swap staged installation into ${INSTALL_DIR}" >&2
  exit 1
fi
SWAPPED_DIR=1
STAGE_DIR=""

if [ -e "${BIN_DIR}/xum" ] || [ -L "${BIN_DIR}/xum" ]; then
  HAS_OLD_WRAPPER=1
  mv -f "${BIN_DIR}/xum" "$WRAPPER_BAK"
fi
if ! mv -f "$WRAPPER_STAGE" "${BIN_DIR}/xum"; then
  SWAPPED_WRAPPER=1
  rollback
  echo "Failed to update wrapper at ${BIN_DIR}/xum" >&2
  exit 1
fi
SWAPPED_WRAPPER=1

if ! INSTALLED_VER="$("${BIN_DIR}/xum" --version 2>/dev/null)"; then
  rollback
  echo "Installed binary verification failed; restored previous installation" >&2
  exit 1
fi

if [ -n "$BACKUP_DIR" ] && [ -d "$BACKUP_DIR" ]; then
  rm -rf "$BACKUP_DIR"
fi
rm -f "$WRAPPER_BAK"

echo "Installed: ${INSTALLED_VER}"
case ":${PATH}:" in
  *":${BIN_DIR}:"*) ;;
  *)
    echo "Note: add ${BIN_DIR} to your PATH:"
    echo "  export PATH=\"${BIN_DIR}:\$PATH\""
    ;;
esac
