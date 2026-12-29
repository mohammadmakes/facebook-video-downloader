#!/bin/sh
# Builds FacebookVideoDownloader-setup.exe on Ubuntu.
#   sudo apt-get install nsis binutils-mingw-w64-x86-64, plus go and python3
#   VERSION=1.1.7 REPO_ID=123 sh windows/build.sh
set -e
cd "$(dirname "$0")"
: "${VERSION:?}"
PYTAG=20261215
PYFILE="cpython-3.13.18+$PYTAG-x86_64-pc-windows-msvc-install_only_stripped.tar.gz"
PYSHA=8eeb270d51cc9cd544cb6c314719f170b251859b61016ec7915494d016ef5932

mkdir -p .cache && rm -rf stage && mkdir -p stage/app stage/ffmpeg stage/licenses
[ -f ".cache/$PYFILE" ] || curl -sSfL -o ".cache/$PYFILE" "https://github.com/astral-sh/python-build-standalone/releases/download/$PYTAG/$PYFILE"
echo "$PYSHA  .cache/$PYFILE" | sha256sum -c -

sed "s/@VERSION@/$VERSION/; s/@COMMAS@/$(echo "$VERSION" | tr . ,),0/" app.rc.in > app.rc
x86_64-w64-mingw32-windres --preprocessor=cat -i app.rc -O coff -o rsrc_windows_amd64.syso
GOOS=windows GOARCH=amd64 GOFLAGS=-mod=vendor go build -trimpath -ldflags "-s -w -H windowsgui" -o "stage/Facebook Video Downloader.exe" .

tar xzf ".cache/$PYFILE" -C stage
(cd stage/python && rm -rf tcl include libs Scripts Lib/test Lib/tkinter Lib/idlelib Lib/turtledemo Lib/ensurepip \
  Lib/site-packages Lib/pydoc_data DLLs/tcl* DLLs/tk* DLLs/_tkinter* DLLs/_test* && find . -name __pycache__ -prune -exec rm -rf {} +)

cp -r ../app/*.py ../app/templates stage/app/
printf '{"repo_id": "%s", "version": "%s"}\n' "$REPO_ID" "$VERSION" > stage/app/update.json
WIN="--only-binary=:all: --platform win_amd64 --python-version 3.13 --implementation cp"
python3 -m pip install -q --no-compile --target stage/app/lib $WIN -r requirements.txt
rm -rf stage/app/lib/bin stage/app/lib/share .cache/ff && mkdir .cache/ff
python3 -m pip download -q --no-deps $WIN imageio-ffmpeg==0.8.2 -d .cache/ff
unzip -qo -j .cache/ff/*.whl '*/binaries/ffmpeg-win*.exe' -d stage/ffmpeg && mv stage/ffmpeg/ffmpeg-*.exe stage/ffmpeg/ffmpeg.exe

cp stage/python/LICENSE.txt stage/licenses/Python.txt
cp vendor/github.com/jchv/go-webview2/LICENSE stage/licenses/go-webview2.txt
cp LICENSES.txt stage/licenses/README.txt
cp /usr/share/common-licenses/GPL-3 stage/licenses/FFmpeg-GPLv3.txt
makensis -V2 -DVERSION="$VERSION" -DOUT=FacebookVideoDownloader-setup.exe setup.nsi
