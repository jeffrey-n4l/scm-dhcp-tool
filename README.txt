SCM DHCP RESERVATIONS - QUICK GUIDE

###This script reads reservations from a CSV file then adds them into SCM's Reservations Lists. 

###The script does not click Push Config. Saving the DHCP server and pushing its configuration are separate steps in SCM.

###Install Python 3.10 or newer and Google Chrome separately. "requirements.txt" lists these prerequisites.

###In Terminal, open the tool's folder (the one containing README.txt and the src folder), then run these commands once:

  python3 -m venv "$HOME/Library/Application Support/StrataDHCP/venv"
  source "$HOME/Library/Application Support/StrataDHCP/venv/bin/activate"
  python -m pip install -r requirements.txt

###The script keeps its own Chrome profile (your Strata sign-in) in
###~/Library/Application Support/StrataDHCP/chrome-profile, outside iCloud Drive.
###Never put that profile in iCloud: syncing it corrupts it and uploads login cookies.

###EASIER: double-click "Start DHCP GUI.command" to use the window version instead of Terminal.
###It does the same steps below, with buttons in place of the Terminal prompts.
###The Python environment lives in ~/Library/Application Support/StrataDHCP/venv, outside iCloud
###(iCloud offloads files and makes Playwright hang). Activate it again as shown in step 2 below.
###The GUI launcher creates this environment automatically on first use.


ON WINDOWS

###Install Python 3.10 or newer from python.org (tick "Add python.exe to PATH") and Google Chrome.
###EASIEST: double-click "Start DHCP GUI.bat". The first time, it creates the Python environment in
###%USERPROFILE%\StrataDHCP\venv (outside OneDrive and AppData) and installs Playwright, then opens the window.
###The script's Chrome profile lives in %USERPROFILE%\StrataDHCP\chrome-profile. Never move it into OneDrive.

###To use Command Prompt instead of the window, open the tool's folder (the one containing README.txt)
###(type "cmd" in File Explorer's address bar and press Enter), then run once:

  python -m venv "%USERPROFILE%\StrataDHCP\venv"
  "%USERPROFILE%\StrataDHCP\venv\Scripts\activate"
  python -m pip install -r requirements.txt

###In later Command Prompt windows, activate it again with the second line above, then follow
###steps 3 to 6 below. Use your CSV's Windows path, e.g. python src\strata_dhcp.py %USERPROFILE%\Downloads\dhcp-reservations.csv
###(You can drag the CSV from File Explorer into Command Prompt to fill in its path.)


1. PREPARE THE CSV

Your CSV needs these exact column names:

IPAddress,MacAddress,Description

###Put one reservation on each line. Description can be empty, but keep the Description column heading.
###The script rejects invalid addresses and duplicate IPs or MACs.
###You can keep a different CSV for each school. The file can be anywhere on your Mac. 
###The examples below uses ~/Downloads/dhcp-reservations.csv.


2. OPEN TERMINAL IN THE SCRIPT FOLDER

In Finder, locate the tool's folder (the one containing README.txt and the src folder). Open Terminal, type "cd " (including the space), drag that folder into Terminal, and press Return.

Then run:

  source "$HOME/Library/Application Support/StrataDHCP/venv/bin/activate"

###You only need to activate the environment once per Terminal window.
###It makes the installed Python packages available to the script. 
###If Terminal says the venv is missing, see "Setting up on another Mac" below.


3. CHECK THE CSV FIRST

Run:
  python src/strata_dhcp.py <file path of CSV> --validate-csv

i.e:
  python src/strata_dhcp.py ~/Downloads/dhcp-reservations.csv --validate-csv

###This checks the file only. It does not open Chrome yet. 
###The output should say how many unique reservations were validated.
###If your CSV is somewhere else, type "python src/strata_dhcp.py " (including the space), drag the CSV from Finder into Terminal, then type " --validate-csv". Finder fills in the full file path for you.


4. COPY THE CORRECT SCHOOL LINK FROM STRATA

In SCM, select the school and go to its DHCP Server list.

  Existing DHCP server: Click the server's interface name to open its editor, then copy the full URL.

  i.e. https://stratacloudmanager.paloaltonetworks.com/manage/device-settings/dhcp/dhcpServer/%24LAG_LAN_SWPROV.431?container=Example+School&containerType=container

  No DHCP server yet: Add new DHCP Server, then copy the full URL. It ends in /@add before the ?container=... part.

  i.e. https://stratacloudmanager.paloaltonetworks.com/manage/device-settings/dhcp/dhcpServer/@add?container=Example+School&containerType=container

5. RUN THE IMPORT

Run:
  python src/strata_dhcp.py <file path of CSV>

i.e:
  python src/strata_dhcp.py ~/Downloads/dhcp-reservations.csv

###Paste the school's URL when Terminal asks for it. 
###The script opens a separate chrome window. Sign in there if asked, and complete MFA yourself. 
###When you can see "Reserved Lists" and no cell is being edited, return to Terminal and press Enter. 
###Leave the script's Chrome window alone while it checks and enters reservations. 
###It checks existing IPs and MACs first, skips exact matches, and stops if a different reservation already uses an IP or MAC.


6. FINISH ACCORDING TO THE PAGE YOU OPENED

If you edited an EXISTING DHCP SERVER:

  After the script checks each entered row, Terminal asks you to type SAVE. Type
  SAVE in capitals and press Enter to let the script save. It then reopens
  the server and checks that the reservations were stored. If you do not type
  SAVE, the rows remain unsaved; finish or discard them in Chrome.

If you used ADD DHCP SERVER (a URL containing /@add):

  The script checks each row as it adds the reservations, then pauses. In Chrome,
  choose the Interface Name and complete any other required DHCP settings.
  Click Save yourself. Reopen the newly created server's editor, then press
  Enter in Terminal. The script checks the saved reservations. The script
  cannot choose an interface or save a new server for you.

###Look for a SUCCESS message in Terminal. That means the saved reservations were
rechecked. 


!!!!! IF SOMETHING GOES WRONG !!!!!

The script stops rather than guessing where to type. If it has begun adding rows, the Chrome window may contain unsaved or partially entered data. Keep Terminal and that Chrome window open until you have inspected the form and saved or discarded the changes. The run log (below) records where it stopped.


RUN LOGS

Every run that opens Chrome writes a log beside the script, including your answers
to its prompts and what was added, skipped or in conflict:

  logs/<date>_<time>_<school>.log

In the GUI, "Run logs" opens that folder. Delete old logs whenever you like.





