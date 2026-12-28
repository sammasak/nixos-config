{
  forks = {
    paddock = {
      parent = "truespar/paddock";
      patchBranch = "asus/integration-28f7234";
      run = true;
    };
    ARTEX = {
      parent = "BaaRai/ARTEX";
      patchBranch = "homelab";
      run = true;
    };
    open-webui = {
      parent = "open-webui/open-webui";
      patchBranch = "homelab";
      run = true;
      sync = true;
    };
    devenv = {
      parent = "cachix/devenv";
      patchBranch = null;
      run = false;
    };
    fastapi = {
      parent = "fastapi/fastapi";
      patchBranch = null;
      run = false;
    };
    turborepo = {
      parent = "vercel/turborepo";
      patchBranch = null;
      run = false;
    };
    protox = {
      parent = "andrewhickman/protox";
      patchBranch = null;
      run = false;
    };
    protofish = {
      parent = "Rantanen/protofish";
      patchBranch = null;
      run = false;
    };
    WikibaseIntegrator = {
      parent = "LeMyst/WikibaseIntegrator";
      patchBranch = null;
      run = false;
    };
    system-prompts-and-models-of-ai-tools = {
      parent = "x1xhlol/system-prompts-and-models-of-ai-tools";
      patchBranch = null;
      run = false;
    };
  };
  own = [
    "devenv-platform"
    "factum"
    "herman"
    "llm-gateway"
    "nix-audit"
    "pi-harness"
    "skills"
  ];
}
