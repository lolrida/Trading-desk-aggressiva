#!/usr/bin/env bash
# Mette il desk su un server sempre acceso: una Ubuntu 24.04 appena creata, con processore Intel, AMD o ARM.
#
#   curl -fsSL https://raw.githubusercontent.com/lolrida/Trading-desk-aggressiva/master/deploy/server.sh -o server.sh && sudo bash server.sh
#
# Chiede il codice dato da «python -m desk trasloco», e il desk arriva qui con tutta la sua storia. Senza codice ne nasce uno nuovo.
# Va avanti da solo anche se ci si scollega o il server si riavvia, e se qualcosa non riesce riprova. Si può rilanciare quando si vuole.
# Come user data di cloud-init: il codice in DESK_CODICE, il ramo in DESK_RAMO se non è master.
#
# Cosa lascia sul server:
#   /home/desk/trading-desk    il desk, che gira con un utente senza privilegi
#   trading-desk               il servizio: riparte da solo dopo un errore o un riavvio
#   trading-desk-aggiorna      ogni mezz'ora porta qui la versione unita in master; se non funziona torna a quella di prima
#   desk                       il comando: desk status, desk kill --motivo "...", desk log
# Le correzioni di sicurezza del sistema si installano da sole, e se serve il server si riavvia alle 4:20 UTC.
set -Eeuo pipefail
umask 022
QUI=/usr/local/lib/trading-desk CONF=/etc/trading-desk CASA=/home/desk
D=$CASA/trading-desk
UV=0.11.32

basta() { echo "$*" >&2; exit 1; }
acceso() { systemctl is-active -q trading-desk; }
messo() { systemctl is-enabled -q trading-desk 2>/dev/null; }
io() { runuser -u desk -- env HOME=$CASA "$@"; }
insisti() { local k; for k in 15 30 45 60; do "$@" && return; sleep $k; done; "$@"; }
dillo() { echo "$*"; [ ! -s $CONF/codice ] || $QUI/dillo "$*" 2>/dev/null || true; }

chiedi() {         # il codice si incolla senza vederlo: se non è arrivato lo si dice, perché senza nasce un desk nuovo
  local si=""
  read -rsp "Incolla il codice del trasloco e premi Invio (mentre lo incolli non si vede): " codice || true; echo
  [ -z "$codice" ] || return 0
  echo "Non è arrivato nessun codice. Così nasce un desk nuovo, che parte da zero, e quello che hai resta dov'è"
  read -rp "È quello che vuoi? [s/N] " si || true
  [[ $si == [sSyY]* ]] || basta "Mi fermo qui. Rilancia, e quando lo chiede incolla il codice"
}

