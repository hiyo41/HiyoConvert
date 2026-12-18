#!/usr/bin/env bash
# No `set -e`: the error branches below are part of the recovery logic, and
# errexit would exit before they could run.
#
# HiyoConvert setup for Linux and macOS.

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

echo ""
echo " ==============================="
echo "   HIYOCONVERT - Auto Setup"
echo "   Batch Audio Converter"
echo " ==============================="
echo ""

# ------------------------------------------------------------
# Detect OS
# ------------------------------------------------------------
OS="$(uname -s)"
ARCH="$(uname -m)"

case "$OS" in
    Linux*)   IS_LINUX=1 ;;
    Darwin*)  IS_MAC=1   ;;
    *)        echo " [!] Unsupported OS: $OS"; exit 1 ;;
esac

# ------------------------------------------------------------
# Detect package manager
# ------------------------------------------------------------
PKG=""
if command -v apt &>/dev/null; then
    PKG="apt"
elif command -v dnf &>/dev/null; then
    PKG="dnf"
elif command -v yum &>/dev/null; then
    PKG="yum"
elif command -v zypper &>/dev/null; then
    PKG="zypper"
elif command -v pacman &>/dev/null; then
    PKG="pacman"
elif command -v apk &>/dev/null; then
    PKG="apk"
fi

# Install every package name given. Callers pass several names
# (python3 python3-pip python3-venv) and the old version silently installed
# only the first one.
pkg_install() {
    [ "$#" -gt 0 ] || return 1
    [ -n "$PKG" ] || return 1
    case "$PKG" in
        apt)    sudo apt-get update -qq && sudo apt-get install -y "$@" ;;
        dnf)    sudo dnf install -y "$@" ;;
        yum)    sudo yum install -y "$@" ;;
        zypper) sudo zypper install -y "$@" ;;
        pacman) sudo pacman -S --noconfirm "$@" ;;
        apk)    sudo apk add "$@" ;;
        *)      return 1 ;;
    esac
}

# ------------------------------------------------------------
# Check / Install Python 3
# ------------------------------------------------------------
PYTHON=""
for cmd in python3 python; do
    if command -v "$cmd" &>/dev/null; then
        PYTHON="$cmd"
        break
    fi
done

if [ -z "$PYTHON" ]; then
    echo " [..] Python not found - installing..."
    if [ -n "$IS_LINUX" ] && [ -n "$PKG" ]; then
        pkg_install python3 python3-pip python3-venv 2>/dev/null || pkg_install python3
    elif [ -n "$IS_MAC" ]; then
        if command -v brew &>/dev/null; then
            brew install python@3.14 || brew install python
        else
            echo " [!] Install Homebrew first: https://brew.sh"
            echo "     Or run: xcode-select --install"
            exit 1
        fi
    fi
    for cmd in python3 python; do
        if command -v "$cmd" &>/dev/null; then
            PYTHON="$cmd"
            break
        fi
    done
fi

if [ -z "$PYTHON" ]; then
    echo " [!] Python installation failed. Install manually: https://python.org"
    exit 1
fi

echo " [OK] Python: $($PYTHON --version 2>&1)"
if ! $PYTHON -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
    echo " [!] Python 3.11 or newer is required."
    exit 1
fi

# ------------------------------------------------------------
# Check / Install pip
# ------------------------------------------------------------
if ! $PYTHON -m pip --version &>/dev/null; then
    echo " [..] pip not found - installing..."
    if [ -n "$IS_LINUX" ] && [ -n "$PKG" ]; then
        pkg_install python3-pip python3-venv 2>/dev/null || pkg_install python3-pip
    fi
    if ! $PYTHON -m pip --version &>/dev/null; then
        if command -v curl &>/dev/null; then
            TMP_PIP="$(mktemp)"
            # -f: an HTTP error page is not a Python script.
            if curl -fsSL https://bootstrap.pypa.io/get-pip.py -o "$TMP_PIP"; then
                $PYTHON "$TMP_PIP" || true
            fi
            rm -f "$TMP_PIP"
        elif command -v wget &>/dev/null; then
            TMP_PIP="$(mktemp)"
            if wget -qO "$TMP_PIP" https://bootstrap.pypa.io/get-pip.py; then
                $PYTHON "$TMP_PIP" || true
            fi
            rm -f "$TMP_PIP"
        else
            echo " [!] Neither curl nor wget is available to bootstrap pip."
        fi
    fi
