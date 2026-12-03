#!/bin/zsh
# Double-click in Finder to open the Strata DHCP GUI.
# Python packages live outside iCloud Drive so iCloud cannot offload them.
cd "${0:A:h}" || exit 1
VENV="$HOME/Library/Application Support/StrataDHCP/venv"
if [ ! -x "$VENV/bin/python" ]; then
  echo "First-time setup: installing Playwright into $VENV ..."
  python3 -m venv "$VENV" && "$VENV/bin/python" -m pip install -r requirements.txt || {
    read -k1 "?Setup failed. Press any key to close."; exit 1; }
fi
exec "$VENV/bin/python" src/strata_dhcp_gui.py