prepara() {
  [ -f "$0" ] || basta "Serve il file, non solo il suo testo: i comandi sono in cima a deploy/server.sh"
  [ "$(id -u)" = 0 ] || basta "Serve l'amministratore: sudo bash $0"
  [ -d /run/systemd/system ] || basta "Serve un server con systemd"
  local cpu ram posto codice="${DESK_CODICE:-}"
  cpu=$(nproc) ram=$(awk '/MemTotal/ {print int($2 / 1e6)}' /proc/meminfo) posto=$(df --output=avail -BG / | tr -dc '0-9\n' | tail -1)
  [ "$cpu" -ge 2 ] && [ "$ram" -ge 3 ] && { [ -d $D ] || [ "$posto" -ge 20 ]; } || basta "Servono almeno 2 processori, 4 GB di memoria e 20 GB liberi. Qui: $cpu, $ram e $posto"

  install -d -m 755 $QUI && install -d -m 700 $CONF
  cat >$QUI/dillo <<'DILLO'
#!/usr/bin/python3 -I
"""Dice al ponte a che punto è l'installazione. Da fuori si legge con «python -m desk trasloco --stato». Funziona prima che ci siano le librerie."""
import base64, hashlib, hmac, json, sys, urllib.request  # noqa: E401


def unb64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


where, _, rest = open("/etc/trading-desk/codice").read().strip().partition(".")
key, _, secret = rest.rpartition(".")
url = unb64(where[1:]).decode() if where.startswith("~") else f"https://{where}.supabase.co"
half = hmac.digest(bytes(32), unb64(secret), "sha256")       # HKDF, come desk.monitor.push.derive
token = base64.urlsafe_b64encode(hmac.digest(half, "trading-desk trasloco gettone".encode() + b"\1", "sha256")).decode().rstrip("=")
body = json.dumps({"op": "say", "token": token, "body": {"text": sys.argv[1][:300]}}).encode()
urllib.request.urlopen(urllib.request.Request(f"{url}/rest/v1/rpc/trading_desk", body, {"apikey": key, "content-type": "application/json"}), timeout=10).read()
DILLO
  chmod 755 $QUI/dillo

  if [ -z "$codice" ] && [ -t 0 ] && [ ! -e $D/var/state ]; then
    chiedi
  fi
  if [ -n "$codice" ]; then
    (umask 077; printf '%s\n' "$codice" >$CONF/codice)
    [ ! -t 0 ] || $QUI/dillo "Un server si prepara a ricevere il desk" || { rm $CONF/codice; basta "Il codice non vale, oppure il ponte non risponde"; }
  fi
  if [ ! -s $CONF/conf ] || [ -n "${DESK_RAMO:-}${DESK_REPO:-}" ]; then
    printf 'RAMO=%q\nREPO=%q\n' "${DESK_RAMO:-master}" "${DESK_REPO:-https://github.com/lolrida/Trading-desk-aggressiva}" >$CONF/conf
  fi
  [ "$0" -ef $QUI/server.sh ] || install -m 755 "$0" $QUI/server.sh
  cat >/etc/systemd/system/trading-desk-installa.service <<UNIT
[Unit]
Description=Installazione del trading desk
After=network-online.target
Wants=network-online.target
StartLimitIntervalSec=0

[Service]
Type=oneshot
SyslogIdentifier=installa
# anche sulla console seriale: è quello che si legge dal pannello del fornitore quando non si riesce a entrare
StandardOutput=journal+console
ExecStart=/bin/bash $QUI/server.sh passi
Restart=on-failure
RestartSec=120

[Install]
WantedBy=multi-user.target
UNIT
  systemctl daemon-reload
  systemctl enable -q trading-desk-installa
  systemctl restart --no-block trading-desk-installa
  [ -t 1 ] || return 0
  echo "Comincio: in pochi minuti il desk è qui, poi scarica la storia dei prezzi. Va avanti anche se chiudi; per rivederlo: journalctl -ft installa"
  journalctl -f -n 0 -o cat -t installa & local log=$!
  sleep 3
  while [ "$(systemctl show -P ActiveState trading-desk-installa)" = activating ]; do sleep 2; done
  kill $log
}

errore() {
  trap - ERR
  sleep 1
  dillo "Fermo alla riga $1 di server.sh, riprovo fra due minuti: $(journalctl -t installa -n 3 -o cat --no-pager 2>/dev/null | tr '\n' ' ' | tail -c 200)"
}

