#!/bin/sh
# Assemble clean Lambda code folders in .build/ for template.yaml, then:
#   sam build && sam deploy            (first time: sam deploy --guided)
set -eu
cd "$(dirname "$0")/.."
rm -rf .build && mkdir -p .build/api .build/bot .build/console

for svc in api:backend bot:bot; do
  out=".build/${svc%%:*}" src="${svc#*:}"
  cp -R "$src/main.py" "$src/src" "$src/run.sh" "$out/"
  (cd "$src" && uv export --no-dev --no-hashes --no-emit-project --quiet) > "$out/requirements.txt"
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
