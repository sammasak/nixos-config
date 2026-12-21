{
  lib,
  stdenv,
  rust-bin,
  rustPlatform,
  trunk,
  binaryen,
  openssl,
  zopfli,
  llvmPackages,
  wasmBindgenCli,
  src,
  rev,
}:
let
  inherit (lib.importTOML "${src}/rust-toolchain.toml") toolchain;
  rust = rust-bin.stable.${toolchain.channel}.minimal.override {
    targets = [ "wasm32-unknown-unknown" ];
  };
in
stdenv.mkDerivation {
  pname = "herman-web";
  version = builtins.substring 0 7 rev;
  inherit src;

  cargoDeps = rustPlatform.importCargoLock {
    lockFile = "${src}/Cargo.lock";
    outputHashes = {
      "sqlx-0.9.0" = "sha256-Q+EgBC5g/YcZ89bUBbB7acMjQIpHWawfm4oqKOOM+pg=";
      "sqlx-core-0.9.0" = "sha256-Q+EgBC5g/YcZ89bUBbB7acMjQIpHWawfm4oqKOOM+pg=";
      "sqlx-macros-0.9.0" = "sha256-Q+EgBC5g/YcZ89bUBbB7acMjQIpHWawfm4oqKOOM+pg=";
      "sqlx-macros-core-0.9.0" = "sha256-Q+EgBC5g/YcZ89bUBbB7acMjQIpHWawfm4oqKOOM+pg=";
      "sqlx-sqlite-0.9.0" = "sha256-Q+EgBC5g/YcZ89bUBbB7acMjQIpHWawfm4oqKOOM+pg=";
    };
  };
  nativeBuildInputs = [
    rustPlatform.cargoSetupHook
    rust
    trunk
    wasmBindgenCli
    binaryen
    openssl
    zopfli
  ];
  env = {
    CC_wasm32_unknown_unknown = "${llvmPackages.clang-unwrapped}/bin/clang";
    AR_wasm32_unknown_unknown = "${llvmPackages.llvm}/bin/llvm-ar";
  };

  buildPhase = ''
    runHook preBuild
    export HOME=$TMPDIR
    (cd apps/herman-web && trunk build --release --offline --public-url /)
    dist=apps/herman-web/dist
    wasm=$(echo $dist/herman-web-*_bg.wasm)
    wasm-opt -Oz --flatten --rereloop -Oz --const-hoisting \
      --enable-bulk-memory --enable-nontrapping-float-to-int \
      --enable-sign-ext --converge --strip-producers --zero-filled-memory \
      "$wasm" -o "$wasm.opt"
    mv "$wasm.opt" "$wasm"
    sri() { openssl dgst -sha384 -binary "$1" | base64 -w0; }
    name=$(basename "$wasm")
    hash=$(sri "$wasm")
    sed -i -E -e "s|(<[a-z]+[^>]*href=\"/$name\"[^>]*integrity=\")sha384-[^\"]*|\1sha384-$hash|g" \
      -e "s|(<[a-z]+[^>]*integrity=\")sha384-[^\"]*(\"[^>]*href=\"/$name\")|\1sha384-$hash\2|g" $dist/index.html

    # herman's generate-sw: sort trunk's modulepreload hints, whose order varies, then version the cache by content
    hintline=$(grep -m1 -n '<link rel="modulepreload"' $dist/index.html | cut -d: -f1 || true)
    if [ -n "$hintline" ]; then
      content=$(sed -n "''${hintline}p" $dist/index.html)
      indent="''${content%%<*}"
      body="''${content#"$indent"}"
      tail=""
      case "$body" in *"</head>") tail="</head>"; body="''${body%</head>}";; esac
      sorted=$(printf '%s' "$body" | sed 's|><link|>\n<link|g' | LC_ALL=C sort | tr -d '\n')
      repl="$indent$sorted$tail" awk -v n="$hintline" 'NR==n{print ENVIRON["repl"]; next}{print}' \
        $dist/index.html > $dist/index.html.tmp
      mv $dist/index.html.tmp $dist/index.html
    fi
    files=$(cd $dist && find . -type f ! -name '*.gz' ! -name 'sw.js' | sed 's|^\./||' | LC_ALL=C sort)
    version=$(cd $dist && printf '%s\n' "$files" | xargs -d '\n' sha256sum | sha256sum | cut -c1-12)
    list=$(printf '%s\n' "$files" | awk '{printf "%s\"/%s\"", (NR>1?",":"["), $0} END{printf "]"}')
    sed -e "s|__CACHE_VERSION__|$version|" -e "s|__INDEX_PATH__|/index.html|" -e "s|__PRECACHE_LIST__|$list|" \
      apps/herman-web/sw.template.js > $dist/sw.js

    grep -o '<[^>]*integrity="[^"]*"[^>]*>' $dist/index.html | while IFS= read -r tag; do
      f=$(printf '%s' "$tag" | grep -oE '(href|src)="/[^"]*"' | head -n1 | cut -d'"' -f2)
      want=$(printf '%s' "$tag" | grep -oE 'integrity="[^"]*"' | cut -d'"' -f2)
      [ -n "$f" ] && [ "$want" = "sha384-$(sri "$dist$f")" ] || { echo "integrity mismatch: $dist$f" >&2; exit 1; }
    done
    find $dist -type f \( -name '*.wasm' -o -name '*.js' -o -name '*.html' \) -exec zopfli --i15 {} +
    runHook postBuild
  '';

  installPhase = ''
    runHook preInstall
    cp -r apps/herman-web/dist $out
    runHook postInstall
  '';

  meta = {
    homepage = "https://github.com/sammasak/herman";
    platforms = lib.platforms.linux;
  };
}
