{ config, lib, ... }:
let
  fleetModule = ../modules/core/fleet.nix;
  patched =
    patch: args:
    let
      m = import fleetModule args;
    in
    m // { config = lib.recursiveUpdate m.config { sam.fleet = patch; }; };
  eval =
    patch:
    (lib.evalModules {
      modules = [
        { options.assertions = lib.mkOption { type = lib.types.listOf lib.types.unspecified; }; }
        (patched patch)
      ];
    }).config;
  gaming =
    streaming: patch:
    map (a: a.message) (
      lib.filter (a: !a.assertion)
        (config.flake.nixosConfigurations.asus-b460m.extendModules {
          modules = [
            {
              disabledModules = [ fleetModule ];
              imports = [ (patched patch) ];
              specialisation.gaming.configuration.sam.gaming.streaming = lib.mkForce streaming;
            }
          ];
        }).config.specialisation.gaming.configuration.assertions
    );
  failing = patch: map (a: a.message) (lib.filter (a: !a.assertion) (eval patch).assertions);
  rejected = patch: !(builtins.tryEval (builtins.deepSeq (eval patch).sam.fleet true)).success;
  expect = name: ok: lib.assertMsg ok "fleet-check: ${name}";
  inherit ((eval { }).sam.fleet.listeners) grafana;
