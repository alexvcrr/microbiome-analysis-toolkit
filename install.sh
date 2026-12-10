#!/usr/bin/env bash
# Install the toolkit for the current user.
#   ./install.sh           install; files that would be replaced are backed up first
#   ./install.sh --dry-run show what would change
#
# claude/  -> ~/.claude/ (CLAUDE.md, settings.json, hooks/, agents/, skills/<SOPs>; lessons.md only if absent)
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

for f in CLAUDE.md settings.json hooks agents; do
  backup ".claude/$f"
done
for s in "$SRC"/claude/skills/*/; do backup ".claude/skills/$(basename "$s")"; done
backup ".local/share/claude-microbiome-kit"

run mkdir -p "$CL/hooks" "$CL/agents" "$CL/skills" "$KIT" "$BIN"
run cp "$SRC/claude/CLAUDE.md" "$SRC/claude/settings.json" "$CL/"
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
echo "Optional: $KIT/install_external_skills.sh for the commit-pinned community reference skills."
