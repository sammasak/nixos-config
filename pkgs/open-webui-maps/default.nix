{
  python3Packages,
  fetchurl,
  openWebui,
}:
let
  leaflet = fetchurl {
    url = "https://registry.npmjs.org/leaflet/-/leaflet-1.9.4.tgz";
    hash = "sha256-hMZaJW5QZXiW9UwzvYV7aEnr6UyBeAO+gYvzKj3eC3c=";
  };
in
python3Packages.buildPythonApplication {
  pname = "open-webui-maps";
  version = "0.1.0";
  pyproject = true;
  inherit (openWebui) src;
  sourceRoot = "source/extensions/maps";

  build-system = [ python3Packages.hatchling ];
  dependencies = with python3Packages; [
    httpx
    mcp
  ];
  nativeCheckInputs = [ python3Packages.pytestCheckHook ];
  pythonImportsCheck = [ "open_webui_maps.server" ];

  postInstall = ''
    mkdir -p $out/share/leaflet
    tar xzf ${leaflet} --strip-components=2 -C $out/share/leaflet package/dist/leaflet.js package/dist/leaflet.css
  '';

  meta = {
    description = "Maps for the assistant: places, routes and a kept itinerary as an MCP App";
    homepage = "https://github.com/sammasak/open-webui/tree/homelab/extensions/maps";
    mainProgram = "open-webui-maps";
  };
}
