#!/usr/bin/env sh
set -eu

REPO="xulang-org/xum"
VERSION="${XUM_VERSION:-latest}"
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
  BASE_URL="https://github.com/${REPO}/releases/latest/download"
  ASSET="xum-${TARGET}.tar.gz"
else
  case "$VERSION" in
    v*) TAG="$VERSION" ;;
    *)  TAG="v$VERSION" ;;
  esac
  BASE_URL="https://github.com/${REPO}/releases/download/${TAG}"
  ASSET="xum-${TAG}-${TARGET}.tar.gz"
fi

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/xum-install.XXXXXX")"
trap 'rm -rf "$TMP_DIR"' EXIT INT TERM

echo "Downloading ${ASSET} from ${BASE_URL}..."
curl -fsSL "${BASE_URL}/${ASSET}" -o "${TMP_DIR}/${ASSET}"
curl -fsSL "${BASE_URL}/SHA256SUMS" -o "${TMP_DIR}/SHA256SUMS"

EXPECTED_SHA="$(awk -v name="$ASSET" '$2 == name || $2 == "*" name {print $1; exit}' "${TMP_DIR}/SHA256SUMS")"
if [ -n "$EXPECTED_SHA" ]; then
  if command -v sha256sum >/dev/null 2>&1; then
    ACTUAL_SHA="$(sha256sum "${TMP_DIR}/${ASSET}" | awk '{print $1}')"
  elif command -v shasum >/dev/null 2>&1; then
    ACTUAL_SHA="$(shasum -a 256 "${TMP_DIR}/${ASSET}" | awk '{print $1}')"
  else
    ACTUAL_SHA=""
  fi
  if [ -n "$ACTUAL_SHA" ] && [ "$ACTUAL_SHA" != "$EXPECTED_SHA" ]; then
    echo "SHA-256 checksum mismatch for ${ASSET}!" >&2
    echo "  expected: ${EXPECTED_SHA}" >&2
    echo "  actual:   ${ACTUAL_SHA}" >&2
    exit 1
  fi
fi

mkdir -p "${TMP_DIR}/extract"
tar -xzf "${TMP_DIR}/${ASSET}" -C "${TMP_DIR}/extract"
BUNDLE_DIR="$(find "${TMP_DIR}/extract" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
if [ -z "$BUNDLE_DIR" ] || [ ! -f "${BUNDLE_DIR}/xum" ]; then
  echo "Unexpected archive layout in ${ASSET}" >&2
  exit 1
fi

rm -rf "$INSTALL_DIR"
mkdir -p "$INSTALL_DIR" "$BIN_DIR"
cp -R "${BUNDLE_DIR}/." "$INSTALL_DIR/"
chmod +x "${INSTALL_DIR}/xum"

# Use an exec wrapper so argv[0] resolves to $INSTALL_DIR/xum and locates $INSTALL_DIR/native/*
cat > "${BIN_DIR}/xum" <<EOF
#!/usr/bin/env sh
exec "${INSTALL_DIR}/xum" "\$@"
EOF
chmod +x "${BIN_DIR}/xum"

echo "Installed: $("${BIN_DIR}/xum" --version)"
case ":${PATH}:" in
  *":${BIN_DIR}:"*) ;;
  *)
    echo "Note: add ${BIN_DIR} to your PATH:"
    echo "  export PATH=\"${BIN_DIR}:\$PATH\""
    ;;
esac
