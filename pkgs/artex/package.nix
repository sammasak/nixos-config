{
  lib,
  buildGoModule,
  buildNpmPackage,
  go_1_26,
  postgresql,
  postgresqlTestHook,
  src,
  rev,
}:
let
  version = builtins.substring 0 7 rev;
  gateTests = [
    "TestTargetGateThroughHook"
    "TestBlockRuleWinsOverAllowAndAsk"
  ];
  agentTests = [
    "TestAssessmentRolesGetOnlyTheirTools"
    "TestAssessmentSitesOfferTheirRows"
    "TestAssessmentToolListFailsClosed"
    "TestAugmentToolsNeverCallsTheAugmentHook"
    "TestAssessmentFileToolsStayInRunDir"
    "TestAssessmentGrepStartsNoChild"
    "TestOneSessionConstructor"
    "TestAssessmentNoaStaysOff"
  ];
  ui = buildNpmPackage {
    pname = "artex-ui";
    inherit version;
    src = "${src}/web";
    npmDepsFetcherVersion = 2;
    npmDepsHash = "sha256-SvUIG0gO7WbPIOXeVgnPfnyGIqsBtEZF40/OkVpRjHg=";
    npmBuildScript = "build:static";
    env = {
      NEXT_TELEMETRY_DISABLED = "1";
      HUSKY = "0";
    };
    installPhase = ''
      runHook preInstall
      cp -r out $out
      runHook postInstall
    '';
  };
in
(buildGoModule.override { go = go_1_26; }) {
  pname = "artex";
  inherit version src;
  patches = [
    ./patches/0001-tool-allowlist.patch
    ./patches/0002-real-worker-source-noa-off.patch
  ];
  vendorHash = "sha256-1mbEdfatZY2w6Zaq+B/PYdBeP7kJJUvD9ttb7511eO0=";
  subPackages = [ "cmd/artex" ];
  tags = [ "embedui" ];
  env.CGO_ENABLED = 0;
  ldflags = [
    "-s"
    "-w"
    "-X main.version=${version}"
  ];

  preBuild = ''
    mkdir -p server/webui/dist
    cp -r ${ui}/. server/webui/dist/
  '';

  nativeCheckInputs = [
    postgresql
    postgresqlTestHook
  ];
  postgresqlTestUserOptions = "LOGIN SUPERUSER";
  checkPhase = ''
    runHook preCheck
    export ARTEX_PG_DSN="postgres://test_user@/artex?host=$PGHOST"
    checkTests() {
      local pkg=$1
      shift
      local IFS='|'
      go test -tags embedui -count=1 -v "$pkg" -run "^($*)$" | tee -a check-tests.log
      for t in "$@"; do
        grep -q -- "^--- PASS: $t " check-tests.log
      done
    }
    checkTests ./guard ${lib.concatStringsSep " " gateTests}
    checkTests ./agent ${lib.concatStringsSep " " agentTests}
    if grep -q -- "--- SKIP" check-tests.log; then
      exit 1
    fi
    runHook postCheck
  '';

  doInstallCheck = true;
  installCheckPhase = ''
    runHook preInstallCheck
    $out/bin/artex -help 2>&1 | grep -- -exec-uid > /dev/null
    runHook postInstallCheck
  '';

  passthru = { inherit ui; };

  meta = {
    description = "ARTEX, an LLM-driven penetration-test assistant, built from sammasak's fork";
    homepage = "https://github.com/sammasak/ARTEX";
    license = lib.licenses.agpl3Only;
    mainProgram = "artex";
  };
}
