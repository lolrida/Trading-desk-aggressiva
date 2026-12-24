#!/usr/bin/env bash
# Mette il desk su una macchina di Google Cloud. Si lancia nel terminale che Google apre nel browser: https://shell.cloud.google.com/?show=terminal
#
#   curl -fsSL https://raw.githubusercontent.com/lolrida/Trading-desk-aggressiva/master/deploy/google.sh -o google.sh && bash google.sh
#   bash google.sh stato        a che punto è
#   bash google.sh togli        cancella la macchina, il suo disco e la sua rete
#
# Chiede il codice dato da «python -m desk trasloco», e il desk arriva là con tutta la sua storia. Senza codice ne nasce uno nuovo.
# A chi si iscrive Google dà 300 dollari da usare in 90 giorni, e questa macchina ne usa circa 65 al mese. Finita la prova la spegne, senza
# addebiti: prima di allora il desk si sposta altrove con lo stesso codice. Su un conto già a pagamento invece si paga, e per questo chiede conferma.
# Non è aperta verso l'esterno: ci si entra solo passando da Google, con il comando che lo script scrive alla fine.
set -euo pipefail
NOME=trading-desk
ZONE=(europe-west1-b europe-west1-c europe-west1-d europe-west4-a europe-west4-b europe-west4-c)       # Belgio, poi Olanda
RAMO="${DESK_RAMO:-master}"
P="" Z="" STATO=""
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT

basta() { echo "$*" >&2; exit 1; }
g() { gcloud --quiet compute "$@" --project="$P" 2>"$tmp/no"; }
perche() { tail -c 600 "$tmp/no"; }

progetti() {       # quello aperto nel terminale, poi gli altri
  gcloud --quiet projects list --format='value(projectId)' >"$tmp/progetti" 2>"$tmp/no" ||
    basta "Google non risponde. Se è comparsa una finestra premi Autorizza, poi rilancia. $(perche)"
  echo "${DEVSHELL_PROJECT_ID:-}"; cat "$tmp/progetti"
}

trova() {          # la macchina, se c'è già
  local x tutti; tutti=$(progetti) || exit 1
  for P in $tutti; do
    x=$(g instances list --filter="name=$NOME" --format='value(zone.basename(),status)') || continue
    [ -z "$x" ] || { read -r Z STATO <<<"$x"; return 0; }
  done
  return 1
}

scegli() {         # il primo progetto che può accendere macchine: chi attiva la prova gratuita ne trova uno già pronto
  local tutti; tutti=$(progetti) || exit 1
  for P in $tutti; do
    ! gcloud --quiet services enable compute.googleapis.com --project="$P" >/dev/null 2>"$tmp/no" || return 0
  done
  basta "Su questo account Google la prova gratuita non è attiva: attivala da https://console.cloud.google.com/freetrial e rilancia. $(perche)"
}

crea() {
  local si="" codice="" z k
  echo "Preparo il tuo progetto Google: ci vuole un minuto"
  scegli
  cat <<T
Nel progetto $P creo una macchina in Belgio, con 2 processori, 8 GB di memoria e 50 GB di disco.
Costa circa 65 dollari al mese. Durante la prova gratuita li paga il credito di Google, e tu non spendi niente.
Se invece il tuo conto Google Cloud è già a pagamento, li paghi tu.
T
  read -rp "Vado avanti? [s/N] " si || true
  [[ $si == [sSyY]* ]] || basta "Non ho creato niente"
  read -rsp "Incolla il codice del trasloco e premi Invio (mentre lo incolli non si vede): " codice || true; echo
  codice=${codice%$'\r'}
  if [ -z "$codice" ]; then                          # non vedendolo, chi non è riuscito a incollarlo non lo sa: non è detto che voglia ripartire da zero
    echo "Non è arrivato nessun codice. Così nasce un desk nuovo, che parte da zero, e quello che hai resta dov'è"
    si=""; read -rp "È quello che vuoi? [s/N] " si || true
    [[ $si == [sSyY]* ]] || basta "Non ho creato niente. Rilancia, e quando lo chiede incolla il codice"
  elif [[ $codice =~ ^~?[A-Za-z0-9_-]+\.(sb_publishable_[A-Za-z0-9_-]+|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)\.[A-Za-z0-9_-]{43}$ ]]; then
    echo "Codice ricevuto"
  else
    basta "Il codice non è giusto: va copiata tutta la riga, e incollata una volta sola. Non ho creato niente"
  fi
  [[ $RAMO =~ ^[A-Za-z0-9_./-]+$ ]] || basta "Il nome del ramo ha caratteri che non può avere"

  gcloud --quiet services enable iap.googleapis.com --project="$P" >/dev/null 2>&1 || true               # serve solo per entrarci a guardare
  for ((k = 0; k < 12; k++)); do ! g networks list --limit=1 >/dev/null || break; sleep 10; done         # appena abilitato, Google può rifiutare ancora per un minuto
  g networks describe $NOME >/dev/null || g networks create $NOME --subnet-mode=auto >/dev/null || basta "Google rifiuta la rete: $(perche)"
  g firewall-rules describe $NOME-google >/dev/null || g firewall-rules create $NOME-google --network=$NOME --direction=INGRESS --allow=tcp:22 --source-ranges=35.235.240.0/20 >/dev/null || basta "Google rifiuta la rete: $(perche)"
  cat >"$tmp/primo" <<PRIMO
#!/bin/bash
# Il primo avvio: scarica l'installazione del desk e la lancia. Poi va avanti lei, anche dopo un riavvio.
export DESK_CODICE='$codice' DESK_RAMO='$RAMO'
cd /root
until for r in "\$DESK_RAMO" master; do
  curl -fsSL -o server.sh "https://raw.githubusercontent.com/lolrida/Trading-desk-aggressiva/refs/heads/\$r/deploy/server.sh" && break
done; [ -s server.sh ]; do sleep 20; done
bash server.sh
PRIMO
  for z in "${ZONE[@]}"; do
    if g instances create $NOME --zone="$z" --machine-type=e2-standard-2 --network=$NOME --image-family=ubuntu-2404-lts-amd64 --image-project=ubuntu-os-cloud \
      --boot-disk-size=50GB --boot-disk-type=pd-balanced --metadata-from-file=user-data="$tmp/primo" --no-service-account --no-scopes --shielded-secure-boot >/dev/null; then
      Z=$z; echo "La macchina è accesa. Il desk ci arriva in pochi minuti: qui sotto si vede a che punto è"; segui; return
    fi
    grep -qE "RESOURCE_POOL_EXHAUSTED|enough resources" "$tmp/no" || basta "Google rifiuta la macchina: $(perche)"
  done
  basta "In questo momento Google non ha posto né in Belgio né in Olanda: rilancia fra qualche minuto"
}

