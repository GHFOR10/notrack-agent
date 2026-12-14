#!/data/data/com.termux/files/usr/bin/bash
# NoTrack Agent — نصب در Termux
# استفاده: curl -fsSL https://raw.githubusercontent.com/GHFOR10/notrack-agent/main/install.sh | bash
set -e

echo "=== نصب ایجنت NoTrack ==="
pkg update -y
pkg install -y python git curl
pip install --upgrade requests

DIR="$HOME/notrack-agent"
if [ -d "$DIR/.git" ]; then
  echo "به‌روزرسانی نسخه‌ی قبلی..."
  cd "$DIR" && git pull
elif [ -f "$DIR/agent.py" ]; then
  echo "پوشه‌ی $DIR از قبل هست؛ همان را نگه می‌دارم."
  cd "$DIR"
else
  git clone https://github.com/GHFOR10/notrack-agent.git "$DIR"
  cd "$DIR"
fi

if [ ! -f .env ]; then
  echo ""
  echo "حالا سه مقدار لازم است (از صفحه‌کلید گوشی وارد کن):"
  printf "1) کلید NoTrack (از notrack.ai/api-keys): "
  read -r NOTRACK_API_KEY </dev/tty
  printf "2) توکن ربات تلگرام (از BotFather): "
  read -r TELEGRAM_BOT_TOKEN </dev/tty
  printf "3) آیدی عددی تلگرامت (از ربات @userinfobot): "
  read -r OWNER_ID </dev/tty
  cat > .env <<EOF
NOTRACK_API_KEY=$NOTRACK_API_KEY
TELEGRAM_BOT_TOKEN=$TELEGRAM_BOT_TOKEN
OWNER_ID=$OWNER_ID
EOF
  chmod 600 .env
  echo "فایل .env ساخته شد ✅"
else
  echo "فایل .env از قبل هست؛ دست نخورد."
fi

cat > "$HOME/notrack-start.sh" <<'EOF'
#!/data/data/com.termux/files/usr/bin/bash
cd "$HOME/notrack-agent" && python agent.py
EOF
chmod +x "$HOME/notrack-start.sh"

echo ""
echo "=== نصب تمام شد GM ✅ ==="
echo "برای روشن کردن ایجنت این دستور را بزن:"
echo "  bash ~/notrack-start.sh"
echo "بعد در تلگرام به رباتت پیام بده."
echo ""
printf "همین حالا روشنش کنم؟ (y/n): "
read -r ANSWER </dev/tty || ANSWER=n
if [ "$ANSWER" = "y" ] || [ "$ANSWER" = "Y" ]; then
  exec bash "$HOME/notrack-start.sh"
fi
