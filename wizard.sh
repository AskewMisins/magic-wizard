#!/usr/bin/env bash
# Sets up your own home server. Start it as your normal user:   ./wizard.sh
#   ./wizard.sh --terminal    questions in this window instead of in the browser
#   ./wizard.sh --help        everything else
# Everything you type stays on this computer.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
if [ "$(uname -s)" != Linux ]; then echo "This wizard is for Linux (Ubuntu or Debian)."; exit 1; fi
if ! command -v python3 >/dev/null || ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
  echo "The wizard needs Python 3.10 or newer. On Ubuntu and Debian:  sudo apt install python3"; exit 1
fi
export PYTHONDONTWRITEBYTECODE=1
exec python3 -m engine "$@"