passi() {
  . $CONF/conf
  trap 'errore $LINENO' ERR
  export DEBIAN_FRONTEND=noninteractive NEEDRESTART_SUSPEND=1
  local x u arch impronta
  tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT                  # non è local: serve ancora quando la funzione è finita

  # il sistema
  dillo "Server acceso: $(. /etc/os-release; echo "$PRETTY_NAME") $(uname -m), $(nproc) processori, $(awk '/MemTotal/ {printf "%.0f", $2 / 1e6}' /proc/meminfo) GB di memoria"
  insisti apt-get -qq update
  insisti apt-get -qq -o DPkg::Lock::Timeout=600 install -y git curl ca-certificates unattended-upgrades >/dev/null
  cat >/etc/apt/apt.conf.d/60trading-desk <<'APT'
// Scritto da deploy/server.sh: qui non c'è nessuno a installare le correzioni di sicurezza. Dopo un riavvio il desk riprende da dove era.
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
Unattended-Upgrade::Automatic-Reboot "true";
Unattended-Upgrade::Automatic-Reboot-Time "04:20";
APT
  if [ ! -e /swapfile ] && [ "$(awk '/SwapTotal/ {print $2}' /proc/meminfo)" = 0 ]; then       # un cuscino per quando la ricerca prepara i dati
    { fallocate -l 4G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile && echo "/swapfile none swap sw 0 0" >>/etc/fstab; } >/dev/null 2>&1 || rm -f /swapfile
  fi
  id desk >/dev/null 2>&1 || useradd --create-home --shell /bin/bash desk
  chmod 750 $CASA
  if [ "$(uv --version 2>/dev/null | cut -d' ' -f2)" != $UV ]; then
    case "$(uname -m)" in
      x86_64) arch=x86_64-unknown-linux-gnu impronta=aab924fd522efd06f1c5f3b93a243864fc453132c94b2dc49f1371b528a4b967 ;;
      aarch64) arch=aarch64-unknown-linux-gnu impronta=4d4fa08d95b06642e5800df6a22bd71455f23f988269e18da2847971d8c0bf31 ;;
      *) basta "Processore non previsto: $(uname -m)" ;;
    esac
    insisti curl -fsSL -o "$tmp/uv.tgz" "https://github.com/astral-sh/uv/releases/download/$UV/uv-$arch.tar.gz"
    echo "$impronta  $tmp/uv.tgz" | sha256sum -c --quiet
    tar -xzf "$tmp/uv.tgz" -C /usr/local/bin --strip-components=1 --no-same-owner "uv-$arch/uv"
  fi

  # il desk, alla versione più nuova del ramo scelto. Dopo la prima volta la sceglie trading-desk-aggiorna, che sa anche quale non funziona
  if [ ! -d $D/.git ]; then
    rm -rf $CASA/.scarico
    cd / && insisti io git clone -q "$REPO" $CASA/.scarico
    mv -T $CASA/.scarico $D
  fi
  cd $D
  if ! messo; then
    # 2: il ramo non c'è più, perché intanto è stato unito
    io git ls-remote -q --exit-code origin "refs/heads/$RAMO" >/dev/null || [ $? != 2 ] || { RAMO=master; sed -i "s|^RAMO=.*|RAMO=master|" $CONF/conf; }
    insisti io git fetch -q origin "$RAMO"
    io git checkout -qf --detach FETCH_HEAD
    if ! cmp -s deploy/server.sh $QUI/server.sh; then         # nel ramo c'è una versione più nuova di questo file: si continua con quella
      install -m 755 deploy/server.sh $QUI/server.sh
      rm -rf "$tmp"
      exec /bin/bash $QUI/server.sh passi
    fi
  fi

  if ! acceso; then
    dillo "Installo Python e le librerie"
    insisti io scripts/setup_envs.sh desk nautilus

    # da qui si vedono i mercati? Se no il desk resta dov'è
    for u in "api.hyperliquid.xyz/info" "clob.polymarket.com/time" "gamma-api.polymarket.com/markets?limit=1"; do
      x=(); [[ $u != */info ]] || x=(-H "content-type: application/json" -d '{"type": "meta"}')
      curl -fsS -m 20 --retry 4 --retry-all-errors -o /dev/null "${x[@]}" "https://$u" || { dillo "Da questo server ${u%%/*} non risponde: il desk resta dov'è, riprovo fra due minuti"; exit 1; }
    done
    dillo "I mercati rispondono: Hyperliquid in $(curl -s -m 20 -o /dev/null -w '%{time_starttransfer}' -H "content-type: application/json" -d '{"type": "meta"}' https://api.hyperliquid.xyz/info) secondi"

    if [ -s $CONF/codice ]; then io envs/desk/bin/python -m desk arriva <$CONF/codice; fi
  fi

  # il servizio, gli aggiornamenti, il comando. Quello che gira da amministratore sta fuori dalla cartella del desk
  install -m 755 deploy/server/aggiorna $QUI/aggiorna
  install -m 755 deploy/server/desk /usr/local/bin/desk
  install -m 644 deploy/server/*.service deploy/server/*.timer /etc/systemd/system/
  systemctl daemon-reload
  systemctl enable -q --now trading-desk trading-desk-aggiorna.timer
  if [ -e var/state/off ]; then
    dillo "Il desk è spento, come l'ha lasciato chi lo usa. Per accenderlo: desk up"
  else
    for ((x = 0; x < 30; x++)); do ! desk salute >/dev/null || break; sleep 10; done
    if x=$(desk salute); then dillo "Il desk è acceso qui: $x"; else dillo "Il desk è partito, ma non tutto va: $(head -4 <<<"$x" | tr '\n' ' ')"; fi
  fi

  # la storia dei prezzi serve solo alla ricerca di strategie: il desk intanto lavora
  if [ ! -s data/binance_holdout/um_funding.parquet ]; then
    dillo "Scarico la storia dei prezzi per la ricerca: circa un quarto d'ora"
    insisti io nice scripts/bootstrap_data.sh
  fi
  dillo "Finito"
  rm -f $CONF/codice
  systemctl disable -q trading-desk-installa
}

case "${1:-}" in
  "") prepara ;;
  passi) passi ;;
  *) basta "Si lancia senza opzioni: sudo bash server.sh" ;;
esac
