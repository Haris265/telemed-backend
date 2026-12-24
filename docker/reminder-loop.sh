#!/bin/sh
# Daily jobs in Asia/Karachi:
#   00:05–00:09  auto-cancel expired (date passed) UPCOMING appointments
#   08:00–08:04  follow-up WhatsApp reminders
set -e
export TZ="${TZ:-Asia/Karachi}"

echo "daily jobs loop started (TZ=$TZ)"
while true; do
  H=$(date +%H)
  M=$(date +%M)
  # Window: 00:05–00:09 local
  if [ "$H" = "00" ] && [ "$M" -ge 5 ] && [ "$M" -lt 10 ]; then
    echo "$(date -Iseconds) running auto_cancel_expired_appointments"
    python manage.py auto_cancel_expired_appointments || true
    sleep 300
  fi
  # Window: 08:00–08:04 local
  if [ "$H" = "08" ] && [ "$M" -lt 5 ]; then
    echo "$(date -Iseconds) running send_follow_up_reminders"
    python manage.py send_follow_up_reminders || true
    echo "$(date -Iseconds) running send_doctor_notifications"
    python manage.py send_doctor_notifications || true
    sleep 300
  fi
  sleep 60
done
