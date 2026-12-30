{ config, lib, ... }:
let
  listener = config.sam.fleet.listeners.assistant-notes;
in
{
  config = lib.mkIf config.homelab.assistant.enable {
    homelab.assistant.toolServers.notes = {
      name = "Notes";
      description = "Read-only project notes: the Markdown docs and ADRs of nixos-config and the owner's pinned repositories, as of ${listener.host}'s last deploy";
      type = "mcp";
      url = "${listener.url}/mcp";
      functions = [
        "list_directory"
        "search_files"
        "read_text_file"
      ];
    };
  };
}
