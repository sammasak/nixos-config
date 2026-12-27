{
  config,
  lib,
  pkgs,
  ...
}:
let
  model = pkgs.linkFarm "all-MiniLM-L6-v2" (
    lib.mapAttrsToList
      (name: hash: {
        inherit name;
        path = pkgs.fetchurl {
          url = "https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/resolve/1110a243fdf4706b3f48f1d95db1a4f5529b4d41/${name}";
          inherit hash;
        };
      })
      {
        "modules.json" = "sha256-hOQMjgBsmx1sEi4Cy6mwJFgSC1+wyHt0bEHgIHz2Qs8=";
        "config_sentence_transformers.json" = "sha256-Bhyp05Zh1sbW3luif3mhzVdw6iR/jUZBKmikmNxayfM=";
        "sentence_bert_config.json" = "sha256-/BmT/eCpXCTsbAIlOdQc9uL3yXIeVBXW+2iXRyqc1Lc=";
        "config.json" = "sha256-lT+cDUY0hrEKaHHML9WfIjsscBhPSYFefvvKtdiQi0E=";
        "model.safetensors" = "sha256-U6pRFy0ULInZASzOFa5NbMDKaJWJURQ3nKy0+rEo2ds=";
        "tokenizer.json" = "sha256-vlDDYo8r9bteOn8XsfdGEbJWGjon7qsF5aow9BFXIDc=";
        "tokenizer_config.json" = "sha256-rLknaegZWqvSm3shN6nm1uJcR2pPFapDVcIzQmxhV2s=";
        "special_tokens_map.json" = "sha256-MD30WgNgnk6tBLw9wVNtCrGbU1jbaFtvPaEj0F7CAOM=";
        "vocab.txt" = "sha256-B+ztN1zsFE0nyQAkHz4zlHjeyVj5L928VR8pXJkgOKM=";
        "1_Pooling/config.json" = "sha256-S+RQ3eOwJzu5eHY3z70o/gSnumq502rEjpKxHjUP/CM=";
      }
  );
  pinned = {
    BYPASS_EMBEDDING_AND_RETRIEVAL = "False";
    VECTOR_DB = "chroma";
    EMBEDDING_ENGINE = "";
    EMBEDDING_MODEL = "${model}";
    EMBEDDING_MODEL_TRUST_REMOTE_CODE = "False";
    RERANKING_MODEL = "";
    ENABLE_HYBRID_SEARCH = "False";
    RETRIEVAL_FULL_CONTEXT = "False";
  };
  env = config.systemd.services.assistant.environment;
in
{
  config = lib.mkIf config.homelab.assistant.enable {
    systemd.services.assistant.environment = pinned;

    assertions = [
      {
        assertion = lib.all (n: env.${n} or null == pinned.${n}) (lib.attrNames pinned);
        message = "modules/homelab/assistant-knowledge.nix: assistant.service's environment overrides a pinned retrieval setting: ${
          toString (lib.filter (n: env.${n} or null != pinned.${n}) (lib.attrNames pinned))
        }; the embedding model is the store path, so HF_HUB_OFFLINE stays on and nothing downloads.";
      }
    ];
  };
}
