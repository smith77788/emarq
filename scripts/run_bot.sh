#!/bin/bash
# Bot watchdog — restarts the bot automatically on crash
cd /home/user/emarq

while true; do
    echo "[$(date)] Starting bot..."
    python -m app.bot.main >> /tmp/bot.log 2>&1
    EXIT_CODE=$?
    echo "[$(date)] Bot exited with code $EXIT_CODE. Restarting in 3 seconds..."
    sleep 3
done
