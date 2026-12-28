{
  lib,
  buildNpmPackage,
  fetchFromGitHub,
  python3Packages,
  fetchurl,
}:
let
  pname = "open-webui";
  version = "0.14.3";

  src = fetchFromGitHub {
    owner = "sammasak";
    repo = "open-webui";
    rev = "dd63cdd5ee1124ca10ac73bdea8fae7744dc5be5";
    hash = "sha256-GQe3ETy15YefcNu089zRIjszoBKFA+9jK5j6guLluqg=";
  };

  python3Packages' = python3Packages.overrideScope (
    final: prev: {
      colbert-ai = python3Packages.colbert-ai.override {
        datasets = prev.datasets_3;
      };

      pydantic-monty_1 = final.callPackage ./pydantic-monty.nix { };
      pydantic-monty-runtime = final.callPackage ./pydantic-monty-runtime.nix {
        inherit (final.pkgs) zstd;
      };
      pydantic-monty-client = final.callPackage ./pydantic-monty-client.nix { };
      pydantic-monty = final.pydantic-monty_1;
    }
  );

  frontend = buildNpmPackage rec {
    pname = "open-webui-frontend";
    inherit version src;

    pyodideVersion = "314.0.3";
    pyodide = fetchurl {
      hash = "sha256-oCgELZDbqedP377PNuqn1X6IvwrWGNnFBZ6xBAqnYSo=";
      url = "https://github.com/pyodide/pyodide/releases/download/${pyodideVersion}/pyodide-${pyodideVersion}.tar.bz2";
    };

    npmDepsHash = "sha256-DWLDQTBPL2ndsWDJP25hYieG1Y1DkQCvJU1T83aF4K8=";

    npmFlags = [ "--force" ];

    postPatch = ''
      substituteInPlace package.json \
        --replace-fail "npm run pyodide:fetch && " ""
    '';

    env = {
      CYPRESS_INSTALL_BINARY = "0";
      ONNXRUNTIME_NODE_INSTALL_CUDA = "skip";
    };

    preBuild = ''
      tar xf ${pyodide} -C static/
    '';

    installPhase = ''
      runHook preInstall

      mkdir -p $out/share
      cp -a build $out/share/open-webui

      runHook postInstall
    '';
  };
in
python3Packages'.buildPythonApplication (finalAttrs: {
  inherit pname version src;
  pyproject = true;

  build-system = with python3Packages; [ hatchling ];

  patches = [ ./native-function-calling.patch ];

  postPatch = ''
    substituteInPlace pyproject.toml \
      --replace-fail ', build = "open_webui/frontend"' ""
  '';

  env.HATCH_BUILD_NO_HOOKS = true;

  pythonRelaxDeps = true;

  dependencies =
    with python3Packages';
    [
      accelerate
      aiodns
      aiofiles
      aiohttp
      aiosqlite
      alembic
      anthropic
      apscheduler
      argon2-cffi
      async-timeout
      asyncssh
      authlib
      av
      azure-ai-documentintelligence
      azure-identity
      azure-storage-blob
      bcrypt
      beautifulsoup4
      boto3
      brotli
      chardet
      chromadb
      cryptography
      datasets_3
      ddgs
      einops
      fastapi
      faster-whisper
      fpdf2
      ftfy
      google-api-python-client
      google-auth-httplib2
      google-auth-oauthlib
      google-cloud-storage
      google-genai
      google-re2
      hiredis
      httpx
      httpx2
      icalendar
      itsdangerous
      jiter
      joserfc
      ldap3
      loguru
      lxml
      markdown
      mcp
      msoffcrypto-tool
      nltk
      olefile
      onnxruntime
      openai
      opencv-python-headless
      opensearch-py
      opentelemetry-api
      opentelemetry-exporter-otlp
      opentelemetry-instrumentation
      opentelemetry-instrumentation-aiohttp-client
      opentelemetry-instrumentation-fastapi
      opentelemetry-instrumentation-httpx
      opentelemetry-instrumentation-logging
      opentelemetry-instrumentation-redis
      opentelemetry-instrumentation-requests
      opentelemetry-instrumentation-sqlalchemy
      opentelemetry-instrumentation-system-metrics
      opentelemetry-sdk
      pandas
      pillow
      psycopg
      pyarrow
      pycrdt
      pydantic
      pydantic-monty
      pyjwt
      pymdown-extensions
      pyotp
      pypdf
      python-calamine
      python-dotenv
      python-multipart
      python-socketio
      python3-saml
      pytube
      qrcode
      rapidocr
      redis
      regex
      requests
      restrictedpython
      sentence-transformers
      sentencepiece
      snowballstemmer
      soundfile
      sqlalchemy
      starlette-compress
      starsessions
      tiktoken
      transformers
      uvicorn
      validators
      youtube-transcript-api
    ]
    ++ (with httpx.optional-dependencies; brotli ++ cli ++ http2 ++ socks ++ zstd)
    ++ uvicorn.optional-dependencies.standard
    ++ psycopg.optional-dependencies.c
    ++ pyjwt.optional-dependencies.crypto
    ++ sqlalchemy.optional-dependencies.asyncio
    ++ starsessions.optional-dependencies.redis;

  optional-dependencies = with python3Packages; {
    postgres = [
      pgvector
      psycopg2-binary
    ];

    mariadb = [
      mariadb
    ];

    all = [
      azure-search-documents
      colbert-ai
      elasticsearch
      oracledb
      pinecone
      playwright
      pymilvus
      pymongo
      qdrant-client
      weaviate-client
    ]
    ++ finalAttrs.passthru.optional-dependencies.mariadb
    ++ finalAttrs.passthru.optional-dependencies.postgres;
  };

  pythonImportsCheck = [ "open_webui" ];

  makeWrapperArgs = [
    "--set"
    "FRONTEND_BUILD_DIR"
    "${frontend}/share/open-webui"
  ];

  passthru = {
    inherit frontend;
  };

  meta = {
    changelog = "https://github.com/open-webui/open-webui/blob/${src.rev}/CHANGELOG.md";
    description = "Comprehensive suite for LLMs with a user-friendly WebUI";
    homepage = "https://github.com/sammasak/open-webui/tree/homelab";
    license = lib.licenses.mkLicense {
      shortName = "openWebUI";
      fullName = "Open WebUI License";
      url = "https://github.com/open-webui/open-webui/blob/0cef844168e97b70de2abee4c076cc30ffec6193/LICENSE";
      free = false;
    };
    mainProgram = "open-webui";
    maintainers = with lib.maintainers; [
      shivaraj-bh
      codgician
    ];
  };
})
