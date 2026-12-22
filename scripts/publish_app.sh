#!/usr/bin/env bash
# Mette l'app del telefono in linea: la cartella app/, e nient'altro, sul ramo gh-pages, da cui la pubblica GitHub Pages.
#   scripts/publish_app.sh          pubblica
#   scripts/publish_app.sh prova    dice soltanto se c'è qualcosa di nuovo
# Dentro non ci sono dati né chiavi: quelli arrivano a ogni dispositivo con il suo invito.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
cp -R app "$T/app"; touch "$T/app/.nojekyll"

# La versione è l'impronta dei file: cambia solo se cambia qualcosa, e allora i telefoni scaricano l'app nuova.
V="desk-$(cd "$T/app" && find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum | cut -c1-12)"
sed "s/^const V = 'desk-prova';\$/const V = '$V';/" app/sw.js > "$T/app/sw.js"
grep -q "'$V'" "$T/app/sw.js" || { echo "app/sw.js non ha più la riga della versione: non pubblico"; exit 1; }

export GIT_DIR; GIT_DIR="$(git rev-parse --absolute-git-dir)"
OLD="$(git ls-remote origin refs/heads/gh-pages | cut -f1)"
[ -z "$OLD" ] || git fetch -q --depth 1 origin gh-pages
TREE="$(cd "$T/app" && export GIT_WORK_TREE="$T/app" GIT_INDEX_FILE="$T/index" && git add -A -f . && git write-tree)"
if [ -n "$OLD" ] && [ "$(git rev-parse "$OLD^{tree}")" = "$TREE" ]; then echo "già in linea: $V"; exit 0; fi
if [ "${1:-}" = prova ]; then echo "da pubblicare: $V"; exit 0; fi
C="$(git commit-tree "$TREE" ${OLD:+-p "$OLD"} -m "App $V${PUBLISH_NOTE:+

$PUBLISH_NOTE}")"
git push -q origin "$C:refs/heads/gh-pages"
echo "pubblicata: $V. In un paio di minuti è in linea; i telefoni si aggiornano da soli"
