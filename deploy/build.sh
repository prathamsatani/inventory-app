#!/bin/sh
# Assemble complete Lambda code folders (deps included, Linux arm64) in .build/ for
# template.yaml, then `sam deploy` (no `sam build`: it would reinstall the console's
# trimmed node_modules).
set -eu
cd "$(dirname "$0")/.."
rm -rf .build && mkdir -p .build/api .build/bot .build/console

for svc in api:backend bot:bot; do
  out=".build/${svc%%:*}" src="${svc#*:}"
  cp -R "$src/main.py" "$src/src" "$src/run.sh" "$out/"
  (cd "$src" && uv export --no-dev --no-hashes --no-emit-project --quiet) > "$out/requirements.txt"
  uv pip install --quiet --target "$out" -r "$out/requirements.txt" \
    --python-platform aarch64-manylinux_2_28 --python-version 3.12  # Amazon Linux 2023 --only-binary :all:
done
find .build -name __pycache__ -prune -exec rm -rf {} +

# Next.js standalone server plus its static files (they are not copied by default).
(cd frontend && npm ci --silent && npm run build --silent)
cp -R frontend/.next/standalone/. .build/console/
mkdir -p .build/console/.next && cp -R frontend/.next/static .build/console/.next/
[ -d frontend/public ] && cp -R frontend/public .build/console/
printf '#!/bin/sh\nexec node server.js\n' > .build/console/run.sh
chmod +x .build/*/run.sh
echo "Built .build/{api,bot,console}"
