#!/usr/bin/env bash
# Install the toolkit for the current user.
#   ./install.sh           install; files that would be replaced are backed up first
#   ./install.sh --dry-run show what would change
#
# claude/  -> ~/.claude/ (CLAUDE.md, settings.json, hooks/, agents/, skills/<SOPs>; lessons.md only if absent)
#            CLAUDE.md is SPLICED, not copied: only the microbiome-kit block is replaced, so
#            anything the user wrote outside it (lab-local notes) survives an install.
# kit/     -> ~/.local/share/claude-microbiome-kit/, with ~/.local/bin/claude-new-project -> new-project.sh
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CL="$HOME/.claude"; KIT="$HOME/.local/share/claude-microbiome-kit"; BIN="$HOME/.local/bin"
DRY=0; [ "${1:-}" = "--dry-run" ] && DRY=1
BACKUP="$CL/backups/pre-toolkit-install-$(date +%Y%m%d-%H%M%S)"

run() { if [ "$DRY" = 1 ]; then echo "would: $*"; else "$@"; fi; }

backup() { # path relative to $HOME
  local p="$HOME/$1"
  [ -e "$p" ] || return 0
  run mkdir -p "$BACKUP/$(dirname "$1")"
  run cp -a "$p" "$BACKUP/$1"
}

KIT_START='<!-- microbiome-kit:start'
KIT_END='<!-- microbiome-kit:end -->'

# Replace ONLY the kit block of an existing ~/.claude/CLAUDE.md, keeping every line outside it.
# A whole-file `cp` here silently deleted users' lab-local notes, which the block markers and the
# kit file's own "edit outside this block" comment promise will be preserved.
install_claude_md() {
  local src="$SRC/claude/CLAUDE.md" dst="$CL/CLAUDE.md" tmp

  # The kit's own copy must carry the markers, or a splice would leave an unspliceable file behind.
  grep -qF "$KIT_START" "$src" && grep -qF "$KIT_END" "$src" \
    || { echo "ERROR: $src is missing the $KIT_START / $KIT_END markers" >&2; exit 1; }

  if [ ! -e "$dst" ]; then
    run cp "$src" "$dst"
    return 0
  fi

  tmp="$(mktemp)"
  if [ "$(grep -cF "$KIT_START" "$dst")" = 1 ] && [ "$(grep -cF "$KIT_END" "$dst")" = 1 ]; then
    local keep
    keep=$(awk -v s="$KIT_START" -v e="$KIT_END" '
      index($0, s) == 1 { inblock = 1; next }
      inblock          { if (index($0, e) == 1) inblock = 0; next }
                       { n++ }
      END              { print n + 0 }
    ' "$dst")
    awk -v kitfile="$src" -v s="$KIT_START" -v e="$KIT_END" '
      index($0, s) == 1 { inblock = 1; while ((getline l < kitfile) > 0) print l; close(kitfile); next }
      inblock          { if (index($0, e) == 1) inblock = 0; next }
                       { print }
    ' "$dst" > "$tmp"
    if [ "$DRY" = 1 ]; then
      echo "would: splice kit block into $dst, keeping $keep line(s) outside it"
    else
      echo "CLAUDE.md: kit block updated; $keep line(s) outside it kept as they were."
    fi
  else
    # No usable markers (a pre-marker install, or hand-edited). Never drop the old text: put the
    # kit block on top and keep the whole previous file below, labelled for the user to merge.
    { cat "$src"
      echo
      echo "# Pre-install notes (install.sh found no microbiome-kit block in the previous"
      echo "# ~/.claude/CLAUDE.md, so its ENTIRE contents are preserved below. Merge what you want to"
      echo "# keep into this section and delete the rest; anything outside the kit block survives"
      echo "# future installs.)"
      echo
      cat "$dst"
    } > "$tmp"
    echo "WARNING: $dst had no kit block; its previous contents were kept below the block and need merging." >&2
  fi
  run cp "$tmp" "$dst"
  rm -f "$tmp"
}

for f in CLAUDE.md settings.json hooks agents; do
  backup ".claude/$f"
done
for s in "$SRC"/claude/skills/*/; do backup ".claude/skills/$(basename "$s")"; done
backup ".local/share/claude-microbiome-kit"

run mkdir -p "$CL/hooks" "$CL/agents" "$CL/skills" "$KIT" "$BIN"
install_claude_md
run cp "$SRC/claude/settings.json" "$CL/"
run cp "$SRC"/claude/hooks/* "$CL/hooks/"
run chmod +x "$CL"/hooks/*.sh "$CL"/hooks/*.py
run cp "$SRC"/claude/agents/*.md "$CL/agents/"
run cp -r "$SRC"/claude/skills/. "$CL/skills/"
[ -e "$CL/lessons.md" ] || run cp "$SRC/claude/lessons.md" "$CL/lessons.md"
run cp -a "$SRC"/kit/. "$KIT/"
run chmod +x "$KIT/new-project.sh" "$KIT/install_external_skills.sh"
run ln -sf "$KIT/new-project.sh" "$BIN/claude-new-project"

echo "Installed toolkit into $CL and $KIT."
[ "$DRY" = 1 ] || { [ -d "$BACKUP" ] && echo "Replaced files were backed up to $BACKUP" || true; }
echo "Note: settings.json was replaced. If you had your own settings, merge them back from the backup."
echo "Note: CLAUDE.md was spliced -- only the microbiome-kit block changed; your own notes outside it were kept."
echo "Optional: $KIT/install_external_skills.sh for the commit-pinned community reference skills."
