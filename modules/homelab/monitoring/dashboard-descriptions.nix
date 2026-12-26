{ lib }:
dashboards:
let
  panelsOf = ps: lib.concatMap (p: [ p ] ++ panelsOf (p.panels or [ ])) ps;
  explained =
    p:
    lib.elem (p.type or "") [
      "row"
      "text"
    ]
    || lib.trim (p.description or "") != "";
  bare = lib.sort lib.lessThan (
    lib.concatLists (
      lib.mapAttrsToList (
        file: d:
        map (p: "${file}: ${p.title or ""}") (lib.filter (p: !explained p) (panelsOf (d.panels or [ ])))
      ) dashboards
    )
  );
  listed = lib.filter (l: l != "") (
    lib.splitString "\n" (builtins.readFile ./panels-without-description.txt)
  );
  show = names: lib.concatMapStringsSep "\n" (n: "  ${n}") names;
  added = lib.subtractLists listed bare;
  gone = lib.subtractLists bare listed;
in
assert lib.assertMsg (added == [ ]) ''
  modules/homelab/monitoring: these panels have no description; say in a sentence what the panel shows and what a good or bad reading is:
  ${show added}'';
assert lib.assertMsg (gone == [ ] && lib.length bare == lib.length listed) ''
  modules/homelab/monitoring/panels-without-description.txt: the list must equal the panels that still have no description; delete the lines of panels that now have one:
  ${show gone}'';
dashboards
