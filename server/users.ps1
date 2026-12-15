# Team accounts, from a PowerShell window in the repository folder:
#
#   .\server\users.ps1 list
#   .\server\users.ps1 add sudenaz "Sudenaz Sahan" TEAM     (short name, shown name, role: TEAM, ADMIN or RATER)
#   .\server\users.ps1 reset <personal code>        (the person chooses a new password at the next login)
#
# It runs server/users.py inside Ubuntu (WSL), with the Python of the environment ~/venvs/cbt.
# "-e" starts Python directly, without a shell in between, so a name with a space or
# an apostrophe arrives exactly as it was typed.
$repository = Split-Path $PSScriptRoot -Parent
wsl.exe -d Ubuntu --cd $repository -e /home/dinar/venvs/cbt/bin/python -m server.users @args
