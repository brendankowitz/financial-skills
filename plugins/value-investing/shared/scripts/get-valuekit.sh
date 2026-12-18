#!/usr/bin/env bash
# get-valuekit.sh - make a `vk` launcher for valuekit and print its path.
#
#   VK="$(bash get-valuekit.sh)" && "$VK" version
#
# Order: an existing working launcher; the prebuilt self-contained binary from GitHub Releases (checked against
# SHA256SUMS); `dotnet run valuekit.cs` when a .NET 10 SDK is installed. Prints the launcher path on stdout and
# exits 0, or prints "none" and exits 1 (the skills then fall back to manual mode).
#
# Environment:
#   VALUEKIT_HOME         kit folder (default ./value-work/.kit); the launcher goes in $VALUEKIT_HOME/bin/vk
#   VALUEKIT_RELEASE_URL  release download base (default .../releases/latest/download)
#   VALUEKIT_NO_DOWNLOAD  set to 1 to skip the download and use dotnet only
set -u

KIT="${VALUEKIT_HOME:-$PWD/value-work/.kit}"
BIN="$KIT/bin"
VK="$BIN/vk"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RELEASE_URL="${VALUEKIT_RELEASE_URL:-https://github.com/brendankowitz/financial-skills/releases/latest/download}"
log() { echo "get-valuekit: $*" >&2; }

works() { "$1" version >/dev/null 2>&1; }

write_launcher() { # $1 = command line the launcher should exec
  mkdir -p "$BIN"
  printf '#!/usr/bin/env bash\nexec %s "$@"\n' "$1" > "$VK"
  chmod +x "$VK"
}

if [ -x "$VK" ] && works "$VK"; then echo "$VK"; exit 0; fi

rid() {
  local os arch libc=""
  case "$(uname -s)" in
    Linux) os=linux; if [ -f /etc/alpine-release ] || (ldd --version 2>&1 | grep -qi musl); then libc="-musl"; fi ;;
    Darwin) os=osx ;;
    MINGW*|MSYS*|CYGWIN*) os=win ;;
    *) return 1 ;;
  esac
  case "$(uname -m)" in
    x86_64|amd64) arch=x64 ;;
    arm64|aarch64) arch=arm64 ;;
    *) return 1 ;;
  esac
  echo "${os}${libc}-${arch}"
}

fetch() { # url dest
  if command -v curl >/dev/null 2>&1; then curl -fsSL --retry 2 -o "$2" "$1"
  elif command -v wget >/dev/null 2>&1; then wget -q -O "$2" "$1"
  else return 1; fi
}

sha256() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1
  elif command -v shasum >/dev/null 2>&1; then shasum -a 256 "$1" | cut -d' ' -f1
  else return 1; fi
}

download() {
  local r asset tmp sums want got
  r="$(rid)" || { log "unsupported platform $(uname -s)/$(uname -m)"; return 1; }
  asset="valuekit-$r"; [ "${r#win}" != "$r" ] && asset="$asset.exe"
  tmp="$(mktemp -d)" || return 1
  if ! fetch "$RELEASE_URL/$asset" "$tmp/$asset"; then log "download of $asset failed (no release yet, or github.com blocked)"; rm -rf "$tmp"; return 1; fi
  if ! fetch "$RELEASE_URL/SHA256SUMS" "$tmp/SHA256SUMS"; then log "SHA256SUMS download failed"; rm -rf "$tmp"; return 1; fi
  want="$(awk -v a="$asset" '$2==a || $2=="*"a {print $1}' "$tmp/SHA256SUMS")"
  got="$(sha256 "$tmp/$asset")" || { log "no sha256sum or shasum to verify the download"; rm -rf "$tmp"; return 1; }
  if [ -z "$want" ] || [ "$want" != "$got" ]; then log "checksum mismatch for $asset - not using it"; rm -rf "$tmp"; return 1; fi
  mkdir -p "$BIN"
  mv "$tmp/$asset" "$BIN/$asset"; rm -rf "$tmp"
  chmod +x "$BIN/$asset"
  if ! works "$BIN/$asset"; then log "$asset does not run here"; return 1; fi
  write_launcher "\"$BIN/$asset\""
  log "using release binary $asset"
}

has_dotnet10() { command -v dotnet >/dev/null 2>&1 && dotnet --list-sdks 2>/dev/null | grep -Eq '^(1[0-9]|[2-9][0-9])\.'; }

if [ "${VALUEKIT_NO_DOWNLOAD:-0}" != "1" ] && download && works "$VK"; then echo "$VK"; exit 0; fi

if has_dotnet10 && [ -f "$SCRIPT_DIR/valuekit.cs" ]; then
  write_launcher "env DOTNET_CLI_TELEMETRY_OPTOUT=1 DOTNET_NOLOGO=1 dotnet run \"$SCRIPT_DIR/valuekit.cs\" --"
  if works "$VK"; then log "using dotnet run (.NET SDK found)"; echo "$VK"; exit 0; fi
fi

log "no valuekit available: no release binary for this platform and no .NET 10 SDK - use manual mode"
rm -f "$VK"
echo none
exit 1
