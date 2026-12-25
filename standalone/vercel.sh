# Builds the live demo. The project at Vercel contains only this file: it fetches the newest version of
# this repository, which is public, and builds the page. "Redeploy" runs it again.
set -euo pipefail

git clone --quiet --depth 1 https://github.com/sashank3201/steganography.git source
git -C source log -1 --format='Building %h: %s'
python3 source/standalone/build.py --vercel --address https://who-leaked.vercel.app

mkdir -p .vercel
mv source/.vercel/output .vercel/output
