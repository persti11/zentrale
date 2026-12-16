#!/usr/bin/env bash
# Zentrale-Sync auf einem eigenen Server (z. B. Netcup VPS) einrichten.
# Aufruf (als root):  bash install.sh DEINE-DOMAIN.at
# Ergebnis: https://DEINE-DOMAIN.at/zentrale-sync  (diese Adresse in der Zentrale eintragen)
set -euo pipefail
DOMAIN="${1:-}"
SRC="https://raw.githubusercontent.com/persti11/zentrale/main/server/zentrale-sync.py"
APP=/opt/zentrale-sync
PORT=8787
say(){ printf '\n\033[1;32m==> %s\033[0m\n' "$*"; }
warn(){ printf '\n\033[1;33m!!  %s\033[0m\n' "$*"; }

[ "$(id -u)" = 0 ] || { echo "Bitte als root ausführen (sudo bash install.sh DOMAIN)"; exit 1; }
[ -n "$DOMAIN" ] || { echo "Bitte die Domain angeben, z. B.: bash install.sh buddys-hockeyleague.at"; exit 1; }
command -v python3 >/dev/null || { say "Python 3 installieren"; apt-get update -qq && apt-get install -y -qq python3; }

say "Programm installieren nach $APP"
mkdir -p "$APP"
if [ -f "$(dirname "$0")/zentrale-sync.py" ]; then cp "$(dirname "$0")/zentrale-sync.py" "$APP/"; else curl -fsSL "$SRC" -o "$APP/zentrale-sync.py"; fi
chmod 755 "$APP/zentrale-sync.py"

say "Dienst einrichten (startet automatisch, auch nach Neustart)"
cat > /etc/systemd/system/zentrale-sync.service <<EOF
[Unit]
Description=Zentrale-Sync (verschlüsselter Briefkasten der Shop-Zentrale)
After=network.target

[Service]
ExecStart=/usr/bin/python3 $APP/zentrale-sync.py
Environment=ZS_DATA=/var/lib/zentrale-sync ZS_HOST=127.0.0.1 ZS_PORT=$PORT
DynamicUser=yes
StateDirectory=zentrale-sync
StateDirectoryMode=0700
Restart=always
RestartSec=3
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
MemoryMax=300M

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now zentrale-sync >/dev/null; systemctl restart zentrale-sync; sleep 1
sleep 1
curl -fsS "http://127.0.0.1:$PORT/ping" >/dev/null && echo "Dienst läuft." || { warn "Dienst startet nicht – Details: journalctl -u zentrale-sync -n 30"; exit 1; }

LOC_NGINX="    # Zentrale-Sync
    location /zentrale-sync/ {
        proxy_pass http://127.0.0.1:$PORT;
        proxy_set_header Host \$host;
        client_max_body_size 50m;
        proxy_request_buffering off;
        proxy_read_timeout 120s;
    }"

if [ -d /usr/local/psa ]; then
  warn "Plesk erkannt – bitte in Plesk bei der Domain $DOMAIN unter „Apache & nginx-Einstellungen“ → „Zusätzliche nginx-Anweisungen“ einfügen:"
  echo "$LOC_NGINX"
  exit 0
fi

if command -v nginx >/dev/null && systemctl is-active --quiet nginx; then
  say "nginx gefunden – Weiterleitung für $DOMAIN einrichten"
  rc=0
  python3 - "$DOMAIN" "$LOC_NGINX" <<'PY' || rc=$?
import sys,glob,re,shutil,time
dom,block=sys.argv[1],sys.argv[2]
files=[f for f in glob.glob('/etc/nginx/sites-enabled/*')+glob.glob('/etc/nginx/conf.d/*.conf')]
done=False
for f in files:
    s=open(f).read()
    if 'location /zentrale-sync/' in s: print('Schon eingerichtet in',f); done=True; break
    # Server-Block mit dieser Domain und HTTPS suchen
    for m in re.finditer(r'server\s*\{',s):
        i=m.end();depth=1;j=i
        while j<len(s) and depth:
            depth+= {'{':1,'}':-1}.get(s[j],0); j+=1
        body=s[i:j-1]
        if re.search(r'server_name[^;]*\b'+re.escape(dom)+r'\b',body) and re.search(r'listen[^;]*443',body):
            shutil.copy(f,f+'.vor-zentrale-sync.'+time.strftime('%Y%m%d%H%M%S'))
            sn=re.search(r'server_name[^;]*;',body)
            pos=i+sn.end()
            s=s[:pos]+'\n'+block+'\n'+s[pos:]
            open(f,'w').write(s); print('Eingefügt in',f); done=True; break
    if done: break
if not done:
    print('KEIN_BLOCK'); sys.exit(3)