segui() {          # quello che l'installazione scrive sulla console della macchina, finché il desk non è acceso
  local k n viste=0
  for ((k = 0; k < 150; k++)); do
    g instances get-serial-port-output $NOME --zone="$Z" | tr -d '\r' | LC_ALL=C sed -nE 's/.*installa\[[0-9]+\]: //p' >"$tmp/righe" || true
    tail -n "+$((viste + 1))" "$tmp/righe"
    n=$(wc -l <"$tmp/righe"); viste=$((n > viste ? n : viste))
    if LC_ALL=C grep -qE "^Il desk .{1,8} (acceso qui|partito|spento)" "$tmp/righe"; then         # la console può storpiare la «è»
      g instances remove-metadata $NOME --zone="$Z" --keys=user-data >/dev/null || true                 # il codice là non serve più
      echo
      if LC_ALL=C grep -qE "^Copia ricevuta|su questa macchina" "$tmp/righe"; then
        echo "Fatto. Questa pagina si può chiudere: il desk va avanti da solo, e si segue dal telefono."
      else
        echo "Fatto, ma questo è un desk nuovo, che parte da zero: il codice del trasloco non c'era."
        echo "Se ne hai già uno e lo volevi qui: bash google.sh togli, poi bash google.sh, e quando lo chiede incolla il codice."
      fi
      cat <<T
La prova gratuita dura 90 giorni da quando l'hai attivata: prima che finisca, sposta il desk altrove con lo stesso codice.
Nella console di Google non premere «Attiva»: trasforma la prova in un conto a pagamento.
Per guardarci dentro: gcloud compute ssh $NOME --project=$P --zone=$Z --tunnel-through-iap --command="desk status"
T
      return 0
    fi
    ! LC_ALL=C grep -q "^Il codice non vale" "$tmp/righe" ||
      basta "Il codice arrivato là non vale. Per rifare la macchina: bash google.sh togli, poi bash google.sh, e quando lo chiede incolla il codice, una volta sola"
    sleep 8
  done
  basta "Ci mette più del previsto. Fra qualche minuto guarda a che punto è: bash google.sh stato"
}

echo "Un momento, chiedo a Google. Se si apre una finestra, premi Autorizza"
case "${1:-crea}" in
  crea | stato)
    if trova; then
      [ "$STATO" = RUNNING ] || basta "La macchina c'è, ma non è accesa ($STATO). Per accenderla: gcloud compute instances start $NOME --project=$P --zone=$Z"
      echo "La macchina è accesa, nel progetto $P"
      segui
    elif [ "${1:-crea}" = stato ]; then basta "La macchina non c'è: per crearla, bash google.sh"
    else crea; fi ;;
  togli)
    trova || basta "La macchina non c'è"
    read -rp "Cancello la macchina $NOME del progetto $P con il suo disco? Se il desk gira là, si ferma. [s/N] " si || true
    [[ ${si:-} == [sSyY]* ]] || basta "Non ho cancellato niente"
    g instances delete $NOME --zone="$Z" --delete-disks=all >/dev/null || basta "Google rifiuta: $(perche)"
    g firewall-rules delete $NOME-google >/dev/null && g networks delete $NOME >/dev/null || basta "La macchina è cancellata, la sua rete no: $(perche)"
    echo "Cancellata" ;;
  *) basta "Si usa così: bash google.sh, bash google.sh stato, bash google.sh togli" ;;
esac
