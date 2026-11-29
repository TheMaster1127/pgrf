#!/usr/bin/env bash
set -e

INSTALL_DIR="$HOME/.local/bin"
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

mkdir -p "$INSTALL_DIR"

# Create launcher script in ~/.local/bin/pgrf
cat << 'EOF' > "$INSTALL_DIR/pgrf"
#!/usr/bin/env bash
python3 "PROJECT_ROOT/pgrf" "$@"
EOF

# Substitute the real project root directory
sed -i "s|PROJECT_ROOT|$PROJECT_DIR|g" "$INSTALL_DIR/pgrf"
chmod +x "$INSTALL_DIR/pgrf"

echo "========================================"
echo "  pgrf installed successfully to:"
echo "  $INSTALL_DIR/pgrf"
echo "========================================"
echo "You can now run 'pgrf' from anywhere!"