PY
  if [ $rc -eq 3 ]; then
    warn "Keinen HTTPS-Serverblock für $DOMAIN gefunden. Bitte diesen Abschnitt in den server { … }-Block mit 'listen 443' für $DOMAIN einfügen:"; echo "$LOC_NGINX"; exit 1
  fi
  if nginx -t 2>/dev/null; then systemctl reload nginx; else
    warn "nginx-Test fehlgeschlagen – Änderung wird zurückgenommen"; for b in $(ls -t /etc/nginx/sites-enabled/*.vor-zentrale-sync.* /etc/nginx/conf.d/*.vor-zentrale-sync.* 2>/dev/null | head -1); do cp "$b" "${b%%.vor-zentrale-sync.*}"; done; nginx -t && systemctl reload nginx; exit 1; fi
elif command -v apache2ctl >/dev/null && systemctl is-active --quiet apache2; then
  say "Apache gefunden – Weiterleitung für $DOMAIN einrichten"
  a2enmod -q proxy proxy_http >/dev/null
  CONF=$(grep -lsE "ServerName\s+(www\.)?$DOMAIN" /etc/apache2/sites-enabled/* | xargs -r grep -l "443" | head -1 || true)
  [ -n "$CONF" ] || { warn "Keine HTTPS-Konfiguration für $DOMAIN gefunden. Bitte in den <VirtualHost *:443> einfügen:"; echo "    ProxyPass /zentrale-sync/ http://127.0.0.1:$PORT/zentrale-sync/"; echo "    ProxyPassReverse /zentrale-sync/ http://127.0.0.1:$PORT/zentrale-sync/"; exit 1; }
  if ! grep -q "zentrale-sync" "$CONF"; then
    cp "$CONF" "$CONF.vor-zentrale-sync.$(date +%Y%m%d%H%M%S)"
    sed -i "0,/<\/VirtualHost>/s##    ProxyPass /zentrale-sync/ http://127.0.0.1:$PORT/zentrale-sync/\n    ProxyPassReverse /zentrale-sync/ http://127.0.0.1:$PORT/zentrale-sync/\n</VirtualHost>#" "$CONF"
  fi
  apache2ctl configtest && systemctl reload apache2
else
  say "Kein Webserver gefunden – Caddy installieren (kümmert sich automatisch um HTTPS)"
  if ! command -v caddy >/dev/null; then
    apt-get update -qq
    apt-get install -y -qq caddy || { apt-get install -y -qq debian-keyring debian-archive-keyring apt-transport-https curl gnupg;
      curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg;
      curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' > /etc/apt/sources.list.d/caddy-stable.list;
      apt-get update -qq && apt-get install -y -qq caddy; }
  fi
  if [ -f /etc/caddy/Caddyfile ] && grep -q "zentrale-sync" /etc/caddy/Caddyfile; then echo "Caddy schon eingerichtet."; else
    [ -f /etc/caddy/Caddyfile ] && cp /etc/caddy/Caddyfile /etc/caddy/Caddyfile.vor-zentrale-sync.$(date +%Y%m%d%H%M%S)
    if [ -f /etc/caddy/Caddyfile ] && grep -qE "^\s*$DOMAIN\s*\{" /etc/caddy/Caddyfile; then
      sed -i "s#^\(\s*$DOMAIN\s*{\)#\1\n    reverse_proxy /zentrale-sync/* 127.0.0.1:$PORT#" /etc/caddy/Caddyfile
    else
      # Standard-Beispielseite von Caddy ersetzen, sonst anhängen
      if [ -f /etc/caddy/Caddyfile ] && grep -qE "^:80\s*\{" /etc/caddy/Caddyfile && ! grep -qE "^[a-z0-9.-]+\.[a-z]+\s*\{" /etc/caddy/Caddyfile; then : > /etc/caddy/Caddyfile; fi
      printf '\n%s {\n    reverse_proxy /zentrale-sync/* 127.0.0.1:%s\n    respond / "ok" 200\n}\n' "$DOMAIN" "$PORT" >> /etc/caddy/Caddyfile
    fi
  fi
  if command -v ufw >/dev/null && ufw status | grep -q "Status: active"; then ufw allow 80/tcp >/dev/null; ufw allow 443/tcp >/dev/null; fi
  caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null 2>&1 || { warn "Caddy-Einstellung fehlerhaft:"; cat /etc/caddy/Caddyfile; exit 1; }
  systemctl enable --now caddy >/dev/null; systemctl reload caddy || systemctl restart caddy
  echo "Warte auf das HTTPS-Zertifikat (bis zu 1 Minute) …"; for i in $(seq 1 30); do curl -fsS "https://$DOMAIN/zentrale-sync/ping" >/dev/null 2>&1 && break; sleep 2; done
fi

say "Test von außen"
sleep 1
if curl -fsS "https://$DOMAIN/zentrale-sync/ping" | grep -q "zentrale-sync"; then
  say "FERTIG ✓  In der Zentrale (Daten → 📱 Handy-App) als Server-Adresse eintragen:"
  echo "    https://$DOMAIN/zentrale-sync"
else
  warn "Von außen noch nicht erreichbar: https://$DOMAIN/zentrale-sync/ping – bitte die Ausgabe hier an Claude schicken."
fi