fi

# ------------------------------------------------------------
# Check / Install ffmpeg
# ------------------------------------------------------------
if ! command -v ffmpeg &>/dev/null; then
    echo " [..] ffmpeg not found - installing..."
    INSTALLED=0

    if [ -n "$IS_LINUX" ] && [ -n "$PKG" ]; then
        case "$PKG" in
            apt)
                # ffmpeg may be in deb-multimedia or standard repos
                sudo apt-get update -qq && sudo apt-get install -y ffmpeg 2>/dev/null || {
                    # Try snap as fallback
                    command -v snap &>/dev/null && sudo snap install ffmpeg 2>/dev/null
                }
                ;;
            dnf)
                sudo dnf install -y ffmpeg 2>/dev/null || {
                    # RPM Fusion is needed on RHEL/Fedora. Fedora has no
                    # %rhel macro, which used to produce a literal "%rhel" URL.
                    if [ -f /etc/fedora-release ]; then
                        REL="$(rpm -E %fedora)"
                        RPMF_URL="https://download1.rpmfusion.org/free/fedora/rpmfusion-free-release-${REL}.noarch.rpm"
                    else
                        REL="$(rpm -E %rhel)"
                        RPMF_URL="https://download1.rpmfusion.org/free/el/rpmfusion-free-release-${REL}.noarch.rpm"
                    fi
                    sudo dnf install -y "$RPMF_URL" 2>/dev/null
                    sudo dnf install -y ffmpeg
                }
                ;;
            pacman)
                sudo pacman -S --noconfirm ffmpeg
                ;;
            *)  pkg_install ffmpeg ;;
        esac
    elif [ -n "$IS_MAC" ]; then
        if command -v brew &>/dev/null; then
            brew install ffmpeg
        else
            echo " [!] Install ffmpeg manually: brew install ffmpeg"
            exit 1
        fi
    fi

    if command -v ffmpeg &>/dev/null; then
        INSTALLED=1
    fi

    if [ "$INSTALLED" -eq 0 ]; then
        echo " [!] ffmpeg installation failed."
        echo "     Install manually:"
        echo "       Linux:  sudo apt install ffmpeg"
        echo "       macOS:  brew install ffmpeg"
        exit 1
    fi
fi
echo " [OK] ffmpeg: $(ffmpeg -version 2>&1 | head -1)"

# ------------------------------------------------------------
# Install Python packages (inside a venv when possible)
# ------------------------------------------------------------
echo " [..] Installing Python packages..."
VENV_DIR="$SCRIPT_DIR/.venv"
if ! $PYTHON -m venv "$VENV_DIR" 2>/dev/null; then
    # Debian/Ubuntu put venv in a separate package.
    if [ -n "$IS_LINUX" ] && [ -n "$PKG" ]; then
        pkg_install python3-venv 2>/dev/null || true
    fi
    $PYTHON -m venv "$VENV_DIR" 2>/dev/null || true
fi

if [ -x "$VENV_DIR/bin/python" ]; then
    PIP_PY="$VENV_DIR/bin/python"
else
    # No venv: system pip may refuse with externally-managed-environment.
    PIP_PY="$PYTHON"
fi

if ! "$PIP_PY" -m pip install -r requirements.txt --quiet; then
    echo " [..] Retrying with --user..."
    if ! "$PIP_PY" -m pip install --user -r requirements.txt --quiet; then
        echo " [!] pip install failed."
        echo "     Try manually:"
        echo "       $PYTHON -m venv .venv && .venv/bin/pip install -r requirements.txt"
        exit 1
    fi
fi
echo " [OK] Packages installed"

# ------------------------------------------------------------
# Make scripts executable
# ------------------------------------------------------------
chmod +x hiyo-convert.py convert.sh 2>/dev/null || true

# ------------------------------------------------------------
# Done
# ------------------------------------------------------------
echo ""
echo " ==============================="
echo "   Setup complete!"
echo ""
echo "   Quick start:"
echo "     Double-click  convert.sh"
echo "     Or run:       \"$PIP_PY\" hiyo-convert.py"
echo "     Or with path: \"$PIP_PY\" hiyo-convert.py ~/Music"
echo " ==============================="
echo ""
