# Source from tools scripts. Usage: cfg <section> <key>
TOOLS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

cfg() {
    python3 "$TOOLS_DIR/config.py" "$1" "$2"
}
