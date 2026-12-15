# Start the site's server. It runs inside Ubuntu (WSL); open http://127.0.0.1:8000 in the browser.
# Stop it with Ctrl+C.
wsl.exe -d Ubuntu -- bash -c "source ~/venvs/cbt/bin/activate && cd /mnt/c/Users/dinar/Projects/cbt-persona-robot && exec python -m uvicorn server.main:app --host 127.0.0.1 --port 8000"