in
{
  x86Checks.fleet-types =
    { pkgs, ... }:
    pkgs.writeText "fleet-types" (
      assert expect "the fleet as written fails ${toString (failing { })}" (failing { } == [ ]);
      assert expect "the fleet as written does not evaluate" (!rejected { });
      assert expect "a deployer that is no fleet host passes" (rejected {
        deployer = "lenovo";
      });
      assert expect "an edge that is no fleet host passes" (rejected {
        edge = "acer";
      });
      assert expect "octet 256 passes" (rejected {
        gateway = "192.168.10.256";
      });
      assert expect "a lanCidr without a prefix passes" (rejected {
        lanCidr = "192.168.10.0";
      });
      assert expect "a /0 lanCidr passes" (rejected {
        lanCidr = "0.0.0.0/0";
      });
      assert expect "an address outside lanCidr passes" (
        lib.any (lib.hasInfix "outside lanCidr 192.168.10.0/24: 192.168.11.5") (failing {
          hosts.black-pi.extraAddresses = [ "192.168.11.5" ];
        })
      );
      assert expect "a gateway outside lanCidr passes" (
        lib.any (lib.hasInfix "outside lanCidr 192.168.10.0/24: 192.168.11.1;") (failing {
          gateway = "192.168.11.1";
        })
      );
      assert expect "a lanCidr with host bits set passes" (
        lib.any (lib.hasInfix "192.168.10.5/24 has host bits set") (failing {
          lanCidr = "192.168.10.5/24";
        })
      );
      assert expect "an address two hosts share passes" (
        lib.any (lib.hasInfix "192.168.10.110 listed more than once") (failing {
          hosts.black-pi.extraAddresses = [ "192.168.10.110" ];
        })
      );
      assert expect "a host on the gateway's address passes" (
        lib.any (lib.hasInfix "192.168.10.110 listed more than once") (failing {
          gateway = "192.168.10.110";
        })
      );
      assert expect "a storeCacheKey that is no Nix public key passes" (rejected {
        hosts.black-pi.storeCacheKey = "black-pi-store-1:short";
      });
      assert expect "a storeCacheKey under another host's name passes" (
        lib.any (lib.hasInfix "the storeCacheKey of black-pi is not named") (failing {
          hosts.black-pi.storeCacheKey = "lenovo-21CB001PMX-store-1:Ifjt/zTBnDw6GFhAw6w6L0JGWHblrWr4V7L/BfphwPU=";
        })
      );
      assert expect "a sunshine port over 65535 passes" (rejected {
        hosts.asus-b460m.sunshine = 70000;
      });
      assert expect "two listeners on one socket pass" (
        lib.any (lib.hasInfix "grafana on ${grafana.host}:${toString grafana.port}/tcp") (failing {
          listeners.extra = { inherit (grafana) host port; };
        })
      );
      assert expect "an explicit null storeCacheKey still derives a store-cache listener" (
        !(eval { hosts.msi-ms7758.storeCacheKey = null; }).sam.fleet.listeners ? store-cache-msi-ms7758
      );
      assert expect "an explicit null sunshine still derives stream ports" (
        !lib.any (
          p:
          p.host == "asus-b460m"
          && lib.elem {
            inherit (p) port proto;
          } (eval { }).sam.fleet.hosts.asus-b460m.sunshinePorts
        ) (eval { hosts.asus-b460m.sunshine = null; }).sam.fleet.public
      );
      assert expect "a sleeping cache admits more than the store-upload receiver" (
        (eval { }).sam.fleet.listeners.store-cache-msi-ms7758.from
        == [ (eval { }).sam.fleet.storeUploadReceiver ]
      );
      assert expect "an awake cache admits a host with no cache" (
        !lib.elem "extra"
          (eval { hosts.extra.address = "192.168.10.200"; })
          .sam.fleet.listeners.store-cache-lenovo-21CB001PMX.from
      );
      assert expect "an awake cache does not admit a cacheless host that substitutes" (
        lib.elem "extra"
          (eval {
            hosts.extra = {
              address = "192.168.10.200";
              substitutes = true;
            };
          }).sam.fleet.listeners.store-cache-lenovo-21CB001PMX.from
      );
      assert expect "a sleeping cache admits a host that substitutes" (
        (eval {
          hosts.extra = {
            address = "192.168.10.200";
            substitutes = true;
          };
        }).sam.fleet.listeners.store-cache-msi-ms7758.from == [ (eval { }).sam.fleet.storeUploadReceiver ]
      );
      assert expect "a substitutes that is no bool passes" (rejected {
        hosts.black-pi.substitutes = "yes";
      });
      assert expect "a host with a storeCacheKey does not substitute by default"
        (eval { }).sam.fleet.hosts.msi-ms7758.substitutes;
      assert expect "an awake cache stops admitting the Prometheus host's probe" (
        lib.elem (eval { }).sam.fleet.listeners.prometheus.host
          (eval { }).sam.fleet.listeners.store-cache-lenovo-21CB001PMX.from
      );
      assert expect "a store-upload receiver that is no fleet host passes" (rejected {
        storeUploadReceiver = "acer";
      });
      assert expect "a store-upload receiver without a cache passes" (
        lib.any (lib.hasInfix "sam.fleet.storeUploadReceiver black-pi takes") (failing {
          storeUploadReceiver = "black-pi";
        })
      );
      assert expect "a sleeping store-upload receiver passes" (
        lib.any (lib.hasInfix "sam.fleet.storeUploadReceiver msi-ms7758 takes") (failing {
          storeUploadReceiver = "msi-ms7758";
        })
      );
      assert expect "a listener named ntfy passes" (
        lib.any (lib.hasInfix "sam.fleet.listeners.ntfy shadows sam.fleet.ntfy") (failing {
          listeners.ntfy = { inherit (grafana) host port; };
        })
      );
      "ok"
    );
  x86Checks.fleet-gaming =
    { pkgs, ... }:
    pkgs.writeText "fleet-gaming" (
      assert expect "asus's gaming entry fails as written ${toString (gaming true { })}" (
        gaming true { } == [ ]
      );
      assert expect "asus's gaming entry without streaming passes with its sunshine port set" (
        lib.any (lib.hasInfix "sam.fleet.hosts.asus-b460m.sunshine must be null") (gaming false { })
      );
      assert expect "asus's gaming entry streaming with no sunshine port passes" (
        lib.any (lib.hasInfix "sam.fleet.hosts.asus-b460m.sunshine must be Sunshine's base port") (
          gaming true { hosts.asus-b460m.sunshine = null; }
        )
      );
      "ok"
    );
}
